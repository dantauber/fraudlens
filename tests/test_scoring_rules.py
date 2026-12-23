"""The rules fire when they should, and the strictest result wins."""

import math

import numpy as np
import pytest

from fraudlens.model.decision import Cutoffs
from fraudlens.prep.features import FEATURES
from fraudlens.scoring.rules import RULES, Rule, combine, fired_rules

CUTOFFS = Cutoffs(refer=0.1, decline=0.9)
QUIET = dict.fromkeys(FEATURES, 1.0) | {"amount": 50.0, "hour": 14.0, "category_prior_count": 5.0}


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, []),
        ({"amount": 500.0, "amount_vs_avg": 10.0}, ["large_for_customer"]),
        ({"amount": 499.0, "amount_vs_avg": 10.0}, []),
        ({"amount": 500.0, "amount_vs_avg": 9.9}, []),
        ({"amount": 500.0, "hour": 22.0}, ["large_late_night"]),
        ({"amount": 500.0, "hour": 3.0}, ["large_late_night"]),
        ({"amount": 500.0, "hour": 4.0}, []),
        ({"txn_count_1h": 4.0}, ["rapid_use"]),
        ({"txn_count_1h": 3.0}, []),
        ({"amount": 200.0, "category_prior_count": 0.0}, ["large_new_category"]),
        ({"amount": 199.0, "category_prior_count": 0.0}, []),
        ({"amount": 500.0, "amount_vs_avg": math.nan}, []),  # a new card has no average yet
    ],
)
def test_when_rules_fire(changes, expected):
    assert [rule.code for rule in fired_rules(QUIET | changes)] == expected


def test_codes_are_unique_and_actions_are_known():
    assert len({rule.code for rule in RULES}) == len(RULES)
    assert {rule.action for rule in RULES} <= {"refer", "decline"}


REFER = Rule("a", "A", "refer", lambda v: True)
DECLINE = Rule("b", "B", "decline", lambda v: True)


@pytest.mark.parametrize(
    ("score", "fired", "expected"),
    [
        (0.05, [], "approve"),
        (0.05, [REFER], "refer"),
        (0.05, [REFER, DECLINE], "decline"),
        (0.5, [], "refer"),
        (0.95, [REFER], "decline"),  # a rule never softens the model's decline
        (None, [], "approve"),
        (None, [REFER], "refer"),
    ],
)
def test_strictest_wins(score, fired, expected):
    assert combine(score, fired, CUTOFFS) == expected


def test_check_rules_counts(tmp_path, monkeypatch, capsys):
    """Six transactions with known scores, so every number can be worked out by hand."""
    import json

    import pandas as pd

    from fraudlens.cli import main
    from fraudlens.scoring import check_rules

    #        score, fraud, amount late at night
    cases = [(0.95, 1, 600), (0.95, 0, 50), (0.5, 1, 600), (0.05, 1, 600), (0.05, 0, 600)]
    cases.append((0.05, 0, 50))
    table = pd.DataFrame([QUIET | {"hour": 23.0, "amount": float(c[2])} for c in cases])
    table = table[list(FEATURES)].astype("float32")
    table.insert(0, "is_fraud", [float(c[1]) for c in cases])
    ids = pd.DataFrame({"transaction_id": range(6), "customer_id": "c"})
    for folder, file, content in (("features", "features", table), ("feature_ids", "ids", ids)):
        path = tmp_path / folder / "validation" / f"{file}.parquet"
        path.parent.mkdir(parents=True)
        content.to_parquet(path, index=False)
    (tmp_path / "training.json").write_text(json.dumps({"cutoffs": {"refer": 0.1, "decline": 0.9}}))
    monkeypatch.setattr(check_rules, "load_model", lambda path: None)
    monkeypatch.setattr(check_rules, "score", lambda m, f: np.array([c[0] for c in cases]))

    result = check_rules.check_rules(tmp_path, tmp_path)
    late = {"fires": 4, "fraud": 3, "new": 2, "new_fraud": 1}
    assert result["rules"]["large_late_night"] == late
    assert result["rules"]["rapid_use"]["fires"] == 0
    assert result["before"] == {"reviews": 1, "fraud_flagged": 2, "good_declined": 1}
    assert result["after"] == {"reviews": 3, "fraud_flagged": 3, "good_declined": 1}

    where = ["--prepared-dir", str(tmp_path), "--model-dir", str(tmp_path)]
    assert main(["check-rules", *where]) == 0
    assert "Sent to an analyst" in capsys.readouterr().out
