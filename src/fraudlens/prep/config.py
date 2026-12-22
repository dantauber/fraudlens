"""Settings for the data prep job. They come from environment variables (see .env.example)."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SEED = 20261222


class PrepError(Exception):
    """A problem with the settings or the data. Messages must never include a card number."""


@dataclass(frozen=True)
class PrepConfig:
    """With the defaults, the job runs offline and makes no AWS calls."""

    raw_dir: Path = Path("data")
    out_dir: Path = Path("data/prepared")
    tokenizer: str = "local"  # "local" or "kms"
    kms_key_id: str = ""
    upload: bool = False
    bucket: str = ""
    region: str = "us-west-2"
    seed: int = DEFAULT_SEED

    def __post_init__(self) -> None:
        if self.tokenizer not in ("local", "kms"):
            raise PrepError("FRAUDLENS_TOKENIZER must be 'local' or 'kms'.")
        if self.tokenizer == "kms" and not _filled_in(self.kms_key_id):
            raise PrepError("FRAUDLENS_TOKENIZER=kms needs KMS_KEY_ID.")
        if self.upload and not _filled_in(self.bucket):
            raise PrepError("FRAUDLENS_UPLOAD=true needs S3_BUCKET.")
        if self.upload and self.tokenizer != "kms":
            # Tokens made with the local test key shouldn't end up in the real bucket.
            raise PrepError("FRAUDLENS_UPLOAD=true needs FRAUDLENS_TOKENIZER=kms.")

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        raw_dir: Path | None = None,
        out_dir: Path | None = None,
    ) -> "PrepConfig":
        """Read settings from the environment. Arguments passed in win over the environment."""
        env = os.environ if env is None else env
        raw = raw_dir or Path(env.get("FRAUDLENS_RAW_DIR") or "data")
        upload = (env.get("FRAUDLENS_UPLOAD") or "false").strip().lower()
        if upload not in ("true", "false"):
            raise PrepError("FRAUDLENS_UPLOAD must be 'true' or 'false'.")
        return cls(
            raw_dir=raw,
            out_dir=out_dir or raw / "prepared",
            tokenizer=(env.get("FRAUDLENS_TOKENIZER") or "local").strip().lower(),
            kms_key_id=(env.get("KMS_KEY_ID") or "").strip(),
            upload=upload == "true",
            bucket=(env.get("S3_BUCKET") or "").strip(),
            region=(env.get("AWS_REGION") or "us-west-2").strip(),
        )


def _filled_in(value: str) -> bool:
    """False for blanks and for the <placeholders> in .env.example."""
    return bool(value) and "<" not in value
