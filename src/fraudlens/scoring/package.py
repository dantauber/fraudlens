"""Pack the scoring Lambda function into the zip file AWS runs.

It holds only the few plain Python files the function needs, plus the cutoffs from training, so the
function always uses the cutoffs that go with the model. boto3 comes with Lambda, and pyarrow comes
from AWS's pandas layer.
"""

import json
import zipfile
from pathlib import Path

import fraudlens

PACKAGE_FILE = "scoring-lambda.zip"
CUTOFFS_FILE = "fraudlens/scoring/cutoffs.json"
MODULES = (
    "__init__.py",
    "model/__init__.py",
    "model/decision.py",
    "model/reasons.py",
    "scoring/__init__.py",
    "scoring/handler.py",
    "scoring/rules.py",
)


def package_lambda(model_dir: Path) -> Path:
    cutoffs = json.loads((model_dir / "training.json").read_text())["cutoffs"]
    source = Path(fraudlens.__file__).parent
    package = model_dir / PACKAGE_FILE
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in MODULES:
            _add(archive, f"fraudlens/{name}", (source / name).read_text())
        _add(archive, CUTOFFS_FILE, json.dumps(cutoffs))
    return package


def _add(archive: zipfile.ZipFile, name: str, content: str) -> None:
    """Lambda needs the files to be readable by everyone. The fixed date keeps rebuilds the same."""
    entry = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    entry.external_attr = 0o644 << 16
    archive.writestr(entry, content, zipfile.ZIP_DEFLATED)
