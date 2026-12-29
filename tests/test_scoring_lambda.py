"""Unpack the Lambda zip the way AWS does and call the function inside it, with AWS faked."""

import importlib
import io
import json
import re
import sys
import zipfile
from types import SimpleNamespace

import pandas as pd
import pytest
from botocore.exceptions import ClientError

from fraudlens.cli import main
from fraudlens.prep.features import CATEGORIES, FEATURES
from fraudlens.scoring.package import MODULES, package_lambda

DETAILS = {
    "card_token": "tok_secret",
    "card_bin": "408909",
    "card_last4": "3451",
    "merchant": "Kiehn Inc",
    "category": "shopping_net",
    "home_city": "Pea Ridge",
    "home_state": "AR",
    "ip_address": "198.18.0.5",
    "device_id": "dev_1",
}


def make_row(transaction_id, **changes):
    features = dict.fromkeys(FEATURES, 1.0) | {f"category_{c}": 0.0 for c in CATEGORIES}
    features |= {"category_shopping_net": 1.0, "amount": 50.0, "hour": 14.0}
    features |= {"distance_from_home_km": None, "is_online": True}
    when = pd.Timestamp("2020-12-05 14:03:00")
    ids = {"transaction_id": transaction_id, "customer_id": "C1", "transacted_at": when}
    return ids | DETAILS | features | changes


QUEUE = pd.DataFrame([make_row("quiet"), make_row("late", amount=600.0, hour=23.0)])
QUEUE["distance_from_home_km"] = QUEUE["distance_from_home_km"].astype("float32")
CUSTOMERS = pd.DataFrame({"customer_id": ["C1"], "name": ["Pat Example"], "home_city": ["x"]})


class FakeAws:
    """S3 with only the two files the function's role can read, and an endpoint."""

    def __init__(self):
        self.saved, self.sent = {}, []
        self.score, self.error = 0.05, None
        self.exceptions = SimpleNamespace()

    def client(self, service, **_):
        assert service in ("s3", "sagemaker-runtime")
        return self

    def get_object(self, Bucket, Key):
        assert Bucket == "test-bucket"
        tables = {
            "prepared/demo_queue/queue.parquet": QUEUE,
            "prepared/customers/customers.parquet": CUSTOMERS,
        }
        body = io.BytesIO()
        tables[Key].to_parquet(body, index=False)
        return {"Body": io.BytesIO(body.getvalue())}

    def put_object(self, Bucket, Key, Body, ContentType):
        assert Bucket == "test-bucket"
        self.saved[Key] = json.loads(Body)

    def invoke_endpoint(self, EndpointName, ContentType, Body):
        assert (EndpointName, ContentType) == ("test-endpoint", "application/json")
        if self.error:
            raise self.error
        self.sent.append(json.loads(Body)["features"])
        shap = dict.fromkeys(FEATURES, 0.0) | {"amount": 2.0, "hour": -1.0}
        return {"Body": io.BytesIO(json.dumps({"score": self.score, "shap": shap}).encode())}


@pytest.fixture
def model_dir(tmp_path):
    cutoffs = {"refer": 0.113, "decline": 0.96}
    (tmp_path / "training.json").write_text(json.dumps({"cutoffs": cutoffs}))
    return tmp_path


@pytest.fixture
def aws(model_dir, monkeypatch):
    """The function as Lambda would load it: only the zip's own copy of fraudlens."""
    unpacked = model_dir / "unpacked"
    with zipfile.ZipFile(package_lambda(model_dir)) as archive:
        archive.extractall(unpacked)
    saved = {k: sys.modules.pop(k) for k in list(sys.modules) if k.split(".")[0] == "fraudlens"}
    monkeypatch.syspath_prepend(str(unpacked))
    monkeypatch.setenv("BUCKET", "test-bucket")
    monkeypatch.setenv("ENDPOINT_NAME", "test-endpoint")
    fake = FakeAws()
    monkeypatch.setattr("boto3.client", fake.client)
    module = importlib.import_module("fraudlens.scoring.handler")
    assert module.__file__.startswith(str(unpacked))
    fake.handler = module.handler
    fake.loaded = [k for k in sys.modules if k.split(".")[0] == "fraudlens"]
    yield fake
    for name in [k for k in sys.modules if k.split(".")[0] == "fraudlens"]:
        del sys.modules[name]
    sys.modules.update(saved)


def test_approves_and_saves(aws):
    response = aws.handler({"transaction_id": "quiet"})
    result = response["result"]
    assert result["decision"] == result["model_decision"] == "approve"
    assert result["score"] == 0.05 and result["model_available"] is True
    # What kept the score down, then what pushed it up.
    assert [(r["code"], r["push"]) for r in result["reasons"]] == [("time", -1.0), ("amount", 2.0)]
    assert response["transaction"]["customer_name"] == "Pat Example"
    assert response["transaction"]["transacted_at"] == "2020-12-05T14:03:00"

    (key, saved), *others = aws.saved.items()
    assert not others and saved == result
    assert re.fullmatch(r"scores/scored_date=\d{4}-\d\d-\d\d/[0-9a-f-]{36}\.json", key)


