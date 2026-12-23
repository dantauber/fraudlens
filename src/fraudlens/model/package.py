"""Pack the trained model and its inference script into the one file SageMaker loads.

SageMaker unpacks it to /opt/ml/model:

    model.json
    code/inference.py

The XGBoost container doesn't look in code/ by itself. The SageMaker model needs these settings:

    SAGEMAKER_PROGRAM=inference.py
    SAGEMAKER_SUBMIT_DIRECTORY=/opt/ml/model/code
    PIP_TARGET=/tmp/fraudlens-code
    PYTHONPATH=/opt/ml/model/code

The container pip installs the script when it starts. On a serverless endpoint it can't write to its
own Python environment, so that install fails unless PIP_TARGET sends it to /tmp. PYTHONPATH is how
Python then finds the script.
"""

import tarfile
from pathlib import Path

PACKAGE_FILE = "model.tar.gz"
SCRIPT = Path(__file__).with_name("inference.py")


def package_model(model_dir: Path) -> Path:
    """Write model.tar.gz next to model.json, which is only read."""
    package = model_dir / PACKAGE_FILE
    contents = {"model.json": model_dir / "model.json", "code/inference.py": SCRIPT}
    for path in contents.values():
        if not path.exists():
            raise FileNotFoundError(2, "No such file", str(path))
    with tarfile.open(package, "w:gz") as tar:
        for name, path in contents.items():
            tar.add(path, arcname=name, filter=_plain)
    return package


def _plain(entry: tarfile.TarInfo) -> tarfile.TarInfo:
    """Leave out this computer's user name, and make sure the container can read the file."""
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = ""
    entry.mode = 0o644
    return entry
