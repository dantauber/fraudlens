"""Check that the live SageMaker endpoint gives the same answers as the local model.

It scores a few validation transactions both ways, spread across approve, refer, and decline.
Only model features are sent, so no card numbers, names, or IDs.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from fraudlens.model.data import load_split
from fraudlens.model.decision import Cutoffs, decide
from fraudlens.model.score import load_model, score, shap_values

REGION = "us-west-2"
# The endpoint runs on a different kind of computer, so the last few decimals can differ.
TOLERANCE = 1e-4


@dataclass(frozen=True)
class Check:
    transactions: int
    score_gap: float  # the biggest difference in any score
    shap_gap: float  # the biggest difference in any SHAP value
    decisions_changed: int

    @property
    def matches(self) -> bool:
        gap = max(self.score_gap, self.shap_gap)
        return gap <= TOLERANCE and self.decisions_changed == 0


def sagemaker_call(endpoint_name: str) -> Callable[[dict], dict]:
    import boto3

    client = boto3.client("sagemaker-runtime", region_name=REGION)

    def call(features: dict) -> dict:
        response = client.invoke_endpoint(
            EndpointName=endpoint_name,
            ContentType="application/json",
            Body=json.dumps({"features": features}),
        )
        return json.loads(response["Body"].read())

    return call


def check_endpoint(
    call: Callable[[dict], dict], prepared_dir: Path, model_dir: Path, per_decision: int = 10
) -> Check:
    cutoffs = Cutoffs(**json.loads((model_dir / "training.json").read_text())["cutoffs"])
    model = load_model(model_dir / "model.json")
    features = load_split(prepared_dir, "validation").features
    scores = score(model, features)

    decisions = np.array([decide(s, cutoffs) for s in scores])
    rng = np.random.default_rng(0)
    groups = [np.flatnonzero(decisions == d) for d in ("approve", "refer", "decline")]
    picked = np.concatenate([rng.permutation(group)[:per_decision] for group in groups])
    sample = features.iloc[picked]
    shap = shap_values(model, sample).to_numpy()

    score_gap = shap_gap = 0.0
    changed = 0
    for i, row in enumerate(picked):
        sent = {k: None if np.isnan(v) else float(v) for k, v in sample.iloc[i].items()}
        result = call(sent)
        returned = np.array([result["shap"][name] for name in features.columns])
        score_gap = max(score_gap, abs(result["score"] - float(scores[row])))
        shap_gap = max(shap_gap, float(np.abs(returned - shap[i]).max()))
        changed += decide(result["score"], cutoffs) != decisions[row]
    return Check(len(picked), score_gap, shap_gap, changed)
