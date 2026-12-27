"""Pack the chat Lambda function into the zip file AWS runs.

Unlike the scoring function, this one needs the Anthropic SDK and the MCP package. uv downloads the
Linux builds of the versions in uv.lock, so it works from a Mac without Docker. boto3 comes with
Lambda.
"""

import subprocess
import tempfile
import zipfile
from pathlib import Path

import fraudlens

PACKAGE_FILE = "chat-lambda.zip"
LIBRARIES = ("anthropic", "mcp")
MODULES = (
    "__init__.py",
    "chat/__init__.py",
    "chat/assistant.py",
    "chat/handler.py",
    "lookup/__init__.py",
    "lookup/queries.py",
    "lookup/runner.py",
    "lookup/tools.py",
    "web_request.py",
)


def package_chat_lambda(out_dir: Path) -> Path:
    source = Path(fraudlens.__file__).parent
    out_dir.mkdir(parents=True, exist_ok=True)
    package = out_dir / PACKAGE_FILE
    with tempfile.TemporaryDirectory() as folder:
        libraries = Path(folder) / "libraries"
        install_libraries(libraries)
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(libraries.rglob("*")):
                name = path.relative_to(libraries)
                if path.is_file() and name.parts[0] != "bin" and "__pycache__" not in name.parts:
                    _add(archive, name.as_posix(), path.read_bytes())
            for name in MODULES:
                _add(archive, f"fraudlens/{name}", (source / name).read_bytes())
    return package


def install_libraries(target: Path) -> None:
    project = Path(fraudlens.__file__).parents[2]
    versions = target.parent / "versions.txt"
    export = ["uv", "export", "--quiet", "--frozen", "--no-emit-project", "--no-hashes"]
    subprocess.run([*export, "--output-file", str(versions)], cwd=project, check=True)
    install = ["uv", "pip", "install", "--quiet", "--target", str(target)]
    install += ["--python-platform", "x86_64-manylinux2014", "--python-version", "3.11"]
    install += ["--only-binary", ":all:", "--constraints", str(versions)]
    subprocess.run([*install, *LIBRARIES], cwd=project, check=True)


def _add(archive: zipfile.ZipFile, name: str, content: bytes) -> None:
    """Lambda needs the files to be readable by everyone. The fixed date keeps rebuilds the same."""
    entry = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    entry.external_attr = 0o644 << 16
    archive.writestr(entry, content, zipfile.ZIP_DEFLATED)
