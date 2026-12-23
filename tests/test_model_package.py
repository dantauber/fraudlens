"""Unpack model.tar.gz the way SageMaker does and call the script inside it."""

import importlib.util
import json
import tarfile

import numpy as np
import pandas as pd
import pytest

from fraudlens.cli import main
from fraudlens.model.package import package_model
from fraudlens.model.score import load_model, score, shap_values
from fraudlens.model.train import to_matrix, xgb
from fraudlens.prep.features import FEATURES


@pytest.fixture(scope="module")
def rows():
    rng = np.random.default_rng(3)
    table = pd.DataFrame(rng.random((300, len(FEATURES))), columns=list(FEATURES))
    table.loc[::3, "distance_from_home_km"] = np.nan
    return table.astype("float32")


@pytest.fixture(scope="module")
def model_dir(tmp_path_factory, rows):
    folder = tmp_path_factory.mktemp("model")
    fraud = (rows["amount"] + rows["distance_from_home_km"].fillna(1) > 1.2).to_numpy()
    params = {"objective": "binary:logistic", "max_depth": 3}
    xgb.train(params, to_matrix(rows, fraud), 20).save_model(folder / "model.json")
    return folder


@pytest.fixture(scope="module")
def endpoint(model_dir, tmp_path_factory):
    """The packaged script and model, called in the same order the container calls them."""
    unpacked = tmp_path_factory.mktemp("unpacked")
    with tarfile.open(package_model(model_dir)) as tar:
        assert sorted(tar.getnames()) == ["code/inference.py", "model.json"]
        assert {entry.uname for entry in tar} == {""}
        tar.extractall(unpacked, filter="data")
    spec = importlib.util.spec_from_file_location("inference", unpacked / "code" / "inference.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    model = script.model_fn(str(unpacked))

    def call(body, content_type="application/json"):
        prediction = script.predict_fn(script.input_fn(body, content_type), model)
        response, response_type = script.output_fn(prediction, "*/*")
        assert response_type == "application/json"
        return json.loads(response)

    return call


def to_request(row: pd.Series) -> dict:
    return {name: None if np.isnan(value) else float(value) for name, value in row.items()}


def test_endpoint_matches_the_local_model(endpoint, model_dir, rows):
    model = load_model(model_dir / "model.json")
    sample = rows.head(30)
    scores, shap = score(model, sample), shap_values(model, sample)
    for i in range(len(sample)):
        result = endpoint(json.dumps({"features": to_request(sample.iloc[i])}))
        assert result["score"] == pytest.approx(float(scores[i]), abs=1e-6)
        assert result["shap"] == pytest.approx(shap.iloc[i].to_dict(), abs=1e-5)


def test_feature_order_and_bytes_dont_matter(endpoint, rows):
    features = to_request(rows.iloc[0])
    backwards = dict(reversed(features.items()))
    expected = endpoint(json.dumps({"features": features}))
    body = json.dumps({"features": backwards}).encode()
    assert endpoint(body, "application/json; charset=utf-8") == expected


def test_wrong_features_stop(endpoint, rows):
    features = to_request(rows.iloc[0])
    del features["amount"]
    with pytest.raises(ValueError, match=r"Missing: \['amount'\]"):
        endpoint(json.dumps({"features": features}))
    with pytest.raises(ValueError, match=r"Unknown: \['age'\]"):
        endpoint(json.dumps({"features": {**to_request(rows.iloc[0]), "age": 40}}))


@pytest.mark.parametrize("body", ["[1, 2]", "{}", '{"features": [1, 2]}'])
def test_wrong_shape_stops(endpoint, body):
    with pytest.raises(ValueError, match="one transaction"):
        endpoint(body)


def test_only_json(endpoint):
    with pytest.raises(ValueError, match="text/csv"):
        endpoint("1,2,3", "text/csv")


def test_cli_packages_the_model(model_dir, tmp_path, capsys):
    before = (model_dir / "model.json").read_bytes()
    assert main(["package", "--model-dir", str(model_dir)]) == 0
    assert (model_dir / "model.json").read_bytes() == before
    assert main(["package", "--model-dir", str(tmp_path)]) == 1
    assert "fraudlens train" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())
