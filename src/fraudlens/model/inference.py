"""The script SageMaker runs to score one transaction.

It gets packed into model.tar.gz next to the model, and AWS's XGBoost container calls the four
functions below. The container only gets this one file, on Python 3.12, so it can't import the rest
of fraudlens. It doesn't know the cutoffs either. The scoring Lambda function applies those.

Request, with every model feature and null for a blank one:
    {"features": {"amount": 470.34, "distance_from_home_km": null, ...}}

Response, with one SHAP value per feature. Positive pushed the score up, negative pushed it down:
    {"score": 0.465, "shap": {"amount": 1.27, ...}}
"""

import json
import os

import numpy as np
import xgboost as xgb


def model_fn(model_dir):
    """Load the model once, when the container starts."""
    model = xgb.Booster()
    model.load_model(os.path.join(model_dir, "model.json"))
    return model


def input_fn(body, content_type):
    if content_type.split(";")[0].strip().lower() != "application/json":
        raise ValueError(f"Send application/json, not {content_type}.")
    request = json.loads(body)
    if not isinstance(request, dict) or not isinstance(request.get("features"), dict):
        raise ValueError('Send one transaction as {"features": {...}}.')
    return request["features"]


def predict_fn(features, model):
    # The saved model knows its feature names and their order, so the order sent doesn't matter.
    # A missing feature has to be an error. XGBoost would treat it as blank and score it anyway.
    names = model.feature_names
    missing, unknown = sorted(set(names) - set(features)), sorted(set(features) - set(names))
    if missing or unknown:
        raise ValueError(f"Features don't match the model. Missing: {missing}. Unknown: {unknown}.")

    row = [np.nan if features[name] is None else features[name] for name in names]
    matrix = xgb.DMatrix(np.array([row], dtype="float32"), feature_names=names)
    score = model.predict(matrix)[0]
    # The last SHAP column is the model's starting point, not a feature, so it gets dropped.
    shap = model.predict(matrix, pred_contribs=True)[0]
    return {
        "score": float(score),
        "shap": {name: float(value) for name, value in zip(names, shap[:-1], strict=True)},
    }


def output_fn(prediction, accept):
    """Always JSON, whatever the caller asks for."""
    return json.dumps(prediction), "application/json"
