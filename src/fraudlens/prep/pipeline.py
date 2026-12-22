"""Run the data prep job from start to finish."""

import logging

import pandas as pd

from fraudlens.prep import write
from fraudlens.prep.config import PrepConfig
from fraudlens.prep.demo import pick_queue
from fraudlens.prep.enrich import enrich
from fraudlens.prep.features import FEATURES, build_features, is_online
from fraudlens.prep.load import clean, load_raw
from fraudlens.prep.split import SPLITS, assign_split
from fraudlens.prep.tokens import make_mac, tokenize

log = logging.getLogger(__name__)

# Ages are as of the end of the data, in ranges wide enough to hide a birthday.
AGE_AS_OF = pd.Timestamp("2020-12-31")
AGE_BINS = [0, 25, 35, 45, 55, 65, 200]
AGE_LABELS = ["Under 25", "25-34", "35-44", "45-54", "55-64", "65 and over"]


def run(config: PrepConfig, queue_sizes: dict[str, int] | None = None) -> dict:
    """Run every step and return the manifest."""
    write.prepare_out_dir(config.out_dir)

    log.info("Loading the raw files")
    df = clean(load_raw(config.raw_dir))
    log.info("Loaded %d transactions", len(df))
    card_numbers = [str(c) for c in df["cc_num"].cat.categories]  # only for the final check
    df, cards = tokenize(df, make_mac(config))

    customers, demographics = _people(df, cards)
    df = df.drop(columns=["first", "last", "gender", "dob"])

    df, ring = enrich(df, config.seed)
    log.info("Building features")
    features = build_features(df)
    split = assign_split(df["transacted_at"])

    log.info("Writing tables to %s", config.out_dir)
    out = config.out_dir
    write.write_table(customers, out / "customers" / "customers.parquet")
    write.write_table(demographics, out / "demographics" / "demographics.parquet")
    transactions = _transactions(df, cards, features, split)
    _write_transactions(transactions, out)
    counts = _write_features(df, transactions, features, split, out)
    queue = _write_demo(df, transactions, features, ring, split, config, queue_sizes)

    manifest = {
        "seed": config.seed,
        "tokenizer": config.tokenizer,
        "customers": len(customers),
        "splits": counts,
        "demo_queue": queue,
        "rings": int(ring[ring > 0].nunique()),
        "rings_reaching_december": int(ring[(ring > 0) & (split == "demo")].nunique()),
        "features": FEATURES,
    }
    write.write_manifest(out, manifest)
    write.check_no_card_numbers(out, card_numbers)
    log.info("Checked the output: no card numbers")

    if config.upload:
        import boto3

        write.upload(boto3.client("s3", region_name=config.region), out, config.bucket)
    return manifest


def _people(df: pd.DataFrame, cards: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split customer details in two: what the analyst sees, and what only group totals can use."""
    person = df.drop_duplicates("customer_code").set_index("customer_code")
    person = person.loc[cards["customer_code"]].reset_index()
    customers = pd.DataFrame(
        {
            "customer_id": cards["customer_id"],
            "name": person["first"].astype(str) + " " + person["last"].astype(str),
            "home_city": person["city"].astype(str),
            "home_state": person["state"].astype(str),
        }
    )
    dob = pd.to_datetime(person["dob"])
    had_birthday = (dob.dt.month < AGE_AS_OF.month) | (
        (dob.dt.month == AGE_AS_OF.month) & (dob.dt.day <= AGE_AS_OF.day)
    )
    age = AGE_AS_OF.year - dob.dt.year - (~had_birthday).astype(int)
    demographics = pd.DataFrame(
        {
            "customer_id": cards["customer_id"],
            "age_range": pd.cut(age, AGE_BINS, right=False, labels=AGE_LABELS).astype(str),
            "gender": person["gender"].astype(str),
        }
    )
    return customers, demographics


def _transactions(
    df: pd.DataFrame, cards: pd.DataFrame, features: pd.DataFrame, split: pd.Series
) -> pd.DataFrame:
    """The table the analyst's questions run on. It has customer IDs and no names."""

    def from_card(column: str) -> pd.Categorical:
        codes, labels = pd.factorize(cards[column])
        return pd.Categorical.from_codes(codes[df["customer_code"]], categories=labels)

    return pd.DataFrame(
        {
            "transaction_id": df["transaction_id"],
            "transacted_at": df["transacted_at"],
            "customer_id": from_card("customer_id"),
            "card_token": from_card("card_token"),
            "card_bin": from_card("card_bin"),
            "card_last4": from_card("card_last4"),
            "merchant": df["merchant"],
            "category": df["category"],
            "amount": df["amount"],
            "is_online": is_online(df["category"]),
            "distance_from_home_km": features["distance_from_home_km"],
            "home_city": df["city"],
            "home_state": df["state"],
            "ip_address": df["ip_address"],
            "device_id": df["device_id"],
            # Every December label is hidden, not just the queue's. Otherwise a neighboring
            # transaction on the same card could give an answer away.
            "is_fraud": df["is_fraud"].astype("Int32").mask(split == "demo"),
        }
    )


def _write_transactions(transactions: pd.DataFrame, out) -> None:
    """One folder per month, so Athena can skip the months a question doesn't need."""
    month = transactions["transacted_at"].dt.strftime("%Y-%m")
    for name, rows in transactions.groupby(month, sort=True):
        write.write_table(rows, out / "transactions" / f"month={name}" / "data.parquet")


def _write_features(df, transactions, features, split, out) -> dict:
    """Features, with the label first, the way SageMaker's XGBoost expects. IDs go in a separate
    file in the same row order, so the training job can't learn from them by accident."""
    counts = {}
    for name in SPLITS:
        rows = split == name
        table = features[rows]
        if name != "demo":
            table = table.copy()
            table.insert(0, "is_fraud", df.loc[rows, "is_fraud"].astype("float32"))
        write.write_table(table, out / "features" / name / "features.parquet")
        ids = transactions.loc[rows, ["transaction_id", "customer_id"]]
        write.write_table(ids, out / "feature_ids" / name / "ids.parquet")
        fraud = int(df.loc[rows, "is_fraud"].sum())
        counts[name] = {"rows": int(rows.sum()), "fraud": fraud}
    return counts


def _write_demo(df, transactions, features, ring, split, config, queue_sizes) -> dict:
    """The demo queue, plus the answers in a folder of their own."""
    out = config.out_dir
    december = split == "demo"
    kinds = pick_queue(df[december], features[december], ring[december], config.seed, queue_sizes)
    queue = transactions.loc[kinds.index].drop(columns="is_fraud")
    # The transaction table already has these two under the same names.
    extra = [c for c in FEATURES if c not in queue.columns]
    queue = pd.concat([queue, features.loc[kinds.index, extra]], axis=1)
    write.write_table(queue, out / "demo_queue" / "queue.parquet")

    answers = df.loc[december, ["transaction_id", "is_fraud"]].astype({"is_fraud": "int32"})
    write.write_table(answers, out / "answers" / "december_labels" / "labels.parquet")
    key = answers.loc[kinds.index].assign(kind=kinds)
    write.write_table(key, out / "answers" / "demo_queue" / "answers.parquet")
    planted = transactions.loc[ring > 0, ["transaction_id", "customer_id", "device_id"]]
    planted = planted.assign(ring=ring[ring > 0].astype("int32"))
    write.write_table(planted, out / "answers" / "rings" / "rings.parquet")
    return {k: int((kinds == k).sum()) for k in ("fraud", "normal", "unusual")}
