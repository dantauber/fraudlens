"""Explain transactions from a full prep and training run on made-up data."""

import json

import numpy as np
import pandas as pd
import pytest

from fraudlens.cli import main
from fraudlens.model.data import load_split
from fraudlens.model.explain import explain
from fraudlens.model.pipeline import run_training
from fraudlens.model.score import load_model, score
from fraudlens.prep.config import PrepConfig
from fraudlens.prep.pipeline import run


@pytest.fixture(scope="module")
def folders(raw_dir, tmp_path_factory):
    folder = tmp_path_factory.mktemp("explain")
    prepared, model = folder / "prepared", folder / "model"
    run(PrepConfig(raw_dir=raw_dir, out_dir=prepared), {"fraud": 30, "normal": 15, "unusual": 10})
    run_training(prepared, model, [{"max_depth": 3, "min_child_weight": 1}])
    return prepared, model


def ids(prepared, split):
    return pd.read_parquet(prepared / "feature_ids" / split / "ids.parquet")["transaction_id"]


@pytest.mark.parametrize("split", ["train", "validation", "test"])
def test_explains_the_right_row(folders, split):
    prepared, model_dir = folders
    data = load_split(prepared, split)
    scores = score(load_model(model_dir / "model.json"), data.features)
    # Two frauds and two good ones, so a mixed-up label or row would show.
    rows = [*np.flatnonzero(data.is_fraud)[:2], *np.flatnonzero(~data.is_fraud)[-2:]]
    for row in rows:
        result = explain(ids(prepared, split).iloc[row], prepared, model_dir)
        assert result.split == split
        assert result.score == pytest.approx(float(scores[row]), abs=1e-6)
        assert result.is_fraud == data.is_fraud[row]
        assert result.transaction["amount"] == pytest.approx(result.features["amount"], abs=0.01)
        assert result.reasons


def test_finds_december_labels(folders):
    prepared, model_dir = folders
    answers = pd.read_parquet(prepared / "answers" / "demo_queue" / "answers.parquet")
    for label in (0, 1):
        transaction_id = answers.loc[answers["is_fraud"] == label, "transaction_id"].iloc[0]
        result = explain(transaction_id, prepared, model_dir)
        assert (result.split, result.is_fraud) == ("demo", label == 1)


def test_cli_prints_the_explanation(folders, capsys):
    prepared, model_dir = folders
    where = ["--prepared-dir", str(prepared), "--model-dir", str(model_dir)]
    assert main(["explain", ids(prepared, "train").iloc[0], *where]) == 0
    text = capsys.readouterr().out
    assert "Real label" in text and "features combined" in text
    assert "The model learned from this transaction" in text

    assert main(["explain", "--split", "demo", "--all", *where]) == 0
    text = capsys.readouterr().out
    assert "(demo data)" in text and "features combined" not in text


def test_cli_errors(folders, tmp_path, capsys):
    prepared, model_dir = folders
    where = ["--prepared-dir", str(prepared), "--model-dir", str(model_dir)]
    assert main(["explain", "nope", *where]) == 1
    assert "no transaction nope" in capsys.readouterr().err
    assert main(["explain", "--prepared-dir", str(tmp_path), "--model-dir", str(tmp_path)]) == 1
    assert "first" in capsys.readouterr().err


def test_cutoffs_come_from_training(folders):
    prepared, model_dir = folders
    cutoffs = json.loads((model_dir / "training.json").read_text())["cutoffs"]
    result = explain(ids(prepared, "validation").iloc[0], prepared, model_dir)
    assert (result.decision == "decline") == (result.score >= cutoffs["decline"])
