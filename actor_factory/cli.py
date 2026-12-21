"""Command line: `python -m actor_factory run ...` (LLD §2).

Only `run` exists so far; `resume` comes with the drift UI. Every run writes
./logs/<timestamp>/; `--log-stream` also prints the actor messages live.
"""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import replace

from actor_factory import __version__, config
from actor_factory.inputs import InputError, load_task
from actor_factory.schemas import RunConfig, TaskMode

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
    run.add_argument("--runs-dir", default="runs")
    run.add_argument("--logs-dir", default="logs")
    run.add_argument("--log-stream", action="store_true",
                     help="print each actor message to stdout as it happens")
    run.add_argument("--log-previews", action="store_true",
                     help="add a one-line prompt/response preview to each message")
    return parser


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
    try:
        cfg = config_from_args(args)
        task = load_task(spec_inline=args.spec, spec_file=args.spec_file, task_dir=args.task_dir,
                         inputs=args.input, interface_file=args.interface,
                         holdout_file=args.holdout,
                         mode=TaskMode(args.mode) if args.mode else None,
                         task_id=args.task_id, config=cfg)
    except (InputError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    from actor_factory.supervisor import SupervisorController   # keeps --help fast

    controller = SupervisorController(runs_dir=args.runs_dir, logs_dir=args.logs_dir)
    report = controller.run_task(task)
    status = "error, not scored" if report.error else report.outcome.value
    print(f"{report.task_id}: {status} · logs: {controller.last_logs_dir}")
    return 1 if report.error else 0
