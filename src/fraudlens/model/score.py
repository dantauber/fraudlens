"""Score transactions and get the SHAP values behind each score.

SHAP splits a score into one number per feature: positive pushed the score up, negative pushed it
down. XGBoost calculates them itself. inference.py does the same for SageMaker, one transaction at a
time, and a test checks that the two match.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from fraudlens.model.train import to_matrix, xgb


def load_model(path: Path) -> xgb.Booster:
    model = xgb.Booster()
    model.load_model(path)
    return model


def score(model: xgb.Booster, features: pd.DataFrame) -> np.ndarray:
    """A fraud score from 0 to 1 for each row."""
    return model.predict(to_matrix(features))


def shap_values(model: xgb.Booster, features: pd.DataFrame) -> pd.DataFrame:
    """One SHAP value per feature for each row. Slow on big tables, so pass only the rows needed.

    XGBoost adds a last column for its starting point, which is the same for every row and isn't a
    reason for anything, so it's dropped.
    """
    values = model.predict(to_matrix(features), pred_contribs=True)
    return pd.DataFrame(values[:, :-1], columns=features.columns, index=features.index)
