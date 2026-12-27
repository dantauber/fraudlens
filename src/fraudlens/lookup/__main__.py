"""Start the MCP server, or check the tools: python -m fraudlens.lookup [--check] [--local DIR]"""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from fraudlens.lookup.check import run_checks
from fraudlens.lookup.runner import AthenaRunner, LocalRunner
from fraudlens.lookup.tools import build_server


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m fraudlens.lookup", description="Claude's lookup tools, as an MCP server."
    )
    parser.add_argument("--check", action="store_true", help="run every tool once, then stop")
    parser.add_argument(
        "--local",
        type=Path,
        metavar="DIR",
        help="use the Parquet files in DIR instead of Athena, such as data/prepared",
    )
    args = parser.parse_args()
    # Standard output belongs to the MCP connection, so logs go to standard error.
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    logging.getLogger("botocore").setLevel(logging.WARNING)

    runner = AthenaRunner.from_env() if args.local is None else LocalRunner(args.local)
    server = build_server(runner)
    if args.check:
        return asyncio.run(run_checks(server))
    server.run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
