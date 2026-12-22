"""Load and clean the Sparkov files.

Street address, job, ZIP, city population, and the row number are never read. unix_time isn't
either, because it's about seven years off from the transaction date.
"""

import logging
from pathlib import Path

import pandas as pd
import pyarrow as pa
from pyarrow import csv

from fraudlens.prep.config import PrepError

log = logging.getLogger(__name__)

RAW_FILES = ("fraudTrain.csv", "fraudTest.csv")

_TEXT = pa.dictionary(pa.int32(), pa.string())  # stores each repeated value once
_COLUMNS = {
    "trans_num": pa.string(),
    "trans_date_trans_time": pa.timestamp("s"),
    "cc_num": _TEXT,
    "merchant": _TEXT,
    "category": _TEXT,
    "amt": pa.float64(),
    "first": _TEXT,
    "last": _TEXT,
    "gender": _TEXT,
    "city": _TEXT,
    "state": _TEXT,
    "lat": pa.float64(),
    "long": pa.float64(),
    "dob": pa.date32(),
    "merch_lat": pa.float64(),
    "merch_long": pa.float64(),
    "is_fraud": pa.int8(),
}
_RENAME = {
    "trans_num": "transaction_id",
    "trans_date_trans_time": "transacted_at",
    "amt": "amount",
}


def load_raw(raw_dir: Path) -> pd.DataFrame:
    """Read both raw files into one table. The result still has card numbers in it."""
    tables = []
    for name in RAW_FILES:
        path = raw_dir / name
        if not path.is_file():
            raise PrepError(f"Missing raw file: {path}")
        try:
            tables.append(
                csv.read_csv(
                    path,
                    convert_options=csv.ConvertOptions(
                        include_columns=list(_COLUMNS), column_types=_COLUMNS
                    ),
                )
            )
        except (pa.ArrowInvalid, pa.ArrowKeyError):
            # The original error can quote the bad row, card number included, so drop it.
            raise PrepError(f"{name} isn't in the expected Sparkov format.") from None
    table = pa.concat_tables(tables).unify_dictionaries()
    return table.to_pandas(self_destruct=True, split_blocks=True)


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """Drop duplicates, check the values, tidy the merchant names, and sort by time."""
    df = df.rename(columns=_RENAME)
    before = len(df)
    df = df.drop_duplicates("transaction_id")
    if len(df) < before:
        log.info("Dropped %d duplicate transactions", before - len(df))

    if df.isna().to_numpy().any():
        columns = ", ".join(df.columns[df.isna().any()])
        raise PrepError(f"Missing values in: {columns}")
    if not (df["amount"] > 0).all():
        raise PrepError("Found an amount that isn't above zero.")
    if not df["is_fraud"].isin([0, 1]).all():
        raise PrepError("Found a fraud label that isn't 0 or 1.")

    # Every Sparkov merchant starts with "fraud_", even on good transactions. Left in, it would
    # mislead both the analyst and Claude.
    df["merchant"] = df["merchant"].cat.rename_categories(lambda m: m.removeprefix("fraud_"))
    return df.sort_values(["transacted_at", "transaction_id"], ignore_index=True)
