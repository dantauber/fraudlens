"""Get XGBoost to load on an Intel Mac.

XGBoost needs the OpenMP library (libomp) for multithreading. Its Mac package doesn't include one,
and Homebrew no longer has a ready-made libomp for Intel Macs. scikit-learn ships its own copy, so
this borrows that. On Linux, which covers CI and SageMaker, it does nothing.

Import this module before xgboost.
"""

import ctypes
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

HOMEBREW_COPY = Path("/usr/local/opt/libomp/lib/libomp.dylib")
NAME_XGBOOST_LOOKS_FOR = "@rpath/libomp.dylib"


def load_openmp() -> None:
    if sys.platform != "darwin" or HOMEBREW_COPY.exists():
        return
    original = Path(find_spec("sklearn").origin).parent / ".dylibs" / "libomp.dylib"
    if not original.exists():
        return  # XGBoost's own error message explains what to install

    # Macs match an already loaded library by the name stored inside it, so the copy gets the name
    # XGBoost asks for. It stays in the virtual environment.
    renamed = Path(sys.prefix) / "lib" / "fraudlens-openmp" / "libomp.dylib"
    if not renamed.exists():
        renamed.parent.mkdir(parents=True, exist_ok=True)
        unfinished = renamed.with_suffix(".tmp")
        shutil.copy(original, unfinished)
        subprocess.run(
            ["install_name_tool", "-id", NAME_XGBOOST_LOOKS_FOR, str(unfinished)],
            check=True,
            capture_output=True,
        )
        unfinished.rename(renamed)
    ctypes.CDLL(str(renamed))


load_openmp()
