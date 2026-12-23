"""Train the XGBoost model.

Each candidate learns from the training set and is graded on the validation set. The grade is
PR-AUC, which looks at how well fraud is ranked above good transactions. Accuracy would be useless
here: approving everything is already 99.4% accurate.
"""

import logging

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

from fraudlens.model import openmp  # noqa: F401, must come before xgboost

import xgboost as xgb  # isort: skip

log = logging.getLogger(__name__)

SEED = 20261222
MAX_TREES = 1000
STOP_AFTER = 40  # stop adding trees after this many in a row without a better validation PR-AUC

# There's no extra weight on fraud. Weighting would inflate the scores, and leaving it out keeps
# a score of 0.9 close to "90% of transactions like this are fraud".
FIXED_PARAMS = {
    "objective": "binary:logistic",
    "eval_metric": "aucpr",
    "tree_method": "hist",
    "eta": 0.1,
    "subsample": 0.8,
    "colsample_bytree": 0.8,
    "seed": SEED,
}

# max_depth is how many questions a tree can ask in a row. min_child_weight stops a tree from
# making a rule out of a handful of transactions.
CANDIDATES = [
    {"max_depth": depth, "min_child_weight": weight} for depth in (4, 6, 8) for weight in (1, 10)
]


def to_matrix(features: pd.DataFrame, is_fraud: np.ndarray | None = None) -> xgb.DMatrix:
    """XGBoost's own table format."""
    return xgb.DMatrix(features.to_numpy(), is_fraud, feature_names=list(features.columns))


def train_one(params: dict, train: xgb.DMatrix, validation: xgb.DMatrix) -> xgb.Booster:
    model = xgb.train(
        FIXED_PARAMS | params,
        train,
        num_boost_round=MAX_TREES,
        evals=[(validation, "validation")],
        early_stopping_rounds=STOP_AFTER,
        verbose_eval=False,
    )
    # Drop the trees after the best one, so every later use of the model gives the same score.
    return model[: model.best_iteration + 1]


def pr_auc_on(model: xgb.Booster, matrix: xgb.DMatrix) -> float:
    return float(average_precision_score(matrix.get_label(), model.predict(matrix)))


def tune(
    train: xgb.DMatrix, validation: xgb.DMatrix, candidates: list[dict] = CANDIDATES
) -> tuple[xgb.Booster, list[dict]]:
    """Train every candidate. Returns the best model and a row of results for each one."""
    best_model, best_pr_auc, results = None, -1.0, []
    for params in candidates:
        model = train_one(params, train, validation)
        pr_auc = pr_auc_on(model, validation)
        results.append({**params, "trees": model.num_boosted_rounds(), "pr_auc": pr_auc})
        log.info("%s", results[-1])
        if pr_auc > best_pr_auc:
            best_model, best_pr_auc = model, pr_auc
    return best_model, results
