"""Train on a small made-up dataset, offline, and check every step around the model."""

import json

import numpy as np
import pandas as pd
import pytest

from fraudlens.cli import main
from fraudlens.model.cutoffs import pick_cutoffs
from fraudlens.model.data import load_split
from fraudlens.model.decision import Cutoffs, decide
from fraudlens.model.endpoint import check_endpoint
from fraudlens.model.metrics import measure
from fraudlens.model.pipeline import run_evaluation, run_training
from fraudlens.model.score import load_model, score, shap_values
from fraudlens.prep.features import CATEGORIES, FEATURES

ROWS = 3000


def make_split(rng, folder, name):
    """Fraud is mostly large late-night purchases, with some noise so it isn't perfect."""
    fraud = rng.random(ROWS) < 0.05
    table = pd.DataFrame(rng.random((ROWS, len(FEATURES))), columns=list(FEATURES))
    table["amount"] = np.where(fraud, rng.uniform(200, 900, ROWS), rng.uniform(1, 300, ROWS))
    table["hour"] = np.where(fraud, 23, rng.integers(0, 24, ROWS))
    table["amount_vs_avg"] = table["amount"] / 100
    category = rng.integers(0, len(CATEGORIES), ROWS)
    for i, c in enumerate(CATEGORIES):
        table[f"category_{c}"] = category == i
    table = table.astype("float32")
    table.insert(0, "is_fraud", fraud.astype("float32"))
    customers = np.array([f"cust_{n}" for n in rng.integers(0, 50, ROWS)])
    customers[np.flatnonzero(fraud)[:5]] = "cust_fraud_only"
    ids = pd.DataFrame({"transaction_id": range(ROWS), "customer_id": customers})
    for kind, file, content in (("features", "features", table), ("feature_ids", "ids", ids)):
        path = folder / kind / name / f"{file}.parquet"
        path.parent.mkdir(parents=True)
        content.to_parquet(path, index=False)


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    folder = tmp_path_factory.mktemp("model")
    rng = np.random.default_rng(5)
    for name in ("train", "validation"):
        make_split(rng, folder / "prepared", name)
    # There's no test set yet, so this fails if training ever reads it.
    candidates = [{"max_depth": depth, "min_child_weight": 1} for depth in (2, 3)]
    summary = run_training(folder / "prepared", folder / "model", candidates)
    make_split(rng, folder / "prepared", "test")
    metrics = run_evaluation(folder / "prepared", folder / "model", folder / "report.md")
    return folder, summary, metrics


def test_saved_model_gives_the_validation_result(trained):
    folder, summary, _ = trained
    split = load_split(folder / "prepared", "validation")
    scores = score(load_model(folder / "model" / "model.json"), split.features)
    assert scores.min() >= 0 and scores.max() <= 1
    again = measure(scores, split.is_fraud, Cutoffs(**summary["cutoffs"]))
    assert again == summary["validation"]
    assert summary["best"]["pr_auc"] == max(c["pr_auc"] for c in summary["candidates"])


def test_shap_values_add_up_to_the_score(trained):
    folder, _, _ = trained
    model = load_model(folder / "model" / "model.json")
    rows = load_split(folder / "prepared", "test").features.head(200)
    shap = shap_values(model, rows)
    assert list(shap.columns) == list(FEATURES)
    # The scores are probabilities, and SHAP works in log-odds. What's left over after adding up
    # the features is the model's starting point, so it has to be the same for every row.
    scores = score(model, rows).astype("float64")
    start = np.log(scores / (1 - scores)) - shap.sum(axis=1).to_numpy()
    assert start == pytest.approx(start[0], abs=1e-3)


