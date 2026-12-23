"""Measure the rules on the validation data. The test set stays out of it."""

import json
from pathlib import Path

import numpy as np

from fraudlens.model.data import load_split
from fraudlens.model.decision import Cutoffs
from fraudlens.model.score import load_model, score
from fraudlens.scoring.rules import RULES, Rule


def check_rules(prepared_dir: Path, model_dir: Path, rules: tuple[Rule, ...] = RULES) -> dict:
    cutoffs = Cutoffs(**json.loads((model_dir / "training.json").read_text())["cutoffs"])
    data = load_split(prepared_dir, "validation")
    scores = score(load_model(model_dir / "model.json"), data.features)
    fraud = data.is_fraud
    declined = scores >= cutoffs.decline
    flagged = scores >= cutoffs.refer

    rows = data.features.to_dict("records")
    fires = {rule.code: np.array([rule.fires(row) for row in rows]) for rule in rules}
    table = {
        code: {
            "fires": int(hit.sum()),
            "fraud": int((hit & fraud).sum()),
            "new": int((hit & ~flagged).sum()),
            "new_fraud": int((hit & ~flagged & fraud).sum()),
        }
        for code, hit in fires.items()
    }

    def group(action: str) -> np.ndarray:
        hits = [fires[rule.code] for rule in rules if rule.action == action]
        return np.any(hits, axis=0) if hits else np.zeros(len(fraud), dtype=bool)

    declined_after = declined | group("decline")
    flagged_after = flagged | declined_after | group("refer")
    return {
        "transactions": len(fraud),
        "fraud": int(fraud.sum()),
        "rules": table,
        "before": _summary(declined, flagged, fraud),
        "after": _summary(declined_after, flagged_after, fraud),
    }


def _summary(declined: np.ndarray, flagged: np.ndarray, fraud: np.ndarray) -> dict:
    return {
        "reviews": int((flagged & ~declined).sum()),
        "fraud_flagged": int((flagged & fraud).sum()),
        "good_declined": int((declined & ~fraud).sum()),
    }


def to_text(result: dict) -> str:
    total, fraud = result["transactions"], result["fraud"]
    lines = [
        f"Validation data: {total:,} transactions, {fraud:,} fraud",
        "",
        f"{'Rule':<20}{'Fires':>8}{'Fraud':>8}{'Right':>8}{'New':>8}{'New fraud':>11}",
    ]
    for code, r in result["rules"].items():
        right = f"{r['fraud'] / r['fires']:.0%}" if r["fires"] else "-"
        counts = f"{r['fires']:>8,}{r['fraud']:>8,}{right:>8}"
        lines.append(f"{code:<20}{counts}{r['new']:>8,}{r['new_fraud']:>11,}")
    lines += [
        "New means the model alone would have approved it.",
        "",
        f"{'':<28}{'Model only':>17}{'With rules':>17}",
    ]
    before, after = result["before"], result["after"]
    for label, key, whole in (
        ("Sent to an analyst", "reviews", total),
        ("Fraud declined or referred", "fraud_flagged", fraud),
        ("Good transactions declined", "good_declined", total - fraud),
    ):
        cells = [f"{r[key]:,} ({r[key] / whole:.2%})" for r in (before, after)]
        lines.append(f"{label:<28}{cells[0]:>17}{cells[1]:>17}")
    return "\n".join(lines)
