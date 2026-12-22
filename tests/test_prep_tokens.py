"""Tokenizing, settings, and the KMS call. The KMS client is stubbed."""

import boto3
import pandas as pd
import pytest
from botocore.stub import Stubber

from fraudlens.prep.config import PrepConfig, PrepError
from fraudlens.prep.tokens import kms_mac, local_mac, tokenize

LONG, SHORT = "4000000000000123", "40000000456"


def frame(*cards):
    return pd.DataFrame({"cc_num": pd.Categorical(cards)})


def test_token_replaces_card_number(tmp_path):
    df, cards = tokenize(frame(LONG, SHORT, LONG), local_mac(tmp_path))
    assert "cc_num" not in df
    assert df["customer_code"].tolist() == [0, 1, 0]
    assert cards["card_token"].is_unique and cards["customer_id"].is_unique
    assert not cards.astype(str).isin([LONG, SHORT]).any(axis=None)


def test_short_card_numbers_have_no_bin(tmp_path):
    _, cards = tokenize(frame(LONG, SHORT), local_mac(tmp_path))
    assert cards["card_bin"][0] == "400000"
    assert pd.isna(cards["card_bin"][1])
    assert cards["card_last4"].tolist() == ["0123", "0456"]


def test_local_key_is_private_and_reused(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    first = local_mac(tmp_path)(b"1")
    assert local_mac(tmp_path)(b"1") == first
    assert local_mac(other)(b"1") != first
    assert (tmp_path / ".local_token_key").stat().st_mode & 0o077 == 0


def test_kms_is_called_once_per_card():
    client = boto3.client(
        "kms", region_name="us-west-2", aws_access_key_id="test", aws_secret_access_key="test"
    )
    with Stubber(client) as stub:
        for card, mac in ((LONG, b"a" * 32), (SHORT, b"b" * 32)):
            stub.add_response(
                "generate_mac",
                {"Mac": mac, "MacAlgorithm": "HMAC_SHA_256", "KeyId": "alias/cards"},
                {
                    "KeyId": "alias/cards",
                    "MacAlgorithm": "HMAC_SHA_256",
                    "Message": card.encode(),
                },
            )
        _, cards = tokenize(frame(LONG, SHORT, LONG, SHORT), kms_mac(client, "alias/cards"))
        stub.assert_no_pending_responses()
    assert cards["card_token"].tolist() == ["tok_" + "61" * 16, "tok_" + "62" * 16]


def test_bad_card_number_is_not_in_the_error(tmp_path):
    with pytest.raises(PrepError) as error:
        tokenize(frame(LONG, "4000-0000-0000"), local_mac(tmp_path))
    assert "4000" not in str(error.value)


def test_default_settings_stay_offline():
    config = PrepConfig.from_env({})
    assert config.tokenizer == "local" and not config.upload


@pytest.mark.parametrize(
    "env",
    [
        {"FRAUDLENS_TOKENIZER": "none"},
        {"FRAUDLENS_TOKENIZER": "kms"},
        {"FRAUDLENS_TOKENIZER": "kms", "KMS_KEY_ID": "<your-key>"},
        {"FRAUDLENS_UPLOAD": "yes"},
        {"FRAUDLENS_UPLOAD": "true", "S3_BUCKET": "bucket"},  # local tokens can't be uploaded
        {"FRAUDLENS_UPLOAD": "true", "FRAUDLENS_TOKENIZER": "kms", "KMS_KEY_ID": "key"},
    ],
)
def test_bad_settings_stop_the_job(env):
    with pytest.raises(PrepError):
        PrepConfig.from_env(env)
