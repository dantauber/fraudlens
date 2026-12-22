"""Write the tables as Parquet, check them for card numbers, and copy them to S3."""

import json
import logging
import re
import shutil
from collections.abc import Collection
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from fraudlens.prep.config import PrepError

log = logging.getLogger(__name__)

TABLES = (
    "transactions",
    "customers",
    "demographics",
    "features",
    "feature_ids",
    "demo_queue",
    "answers",
)
MANIFEST = "manifest.json"
S3_PREFIX = "prepared"
_MARKER = ".fraudlens-output"


def prepare_out_dir(out_dir: Path) -> None:
    """Clear the last run's tables. Won't touch a folder this job didn't create."""
    marker = out_dir / _MARKER
    if out_dir.exists() and any(out_dir.iterdir()) and not marker.exists():
        raise PrepError(f"{out_dir} has files in it that this job didn't write. Pick another.")
    out_dir.mkdir(parents=True, exist_ok=True)
    marker.touch()
    for table in TABLES:
        shutil.rmtree(out_dir / table, ignore_errors=True)
    (out_dir / MANIFEST).unlink(missing_ok=True)


def write_table(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(df, preserve_index=False).replace_schema_metadata(None)
    pq.write_table(table, path, compression="snappy", coerce_timestamps="ms")


def write_manifest(out_dir: Path, manifest: dict) -> None:
    (out_dir / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n")


def output_files(out_dir: Path) -> list[Path]:
    files = [p for t in TABLES for p in sorted((out_dir / t).rglob("*.parquet"))]
    return [*files, out_dir / MANIFEST]


def check_no_card_numbers(out_dir: Path, card_numbers: Collection[str]) -> None:
    """Stop if a full card number shows up anywhere in the output."""
    cards = set(card_numbers)
    as_numbers = np.array([int(c) for c in cards], dtype="int64")
    for path in output_files(out_dir):
        if path.suffix == ".json":
            _check_text(path.read_text(), cards, path)
            continue
        parquet = pq.ParquetFile(path)
        for column in parquet.schema_arrow.names:
            values = parquet.read(columns=[column]).column(0)
            if pa.types.is_dictionary(values.type):
                values = values.cast(values.type.value_type)
            if pa.types.is_string(values.type) or pa.types.is_large_string(values.type):
                _check_text("\n".join(pc.unique(values).drop_null().to_pylist()), cards, path)
            elif pa.types.is_integer(values.type) or pa.types.is_floating(values.type):
                numbers = values.drop_null().to_numpy()
                if np.isin(numbers, as_numbers.astype(numbers.dtype)).any() and (
                    numbers.dtype.itemsize == 8
                ):
                    raise PrepError(f"Found a card number in {path.name}, column {column}.")


def _check_text(text: str, cards: set[str], path: Path) -> None:
    if any(run in cards for run in re.findall(r"\d{11,19}", text)):
        raise PrepError(f"Found a card number in {path.name}.")


def upload(client, out_dir: Path, bucket: str) -> int:
    """Copy the output to S3. The manifest goes last, so its presence means the copy finished."""
    files = output_files(out_dir)
    for path in files:
        client.upload_file(str(path), bucket, f"{S3_PREFIX}/{path.relative_to(out_dir)}")
    log.info("Uploaded %d files to S3", len(files))
    return len(files)
