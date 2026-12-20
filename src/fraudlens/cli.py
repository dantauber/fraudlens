"""Command line entry point for FraudLens."""

import argparse
from collections.abc import Sequence

from fraudlens import __version__


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI. There are no subcommands yet, so it prints help."""
    parser = argparse.ArgumentParser(prog="fraudlens", description="Card fraud analyzer.")
    parser.add_argument("--version", action="version", version=f"fraudlens {__version__}")
    parser.parse_args(argv)
    parser.print_help()
    return 0
