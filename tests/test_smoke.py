"""Smoke tests for the package and CLI. These run offline."""

import pytest

from fraudlens import __version__
from fraudlens.cli import main


def test_cli_prints_help(capsys):
    assert main([]) == 0
    assert "usage: fraudlens" in capsys.readouterr().out


def test_cli_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out
