"""Check the function for the reveal, the web requests, and what the web stack allows."""

import base64
import importlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

from fraudlens.answers.package import MODULES
from fraudlens.cli import main
from fraudlens.web_request import read_body

ROOT = Path(__file__).parents[1]
TEMPLATE = (ROOT / "infra" / "web.yaml").read_text()
ROUTES = re.findall(r"RouteKey: (.+)", TEMPLATE)
ANSWERS = pd.DataFrame(
    {
        "transaction_id": ["a", "b", "c"],
        "is_fraud": pd.Series([1, 0, 0], dtype="int32"),
        "kind": ["fraud", "normal", "unusual"],
    }
)


class FakeS3:
    """Only has the one file the function's role can read."""

    def get_object(self, Bucket, Key):
        assert (Bucket, Key) == ("test-bucket", "prepared/answers/demo_queue/answers.parquet")
        body = io.BytesIO()
        ANSWERS.to_parquet(body, index=False)
        return {"Body": io.BytesIO(body.getvalue())}


@pytest.fixture
def answers(tmp_path, monkeypatch):
    """The function as Lambda would load it: only the zip's own copy of fraudlens."""
    assert main(["package-answers-lambda", "--out-dir", str(tmp_path)]) == 0
    unpacked = tmp_path / "unpacked"
    with zipfile.ZipFile(tmp_path / "answers-lambda.zip") as archive:
        archive.extractall(unpacked)
    saved = {k: sys.modules.pop(k) for k in list(sys.modules) if k.split(".")[0] == "fraudlens"}
    monkeypatch.syspath_prepend(str(unpacked))
    monkeypatch.setenv("BUCKET", "test-bucket")
    monkeypatch.setattr("boto3.client", lambda service: {"s3": FakeS3()}[service])
    module = importlib.import_module("fraudlens.answers.handler")
    assert module.__file__.startswith(str(unpacked))
    assert len([k for k in sys.modules if k.split(".")[0] == "fraudlens"]) == len(MODULES)
    yield lambda **sent: module.handler({"requestContext": {}, "pathParameters": sent})
    for name in [k for k in sys.modules if k.split(".")[0] == "fraudlens"]:
        del sys.modules[name]
    sys.modules.update(saved)


@pytest.mark.parametrize(("pick", "expected"), [("fraud", "a"), ("tricky", "c")])
def test_a_pick_returns_only_an_id(answers, pick, expected):
    assert answers(pick=pick) == {"transaction_id": expected}


def test_reveal(answers):
    assert answers(transaction_id="a") == {"is_fraud": True}
    assert answers(transaction_id="b") == {"is_fraud": False}
    assert "error" in answers(transaction_id="someone else's")
    assert "error" in answers(pick="normal")


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        ({"body": '{"pick": "random"}'}, {"pick": "random"}),
        ({"body": base64.b64encode(b'{"a": 1}').decode(), "isBase64Encoded": True}, {"a": 1}),
        ({"body": "not json"}, {}),
        ({"body": "[1]"}, {}),
        ({}, {}),
    ],
)
def test_read_body(event, expected):
    assert read_body(event) == expected


def test_every_route_needs_a_sign_in():
    assert len(ROUTES) == 5
    assert TEMPLATE.count("AuthorizationType: JWT") == TEMPLATE.count("AuthorizerId:") == 5
    assert "AllowAdminCreateUserOnly: true" in TEMPLATE


def test_the_page_only_calls_routes_that_exist():
    script = (ROOT / "web" / "api.js").read_text()
    calls = re.findall(r'request\("(\w+)", ["`](/[^"`]+)', script)
    called = {f"{method} /api{re.sub(r'[$]{.+?[})]+', '{}', path)}" for method, path in calls}
    assert called == {re.sub(r"{\w+}", "{}", route) for route in ROUTES}


def test_only_the_demo_answers_can_be_read():
    readable = re.findall(r"arn:aws:s3:::\$\{BucketName\}(\S*)", TEMPLATE)
    assert readable == ["/prepared/answers/demo_queue/answers.parquet"]
    chat = (ROOT / "infra" / "chat.yaml").read_text()
    assert "NeverReadTheAnswerKey" in chat


def test_the_deployed_page_leaves_out_the_samples():
    steps = (ROOT / "docs" / "deploy-web-app.md").read_text()
    assert '--exclude "sample-*"' in steps and "--exclude config.js" in steps


def test_the_page_config_has_the_settings_the_scripts_read():
    config = re.search(r"window\.FRAUDLENS_CONFIG = \{(.+?)\};'", TEMPLATE)[1]
    scripts = [(ROOT / "web" / name).read_text() for name in ("api.js", "sign-in.js")]
    read = {n for s in scripts for n in re.search(r"const \{(.+?)\} = w", s)[1].split(", ")}
    assert set(re.findall(r"(\w+): ", config)) == {name.strip() for name in read}


def test_no_account_ids_in_the_stack():
    ids = set(re.findall(r"(?<!\d)\d{12}(?!\d)", TEMPLATE + json.dumps(ROUTES)))
    assert ids == {"336392948345"}  # AWS's own account, for its pandas layer
