"""Pick the demo queue: about 200 December transactions for the analyst to review."""

import logging

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

QUEUE_SIZES = {"fraud": 100, "normal": 60, "unusual": 40}


def pick_queue(
    df: pd.DataFrame,
    features: pd.DataFrame,
    ring: pd.Series,
    seed: int,
    sizes: dict[str, int] | None = None,
) -> pd.Series:
    """Return the kind (fraud, normal, or unusual) for each chosen row, in time order.

    df, features, and ring hold December only and share an index. The kind gives away the answer,
    so it's saved apart from the queue.
    """
    sizes = sizes or QUEUE_SIZES
    rng = np.random.default_rng(seed)
    fraud = df["is_fraud"] == 1
    f = features

    # Only judge a purchase against a customer's habits if there's enough history to go on.
    known = (f["txn_count_30d"] >= 10) & (f["category_prior_count"] >= 5)
    night = (f["hour"] >= 22) | (f["hour"] < 4)
    signs = (
        (f["amount_vs_category_avg"] >= 4).astype(int)
        + (f["amount_vs_max"] >= 0.8)
        + night
        + (f["txn_count_1h"] >= 3)
    )
    # A good transaction from a customer who was also hit by fraud that month would be confusing.
    clean_customer = ~df["customer_code"].isin(df.loc[fraud, "customer_code"])
    good = ~fraud & clean_customer & known
    unusual = good & (signs >= 2) & (f["amount"] >= 100)
    normal = good & (signs == 0) & f["amount_vs_category_avg"].between(0.3, 2)

    # Ring cases go first, so the demo has something to find when it asks about a device.
    chosen = {
        "fraud": _spread(df[fraud], sizes["fraud"], rng, first=ring[fraud] > 0),
        "normal": _spread(df[normal], sizes["normal"], rng),
        "unusual": _spread(df[unusual], sizes["unusual"], rng),
    }
    for kind, rows in chosen.items():
        if len(rows) < sizes[kind]:
            log.warning("December only has %d of %d %s cases", len(rows), sizes[kind], kind)
    kinds = pd.concat([pd.Series(kind, index=rows) for kind, rows in chosen.items()])
    return kinds.sort_index()


def _spread(
    pool: pd.DataFrame, count: int, rng: np.random.Generator, first: pd.Series | None = None
) -> pd.Index:
    """Take turns across customers, so no one customer fills the queue."""
    order = pd.DataFrame({"customer": pool["customer_code"]}, index=pool.index)
    order["later"] = True if first is None else ~first
    order["random"] = rng.random(len(order))
    order = order.sort_values(["later", "random"])
    order["turn"] = order.groupby("customer").cumcount()
    return order.sort_values(["turn", "later", "random"]).index[:count]
