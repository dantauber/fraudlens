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
    package_lambda = commands.add_parser("package-lambda", help="pack the scoring Lambda function")
    package_lambda.add_argument("--model-dir", type=Path, default=Path("data/model"))
    package_chat = commands.add_parser("package-chat-lambda", help="pack the chat Lambda function")
    package_chat.add_argument("--out-dir", type=Path, default=Path("data/chat"))
    package_answers = commands.add_parser(
        "package-answers-lambda", help="pack the Lambda function that reveals the true labels"
    )
    package_answers.add_argument("--out-dir", type=Path, default=Path("data/web"))
    check_chat = commands.add_parser(
        "check-chat", help="ask the deployed chat function test questions (costs money)"
    )
    check_chat.add_argument("transaction_id", help="one that has a saved score")
    check_chat.add_argument("--function-name", default="fraudlens-chat")
    check_chat.add_argument(
        "--guardrails-only", action="store_true", help="skip the questions that don't test them"
    )
    train = commands.add_parser("train", help="train the fraud model and pick the cutoffs")
    evaluate = commands.add_parser("evaluate", help="score the test set and write the report")
    package = commands.add_parser("package", help="pack the model for SageMaker")
    check = commands.add_parser("check-endpoint", help="compare SageMaker with the local model")
    check.add_argument("--endpoint-name", default="fraudlens-scoring")
    explain = commands.add_parser("explain", help="show why the model scored a transaction")
    explain.add_argument("transaction_id", nargs="?", help="leave it out to get a random one")
    explain.add_argument(
        "--split",
        choices=("train", "validation", "test", "demo"),
        default="validation",
        help="where a random one comes from",
    )
    explain.add_argument("--all", action="store_true", help="list every feature")
    for command in (train, evaluate, check, explain):
        command.add_argument("--prepared-dir", type=Path, default=Path("data/prepared"))
    for command in (train, evaluate, package, check, explain):
        command.add_argument("--model-dir", type=Path, default=Path("data/model"))
    evaluate.add_argument("--report", type=Path, default=Path("results/model-results.md"))
    args = parser.parse_args(argv)

    if args.command == "prep":
        return _prep(args)
    if args.command == "package-lambda":
        return _package_lambda(args)
    if args.command == "package-chat-lambda":
        return _package_chat_lambda(args)
    if args.command == "package-answers-lambda":
        return _package_answers_lambda(args)
    if args.command == "check-chat":
        return _check_chat(args)
    if args.command == "train":
        return _train(args)
    if args.command == "evaluate":
        return _evaluate(args)
    if args.command == "package":
        return _package(args)
    if args.command == "check-endpoint":
        return _check_endpoint(args)
    if args.command == "explain":
        return _explain(args)
    parser.print_help()
    return 0


def _prep(args: argparse.Namespace) -> int:
    from fraudlens.prep.config import PrepConfig, PrepError
    from fraudlens.prep.pipeline import run

    _show_progress()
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


def _package_lambda(args: argparse.Namespace) -> int:
    from fraudlens.scoring.package import package_lambda

    try:
        package = package_lambda(args.model_dir)
    except FileNotFoundError as error:
        return _missing(error, "fraudlens train")
    print(f"Saved to {package} ({package.stat().st_size / 1e3:.0f} KB)")
    return 0


def _package_chat_lambda(args: argparse.Namespace) -> int:
    from fraudlens.chat.package import package_chat_lambda

    package = package_chat_lambda(args.out_dir)
    print(f"Saved to {package} ({package.stat().st_size / 1e6:.1f} MB)")
    return 0


def _package_answers_lambda(args: argparse.Namespace) -> int:
    from fraudlens.answers.package import package_answers_lambda

    package = package_answers_lambda(args.out_dir)
    print(f"Saved to {package} ({package.stat().st_size / 1e3:.0f} KB)")
    return 0


def _check_chat(args: argparse.Namespace) -> int:
    from botocore.exceptions import BotoCoreError, ClientError

    from fraudlens.chat.check import lambda_call, run_check

    call = lambda_call(args.function_name)
    try:
        failed = run_check(call, args.transaction_id, guardrails_only=args.guardrails_only)
        return 1 if failed else 0
    except (BotoCoreError, ClientError) as error:
        print(f"The AWS call failed: {error}", file=sys.stderr)
        return 1


def _train(args: argparse.Namespace) -> int:
    from fraudlens.model.pipeline import run_training

    _show_progress()
    try:
        summary = run_training(args.prepared_dir, args.model_dir)
    except FileNotFoundError as error:
        return _missing(error, "fraudlens prep")
    cutoffs = summary["cutoffs"]
    print(f"Validation PR-AUC {summary['best']['pr_auc']:.3f}")
    print(f"Refer at {cutoffs['refer']:.3f}, decline at {cutoffs['decline']:.3f}")
    print(f"Saved to {args.model_dir}. Next: fraudlens evaluate")
    return 0


def _evaluate(args: argparse.Namespace) -> int:
    from fraudlens.model.pipeline import run_evaluation

    try:
        metrics = run_evaluation(args.prepared_dir, args.model_dir, args.report)["all"]
    except FileNotFoundError as error:
        return _missing(error, "fraudlens prep, then fraudlens train")
    print(f"Test PR-AUC {metrics['pr_auc']:.3f}")
    print(f"Report written to {args.report}")
    return 0


def _package(args: argparse.Namespace) -> int:
    from fraudlens.model.package import package_model

    try:
        package = package_model(args.model_dir)
    except FileNotFoundError as error:
        return _missing(error, "fraudlens train")
    print(f"Saved to {package} ({package.stat().st_size / 1e6:.1f} MB)")
    return 0


def _check_endpoint(args: argparse.Namespace) -> int:
    from botocore.exceptions import BotoCoreError, ClientError

    from fraudlens.model.endpoint import check_endpoint, sagemaker_call

    try:
        call = sagemaker_call(args.endpoint_name)
        result = check_endpoint(call, args.prepared_dir, args.model_dir)
    except FileNotFoundError as error:
        return _missing(error, "fraudlens prep, then fraudlens train")
    except (BotoCoreError, ClientError) as error:
        print(f"The AWS call failed: {error}", file=sys.stderr)
        return 1
    print(f"Transactions sent      {result.transactions}")
    print(f"Biggest score gap      {result.score_gap:.7f}")
    print(f"Biggest SHAP gap       {result.shap_gap:.7f}")
    print(f"Decisions that changed {result.decisions_changed}")
    print("The endpoint matches the local model." if result.matches else "They don't match.")
    return 0 if result.matches else 1


def _explain(args: argparse.Namespace) -> int:
    from fraudlens.model.explain import NotFoundError, explain, random_id, to_text

    try:
        transaction_id = args.transaction_id or random_id(args.prepared_dir, args.split)
        result = explain(transaction_id, args.prepared_dir, args.model_dir)
    except NotFoundError as error:
        print(error, file=sys.stderr)
        return 1
    except FileNotFoundError as error:
        return _missing(error, "fraudlens prep, then fraudlens train")
    print(to_text(result, show_all=args.all))
    return 0


def _missing(error: FileNotFoundError, command: str) -> int:
    print(f"Can't find {error.filename}. Run {command} first.", file=sys.stderr)
    return 1


def _show_progress() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
