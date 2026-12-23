"""Read the prepared features. The model only ever sees the columns listed in FEATURES."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from fraudlens.prep.features import FEATURES


@dataclass(frozen=True)
class Split:
    features: pd.DataFrame
    is_fraud: np.ndarray  # True or False for each row
    customer_id: np.ndarray  # for reporting only, never given to the model


def load_split(prepared_dir: Path, name: str) -> Split:
    table = pd.read_parquet(prepared_dir / "features" / name / "features.parquet")
    ids = pd.read_parquet(prepared_dir / "feature_ids" / name / "ids.parquet")
    expected = ["is_fraud", *FEATURES]
    if list(table.columns) != expected:
        raise ValueError(f"The {name} columns don't match the feature list. Run the prep again.")
    if len(ids) != len(table):
        raise ValueError(f"The {name} features and IDs have different row counts.")
    return Split(
        features=table[list(FEATURES)],
        is_fraud=table["is_fraud"].to_numpy() == 1,
        customer_id=ids["customer_id"].astype(str).to_numpy(),
    )
