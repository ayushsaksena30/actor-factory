"""Command line: `python -m actor_factory run ...` and `resume ...` (LLD §2).

Every run and resume writes ./logs/<timestamp>/; `--log-stream` also prints the
actor messages live. Exit code: 0 finished, 1 actor or infrastructure error,
2 unusable arguments.
"""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from actor_factory import __version__, config
from actor_factory.inputs import InputError, load_task
from actor_factory.inputs.loader import TASK_HOLDOUT
from actor_factory.schemas import DriftChoice, RunConfig, TaskInput, TaskMode

__all__ = ["build_parser", "config_from_args", "main"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m actor_factory",
                                     description="Role-isolated code repair and verification.")
    parser.add_argument("--version", action="version", version=f"actor_factory {__version__}")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="run one task through the actor pipeline")
    spec = run.add_mutually_exclusive_group(required=True)
    spec.add_argument("--spec", metavar="TEXT", help="the spec, inline")
    spec.add_argument("--spec-file", metavar="PATH")
    spec.add_argument("--task-dir", metavar="DIR", help="a benchmark task directory")
    run.add_argument("--input", metavar="PATH", action="append", default=[],
                     help="existing file or directory (repeatable)")
    run.add_argument("--interface", metavar="PATH")
    run.add_argument("--holdout", metavar="PATH", help="hidden tests used only for grading")
    run.add_argument("--mode", choices=[m.value for m in TaskMode])
    run.add_argument("--task-id")
    run.add_argument("--effort", choices=config.EFFORT_LEVELS)
    run.add_argument("--max-rounds", type=int)
    _add_output_options(run)

    resume = sub.add_parser("resume", help="continue a run that wasn't verified")
    resume.add_argument("run_id")
    resume.add_argument("--choice", type=int, required=True, choices=[c.value for c in DriftChoice],
                        help="; ".join(f"{c.value} = {c.name}" for c in DriftChoice))
    resume.add_argument("--holdout", metavar="PATH",
                        help="the original holdout tests, if they have moved")
    _add_output_options(resume)
    return parser


def _add_output_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--runs-dir", default="runs")
    parser.add_argument("--logs-dir", default="logs")
    parser.add_argument("--log-stream", action="store_true",
                        help="print each actor message to stdout as it happens")
    parser.add_argument("--log-previews", action="store_true",
                        help="add a one-line prompt/response preview to each message")


def config_from_args(args: argparse.Namespace) -> RunConfig:
    cfg = RunConfig(stream_logs=args.log_stream, log_previews=args.log_previews)
    if args.effort is not None:
        cfg = replace(cfg, effort=args.effort)
    if args.max_rounds is not None:
        cfg = replace(cfg, max_rounds=args.max_rounds)
    return cfg


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:                   # report the pinned run defaults
        cfg = RunConfig()
        print(f"actor_factory {__version__}: model={cfg.model_id} effort={cfg.effort} "
              f"max_rounds={cfg.max_rounds}. Usage: python -m actor_factory run --help")
        return 0
    from actor_factory.supervisor import ResumeError, SupervisorController   # keeps --help fast

    controller = SupervisorController(runs_dir=args.runs_dir, logs_dir=args.logs_dir)
    try:
        if args.command == "resume":
            holdout = Path(args.holdout).read_text(encoding="utf-8") if args.holdout else None
            report = controller.resume_task(args.run_id, DriftChoice(args.choice), holdout_tests=holdout,
                                            stream_logs=args.log_stream, log_previews=args.log_previews)
        else:
            report = controller.run_task(_load(args), holdout_path=_holdout_path(args))
    except (InputError, ResumeError, OSError, UnicodeDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    status = "error, not scored" if report.error else report.outcome.value
    logs = f" · logs: {controller.last_logs_dir}" if controller.last_logs_dir else ""
    print(f"{report.task_id}: {status}{logs} · report: {controller.last_report_path}")
    return 1 if report.error else 0


def _load(args: argparse.Namespace) -> TaskInput:
    try:
        return load_task(spec_inline=args.spec, spec_file=args.spec_file, task_dir=args.task_dir,
                         inputs=args.input, interface_file=args.interface,
                         holdout_file=args.holdout,
                         mode=TaskMode(args.mode) if args.mode else None,
                         task_id=args.task_id, config=config_from_args(args))
    except ValueError as exc:                  # e.g. --max-rounds 0
        raise InputError(str(exc)) from None


def _holdout_path(args: argparse.Namespace) -> Path | None:
    if args.holdout:
        return Path(args.holdout)
    return Path(args.task_dir) / TASK_HOLDOUT if args.task_dir else None
