"""Command line entry point for FraudLens."""

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from fraudlens import __version__


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI. With no subcommand, it prints help."""
    parser = argparse.ArgumentParser(prog="fraudlens", description="Card fraud analyzer.")
    parser.add_argument("--version", action="version", version=f"fraudlens {__version__}")
    commands = parser.add_subparsers(dest="command")
    prep = commands.add_parser("prep", help="prepare the raw data for training and the demo")
    prep.add_argument("--raw-dir", type=Path, help="folder with the raw Sparkov files")
    prep.add_argument("--out-dir", type=Path, help="where to write the prepared tables")
    args = parser.parse_args(argv)

    if args.command == "prep":
        return _prep(args)
    parser.print_help()
    return 0


def _prep(args: argparse.Namespace) -> int:
    from fraudlens.prep.config import PrepConfig, PrepError
    from fraudlens.prep.pipeline import run

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    try:
        manifest = run(PrepConfig.from_env(raw_dir=args.raw_dir, out_dir=args.out_dir))
    except PrepError as error:
        print(f"Data prep stopped: {error}", file=sys.stderr)
        return 1
    for name, split in manifest["splits"].items():
        rate = split["fraud"] / split["rows"] if split["rows"] else 0
        print(f"{name:<11}{split['rows']:>10,} rows  {split['fraud']:>6,} fraud  {rate:.2%}")
    print("demo queue ", ", ".join(f"{n} {kind}" for kind, n in manifest["demo_queue"].items()))
    return 0
