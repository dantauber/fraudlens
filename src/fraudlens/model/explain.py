"""Explain the model's score for one transaction from the prepared data, on this computer.

The real label is only looked up for display. The model never sees it.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from fraudlens.model.decision import Cutoffs, decide
from fraudlens.model.reasons import top_reasons
from fraudlens.model.report import score_text
from fraudlens.model.score import load_model, score, shap_values
from fraudlens.prep.features import FEATURES


class NotFoundError(Exception):
    pass


@dataclass(frozen=True)
class Explanation:
    transaction: dict  # date, merchant, category, amount, and so on
    split: str
    score: float
    decision: str
    reasons: list[dict]
    features: dict[str, float]
    shap: dict[str, float]  # what each feature added to or took off the score, in log-odds
    is_fraud: bool


def random_id(prepared_dir: Path, split: str) -> str:
    ids = pd.read_parquet(_ids_path(prepared_dir, split), columns=["transaction_id"])
    return ids["transaction_id"].sample(1).iloc[0]


def explain(transaction_id: str, prepared_dir: Path, model_dir: Path) -> Explanation:
    cutoffs = Cutoffs(**json.loads((model_dir / "training.json").read_text())["cutoffs"])
    model = load_model(model_dir / "model.json")
    split, row = _find(prepared_dir, transaction_id)
    table = pd.read_parquet(prepared_dir / "features" / split / "features.parquet")
    features = table[list(FEATURES)].iloc[[row]]

    value = float(score(model, features)[0])
    decision = decide(value, cutoffs)
    facts = features.iloc[0].astype(float).to_dict()
    shap = shap_values(model, features).iloc[0].astype(float).to_dict()
    transaction, is_fraud = _details(prepared_dir, transaction_id)
    return Explanation(
        transaction=transaction,
        split=split,
        score=value,
        decision=decision,
        reasons=top_reasons(facts, shap, raised=decision != "approve"),
        features=facts,
        shap=shap,
        is_fraud=is_fraud,
    )


def _ids_path(prepared_dir: Path, split: str) -> Path:
    return prepared_dir / "feature_ids" / split / "ids.parquet"


def _find(prepared_dir: Path, transaction_id: str) -> tuple[str, int]:
    """The split a transaction is in, and its row number there."""
    for split in ("demo", "validation", "test", "train"):  # train is the biggest, so it's last
        ids = pd.read_parquet(_ids_path(prepared_dir, split), columns=["transaction_id"])
        rows = np.flatnonzero(ids["transaction_id"] == transaction_id)
        if len(rows):
            return split, int(rows[0])
    raise NotFoundError(f"There's no transaction {transaction_id} in {prepared_dir}.")


def _details(prepared_dir: Path, transaction_id: str) -> tuple[dict, bool]:
    match = [("transaction_id", "==", transaction_id)]
    folder = prepared_dir / "transactions"
    transaction = pd.read_parquet(folder, filters=match).iloc[0].to_dict()
    label = transaction.pop("is_fraud")
    if pd.isna(label):  # December's labels are kept apart from the transactions
        answers = prepared_dir / "answers" / "december_labels" / "labels.parquet"
        label = pd.read_parquet(answers, filters=match)["is_fraud"].iloc[0]
    return transaction, bool(label == 1)


def to_text(result: Explanation, show_all: bool = False, count: int = 10) -> str:
    t = result.transaction
    pushes = sorted(result.shap.items(), key=lambda item: abs(item[1]), reverse=True)
    shown = pushes if show_all else pushes[:count]
    when = f"{t['transacted_at']:%b %-d, %Y %H:%M}"
    lines = [
        f"Transaction  {t['transaction_id']} ({result.split} data)",
        f"             ${t['amount']:,.2f} at {t['merchant']}, {when}",
        f"Score        {score_text(result.score)}",
        f"Decision     {result.decision} (model only)",
        f"Real label   {'fraud' if result.is_fraud else 'not fraud'}",
        "",
        "Why" if result.decision != "approve" else "What kept the score down",
        *(f"  - {reason['text']}" for reason in result.reasons),
        "",
        "What each feature did (+ pushed the score up, - pushed it down)",
        *(f"  {push:+7.2f}  {name} = {_value(result.features[name])}" for name, push in shown),
    ]
    if len(shown) < len(pushes):
        rest = sum(push for _, push in pushes[len(shown) :])
        lines.append(f"  {rest:+7.2f}  the other {len(pushes) - len(shown)} features combined")
    if result.split == "train":
        lines += ["", "The model learned from this transaction, so its score may look too good."]
    return "\n".join(lines)


def _value(value: float) -> str:
    return "blank" if np.isnan(value) else f"{value:,.2f}".rstrip("0").rstrip(".")
