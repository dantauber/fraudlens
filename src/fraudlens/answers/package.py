"""Pack the answers Lambda function into the zip file AWS runs.

boto3 comes with Lambda, and pyarrow comes from AWS's pandas layer.
"""

import zipfile
from pathlib import Path

import fraudlens

PACKAGE_FILE = "answers-lambda.zip"
MODULES = ("__init__.py", "answers/__init__.py", "answers/handler.py")


def package_answers_lambda(out_dir: Path) -> Path:
    source = Path(fraudlens.__file__).parent
    out_dir.mkdir(parents=True, exist_ok=True)
    package = out_dir / PACKAGE_FILE
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in MODULES:
            _add(archive, f"fraudlens/{name}", (source / name).read_text())
    return package


def _add(archive: zipfile.ZipFile, name: str, content: str) -> None:
    """Lambda needs the files to be readable by everyone. The fixed date keeps rebuilds the same."""
    entry = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    entry.external_attr = 0o644 << 16
    archive.writestr(entry, content, zipfile.ZIP_DEFLATED)
