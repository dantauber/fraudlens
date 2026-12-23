"""The two model commands.

`fraudlens train` uses the training and validation sets to make every choice, then saves the model.
`fraudlens evaluate` scores the test set with that saved model and writes the report. Keeping them
apart means the test set can't influence a choice.
"""

import json
import logging
from dataclasses import asdict
from pathlib import Path

import numpy as np

from fraudlens.model.cutoffs import pick_cutoffs
from fraudlens.model.data import Split, load_split
from fraudlens.model.decision import Cutoffs, decide
from fraudlens.model.metrics import measure
from fraudlens.model.reasons import top_reasons
from fraudlens.model.report import write_report
from fraudlens.model.score import load_model, score, shap_values
from fraudlens.model.train import CANDIDATES, pr_auc_on, to_matrix, train_one, tune, xgb
from fraudlens.prep.features import CATEGORIES

log = logging.getLogger(__name__)

MODEL_FILE = "model.json"
TRAINING_FILE = "training.json"
METRICS_FILE = "test_metrics.json"

# A model with only the basics. How close it gets shows how much of the result comes from
# Sparkov's own simple fraud patterns, and how much from the customer history features.
SIMPLE_FEATURES = ["amount", "hour", *(f"category_{c}" for c in CATEGORIES)]


def run_training(prepared_dir: Path, model_dir: Path, candidates: list[dict] = CANDIDATES) -> dict:
    train, validation = (load_split(prepared_dir, name) for name in ("train", "validation"))
    log.info("Training on %d rows, tuning on %d", len(train.features), len(validation.features))
    train_matrix = to_matrix(train.features, train.is_fraud)
    validation_matrix = to_matrix(validation.features, validation.is_fraud)
    model, results = tune(train_matrix, validation_matrix, candidates)
    best = max(results, key=lambda r: r["pr_auc"])

    scores = score(model, validation.features)
    cutoffs = pick_cutoffs(scores, validation.is_fraud)
    log.info("Picked %s", cutoffs)

    summary = {
        "xgboost_version": xgb.__version__,
        "best": best,
        "candidates": results,
        "cutoffs": asdict(cutoffs),
        "validation": measure(scores, validation.is_fraud, cutoffs),
        "simple_model_pr_auc": _simple_model_pr_auc(train, validation, best),
        "examples": _examples(model, validation, scores, cutoffs),
    }
    model_dir.mkdir(parents=True, exist_ok=True)
    model.save_model(model_dir / MODEL_FILE)
    _write_json(model_dir / TRAINING_FILE, summary)
    return summary


def run_evaluation(prepared_dir: Path, model_dir: Path, report_path: Path) -> dict:
    training = json.loads((model_dir / TRAINING_FILE).read_text())
    cutoffs = Cutoffs(**training["cutoffs"])
    model = load_model(model_dir / MODEL_FILE)
    test = load_split(prepared_dir, "test")
    scores = score(model, test.features)

    odd = np.isin(test.customer_id, _fraud_only_customers(prepared_dir))
    metrics = {
        "all": measure(scores, test.is_fraud, cutoffs),
        "without_fraud_only_cards": measure(scores[~odd], test.is_fraud[~odd], cutoffs),
        "fraud_only_cards": len(np.unique(test.customer_id[odd])),
    }
    _write_json(model_dir / METRICS_FILE, metrics)
    write_report(report_path, training, metrics)
    return metrics


def _simple_model_pr_auc(train: Split, validation: Split, best: dict) -> float:
    params = {k: best[k] for k in ("max_depth", "min_child_weight")}
    matrix = to_matrix(validation.features[SIMPLE_FEATURES], validation.is_fraud)
    model = train_one(params, to_matrix(train.features[SIMPLE_FEATURES], train.is_fraud), matrix)
    return pr_auc_on(model, matrix)


def _examples(model: xgb.Booster, split: Split, scores: np.ndarray, cutoffs: Cutoffs) -> list[dict]:
    """The middle-scoring transaction from each decision, with its reasons."""
    decisions = np.array([decide(s, cutoffs) for s in scores])
    examples = []
    for decision in ("decline", "refer", "approve"):
        rows = np.flatnonzero(decisions == decision)
        if not len(rows):
            continue
        row = rows[np.argsort(scores[rows])[len(rows) // 2]]
        features = split.features.iloc[[row]]
        shap = shap_values(model, features).iloc[0].to_dict()
        reasons = top_reasons(features.iloc[0].to_dict(), shap, raised=decision != "approve")
        examples.append({"decision": decision, "score": float(scores[row]), "reasons": reasons})
    return examples


def _fraud_only_customers(prepared_dir: Path) -> np.ndarray:
    """Customers with no good transactions anywhere. A quirk of Sparkov."""
    splits = [load_split(prepared_dir, name) for name in ("train", "validation", "test")]
    customers = np.concatenate([s.customer_id for s in splits])
    good = ~np.concatenate([s.is_fraud for s in splits])
    return np.setdiff1d(customers, customers[good])


def _write_json(path: Path, content: dict) -> None:
    path.write_text(json.dumps(content, indent=2) + "\n")
