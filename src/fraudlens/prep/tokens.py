"""Swap card numbers for tokens.

A token is a keyed hash (HMAC-SHA256) of the card number. A plain hash wouldn't be enough: there
are few enough possible card numbers that someone could hash them all and look up a match.
"""

import hashlib
import hmac
import logging
import os
import secrets
from collections.abc import Callable
from pathlib import Path

import pandas as pd

from fraudlens.prep.config import PrepConfig, PrepError

log = logging.getLogger(__name__)

Mac = Callable[[bytes], bytes]
LOCAL_KEY_FILE = ".local_token_key"


def local_mac(raw_dir: Path) -> Mac:
    """For offline runs: a random key, created once and kept next to the raw data."""
    path = raw_dir / LOCAL_KEY_FILE
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_bytes(32))
    key = path.read_bytes()
    if len(key) != 32:
        raise PrepError(f"{path} should hold a 32-byte key. Delete it to get a new one.")
    return lambda message: hmac.new(key, message, hashlib.sha256).digest()


def kms_mac(client, key_id: str) -> Mac:
    """Use an HMAC_256 key in AWS KMS. The key never leaves KMS."""

    def mac(message: bytes) -> bytes:
        response = client.generate_mac(KeyId=key_id, MacAlgorithm="HMAC_SHA_256", Message=message)
        return response["Mac"]

    return mac


def make_mac(config: PrepConfig) -> Mac:
    if config.tokenizer == "local":
        return local_mac(config.raw_dir)
    import boto3
    from botocore.config import Config

    # At debug level, botocore logs request bodies, and these ones hold card numbers.
    logging.getLogger("botocore").setLevel(logging.WARNING)
    client = boto3.client(
        "kms",
        region_name=config.region,
        config=Config(retries={"mode": "standard", "max_attempts": 8}),
    )
    return kms_mac(client, config.kms_key_id)


def tokenize(df: pd.DataFrame, mac: Mac) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Take the card number out of the transactions.

    Returns the transactions with a customer_code in place of the card number, and a table with
    one row per card. Each unique card is hashed once. In Sparkov, each customer has one card.
    """
    # Codes follow the order cards first appear, so they don't depend on the key.
    codes, cards = pd.factorize(df["cc_num"])
    numbers = [str(card) for card in cards]
    if not all(n.isascii() and n.isdigit() and 11 <= len(n) <= 19 for n in numbers):
        raise PrepError("Found a card number that isn't 11 to 19 digits.")

    tokens = ["tok_" + mac(n.encode()).hex()[:32] for n in numbers]
    if len(set(tokens)) != len(tokens):
        raise PrepError("Two cards got the same token.")

    card_table = pd.DataFrame(
        {
            "customer_code": range(len(numbers)),
            "customer_id": [_customer_id(t) for t in tokens],
            "card_token": tokens,
            # On a short card number, six digits plus the last four is nearly the whole number.
            "card_bin": [n[:6] if len(n) >= 15 else None for n in numbers],
            "card_last4": [n[-4:] for n in numbers],
        }
    )
    if card_table["customer_id"].duplicated().any():
        raise PrepError("Two customers got the same ID.")
    df = df.drop(columns="cc_num")
    df["customer_code"] = codes.astype("int32")
    log.info("Tokenized %d cards", len(tokens))
    return df, card_table


def _customer_id(token: str) -> str:
    """An ID for Claude to use. It comes from the token, so it says nothing about the person."""
    return "C" + hashlib.sha256(f"customer:{token}".encode()).hexdigest()[:10].upper()