def test_middle_score_goes_to_an_analyst(aws):
    aws.score = 0.5
    result = aws.handler({"transaction_id": "quiet"})["result"]
    assert result["decision"] == result["model_decision"] == "refer"
    assert [r["code"] for r in result["reasons"]] == ["amount"]  # what pushed it up


def test_high_score_declines(aws):
    aws.score = 0.96
    result = aws.handler({"transaction_id": "quiet"})["result"]
    assert result["decision"] == result["model_decision"] == "decline"


def test_only_the_score_decides(aws):
    result = aws.handler({"transaction_id": "late"})["result"]  # large, late at night, low score
    assert result["decision"] == "approve"
    assert {r["source"] for r in result["reasons"]} == {"model"}


def test_sends_every_feature_and_nothing_else(aws):
    aws.handler({"transaction_id": "quiet"})
    assert set(aws.sent[0]) == set(FEATURES)
    assert aws.sent[0]["distance_from_home_km"] is None
    assert aws.sent[0]["is_online"] == 1.0


def test_goes_to_an_analyst_when_the_model_is_down(aws, caplog):
    aws.error = ClientError({"Error": {"Code": "ValidationError"}}, "InvokeEndpoint")
    result = aws.handler({"transaction_id": "quiet"})["result"]
    assert result["decision"] == "refer"
    assert result["score"] is None and result["model_decision"] is None
    assert result["model_available"] is False
    assert [r["code"] for r in result["reasons"]] == ["model_unavailable"]
    assert "MODEL_UNAVAILABLE" in caplog.text
    assert list(aws.saved.values()) == [result]


def test_odd_score_counts_as_model_down(aws):
    aws.score = 7
    result = aws.handler({"transaction_id": "quiet"})["result"]
    assert result["model_available"] is False and result["decision"] == "refer"


def test_nothing_private_or_secret_gets_out(aws):
    response = aws.handler({"transaction_id": "late"})
    text = json.dumps(response) + json.dumps(aws.saved)
    for hidden in ("tok_secret", "408909", "is_fraud", "kind"):
        assert hidden not in text
    assert "Pat Example" not in json.dumps(aws.saved)
    assert "Pat Example" not in json.dumps(aws.sent)


def test_random_pick(aws):
    response = aws.handler({"pick": "random"})
    assert response["transaction"]["transaction_id"] in ("quiet", "late")
    assert response["result"]["cutoffs"] == {"refer": 0.113, "decline": 0.96}


@pytest.mark.parametrize("event", [{}, {"pick": "fraud"}])
def test_other_picks_are_refused(aws, event):
    assert "random" in aws.handler(event)["error"]
    assert not aws.saved


@pytest.mark.parametrize("wrong", ["nope", ["quiet"], 5])
def test_unknown_id(aws, wrong):
    assert "demo queue" in aws.handler({"transaction_id": wrong})["error"]
    assert not aws.saved


def test_zip_has_all_it_imports_and_no_more(aws, model_dir):
    needed = {"fraudlens/" + m for m in MODULES} | {"fraudlens/scoring/cutoffs.json"}
    with zipfile.ZipFile(model_dir / "scoring-lambda.zip") as archive:
        assert set(archive.namelist()) == needed
    assert len(aws.loaded) == len(MODULES)


def test_cli_packages_it(model_dir, tmp_path, capsys):
    assert main(["package-lambda", "--model-dir", str(model_dir)]) == 0
    first = (model_dir / "scoring-lambda.zip").read_bytes()
    assert main(["package-lambda", "--model-dir", str(model_dir)]) == 0
    assert (model_dir / "scoring-lambda.zip").read_bytes() == first
    assert main(["package-lambda", "--model-dir", str(tmp_path / "none")]) == 1
    assert "fraudlens train" in capsys.readouterr().err


def test_the_web_page_gets_the_same_response(aws):
    event = {"requestContext": {}, "body": json.dumps({"transaction_id": "quiet"})}
    assert aws.handler(event)["transaction"]["transaction_id"] == "quiet"
    assert "error" in aws.handler({"requestContext": {}, "body": "nonsense"})


def test_waking_the_model_saves_nothing(aws):
    route = {"requestContext": {}, "body": '{"wake": true}'}
    assert aws.handler(route) == {"awake": True}
    assert len(aws.sent) == 1 and not aws.saved
    aws.error = ClientError({"Error": {"Code": "ModelError"}}, "InvokeEndpoint")
    assert aws.handler(route) == {"awake": False}