def test_endpoint_check_spots_a_wrong_answer(trained):
    folder, _, _ = trained
    model = load_model(folder / "model" / "model.json")

    def endpoint(features, shift=0.0):
        row = pd.DataFrame([features], dtype="float32")
        shap = shap_values(model, row).iloc[0].astype(float).to_dict()
        shap["amount"] += shift
        return {"score": float(score(model, row)[0]), "shap": shap}

    good = check_endpoint(endpoint, folder / "prepared", folder / "model")
    assert good.matches and good.transactions == 30
    bad = check_endpoint(lambda f: endpoint(f, 0.01), folder / "prepared", folder / "model")
    assert not bad.matches and bad.shap_gap == pytest.approx(0.01, abs=1e-4)


def test_report_covers_both_views(trained):
    folder, summary, metrics = trained
    assert metrics["fraud_only_cards"] == 1
    assert metrics["all"]["fraud"] - metrics["without_fraud_only_cards"]["fraud"] == 5
    report = (folder / "report.md").read_text()
    assert f"{metrics['all']['pr_auc']:.3f}" in report
    assert f"{metrics['without_fraud_only_cards']['pr_auc']:.3f}" in report
    assert "cust_" not in report and "\u2014" not in report
    assert [e["decision"] for e in summary["examples"]] == ["decline", "refer", "approve"]


def test_wrong_columns_stop(trained, tmp_path):
    make_split(np.random.default_rng(1), tmp_path, "train")
    path = tmp_path / "features" / "train" / "features.parquet"
    pd.read_parquet(path).assign(age=40).to_parquet(path, index=False)
    with pytest.raises(ValueError, match="don't match"):
        load_split(tmp_path, "train")


def test_cutoffs_meet_their_goals():
    rng = np.random.default_rng(2)
    fraud = rng.random(20_000) < 0.05
    scores = np.clip(rng.normal(np.where(fraud, 0.7, 0.3), 0.13), 0.001, 0.999).round(3)
    cutoffs = pick_cutoffs(scores, fraud)
    result = measure(scores, fraud, cutoffs)
    assert result["decline_precision"] >= 0.99
    assert result["flagged_recall"] >= 0.95
    assert cutoffs.refer < cutoffs.decline


def test_cutoffs_when_the_model_is_perfect():
    cutoffs = pick_cutoffs(np.array([0.1, 0.2, 0.8, 0.9]), np.array([False, False, True, True]))
    assert cutoffs == Cutoffs(refer=0.8, decline=0.8)


def test_cutoffs_need_a_good_enough_model():
    with pytest.raises(ValueError, match="99%"):
        pick_cutoffs(np.array([0.9, 0.8, 0.1]), np.array([False, True, False]))


@pytest.mark.parametrize(
    ("score", "expected"),
    [(0.95, "decline"), (0.9, "decline"), (0.89, "refer"), (0.1, "refer"), (0.09, "approve")],
)
def test_decide(score, expected):
    assert decide(score, Cutoffs(refer=0.1, decline=0.9)) == expected


def test_measure_counts():
    scores = np.array([0.95, 0.95, 0.5, 0.5, 0.5, 0.01, 0.01, 0.01])
    fraud = np.array([True, False, True, False, False, True, False, False])
    m = measure(scores, fraud, Cutoffs(refer=0.1, decline=0.9))
    assert (m["fraud_declined"], m["fraud_referred"], m["fraud_approved"]) == (1, 1, 1)
    assert (m["good_declined"], m["good_referred"], m["good_approved"]) == (1, 2, 2)
    assert m["decline_precision"] == 0.5
    assert m["flagged_precision"] == pytest.approx(2 / 5)
    assert m["review_rate"] == pytest.approx(3 / 8)
    json.dumps(m)  # plain numbers, so it can be saved


def test_cli_says_what_to_run_first(tmp_path, capsys):
    folders = ["--prepared-dir", str(tmp_path / "none"), "--model-dir", str(tmp_path / "none")]
    assert main(["train", *folders]) == 1
    assert main(["evaluate", *folders]) == 1
    assert capsys.readouterr().err.count("first") == 2
