"""Command line: `python -m actor_factory run ...`, `resume ...` and `bench ...` (LLD §2).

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
    _add_model_options(run)
    run.add_argument("--max-rounds", type=int)
    _add_output_options(run)

    resume = sub.add_parser("resume", help="continue a run that wasn't verified")
    resume.add_argument("run_id")
    resume.add_argument("--choice", type=int, required=True, choices=[c.value for c in DriftChoice],
                        help="; ".join(f"{c.value} = {c.name}" for c in DriftChoice))
    resume.add_argument("--holdout", metavar="PATH",
                        help="the original holdout tests, if they have moved")
    _add_output_options(resume)

    bench = sub.add_parser("bench", help="compare Actor Factory with the single-agent baseline")
    bench.add_argument("--tasks-dir", default="tasks", metavar="DIR",
                       help="directory of task dirs (spec.md, holdout/test_holdout.py, ...)")
    bench.add_argument("--task", action="append", default=[], metavar="NAME",
                       help="only this task (repeatable)")
    bench.add_argument("--reps", type=int, default=1, help="runs per task and system")
    bench.add_argument("--system", action="append", choices=["actor_factory", "single_agent_baseline"],
                       help="only this system (repeatable; default: both)")
    _add_model_options(bench)
    bench.add_argument("--max-rounds", type=int, help="Actor Factory's round cap")
    mode = bench.add_mutually_exclusive_group()
    mode.add_argument("--baseline-single-pass", action="store_true",
                      help="the baseline makes exactly one call, no repairs (the default)")
    mode.add_argument("--baseline-max-rounds", type=int, metavar="N",
                      help="the baseline repairs its own failures for up to N rounds (LLD mode)")
    bench.add_argument("--jobs", type=int, default=1, help="runs at the same time")
    bench.add_argument("--out", metavar="DIR", help="results folder (default: reports/bench/<timestamp>)")
    bench.add_argument("--check", action="store_true",
                       help="only check that each reference passes its holdout and the inputs don't (no LLM)")
    _add_output_options(bench)
    return parser


def _model_id(value: str) -> str:
    """A blank model would silently fall back to the default; refuse it (exit 2)."""
    if not value.strip():
        raise argparse.ArgumentTypeError("must be a non-empty model ID")
    return value.strip()


def _add_model_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--model", type=_model_id,
                        help="default model for every role (default: the pinned one)")
    parser.add_argument("--effort", choices=config.EFFORT_LEVELS, help="default effort for every role")
    for role in config.AGENT_ROLES:
        parser.add_argument(f"--{role}-model", metavar="MODEL", type=_model_id,
                            help=f"{role} only (default: --model)")
        parser.add_argument(f"--{role}-effort", choices=config.EFFORT_LEVELS,
                            help=f"{role} only (default: --effort)")


def _add_output_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--runs-dir", default="runs")
    parser.add_argument("--logs-dir", default="logs")
    parser.add_argument("--log-stream", action="store_true",
                        help="print each actor message to stdout as it happens")
    parser.add_argument("--log-previews", action="store_true",
                        help="add a one-line prompt/response preview to each message")


def config_from_args(args: argparse.Namespace) -> RunConfig:
    cfg = RunConfig(stream_logs=args.log_stream, log_previews=args.log_previews)
    if args.model:
        cfg = replace(cfg, model_id=args.model)
    if args.effort is not None:
        cfg = replace(cfg, effort=args.effort)
    for role in config.AGENT_ROLES:
        for kind in ("model", "effort"):
            value = getattr(args, f"{role}_{kind}")
            if value is not None:
                cfg = replace(cfg, **{f"{role}_{kind}": value})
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
    if args.command == "bench":
        return _bench(args)
    from actor_factory.supervisor import ResumeError, SupervisorController   # keeps --help fast

    if not _pytest_ready():
        return 2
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
    if not report.error:                       # before the result line, which stays last
        from actor_factory.grading import result_caveats
        for caveat in result_caveats(report):
            print(f"caveat: {caveat}")
    print(f"{report.task_id}: {status}{logs} · report: {controller.last_report_path}")
    return 1 if report.error else 0


def _bench(args: argparse.Namespace) -> int:
    import time

    from actor_factory.benchmark import (
        check_tasks, discover_tasks, format_terminal_table, run_benchmark, summarize, write_results,
    )

    try:
        cfg = config_from_args(args)
        dirs = discover_tasks(args.tasks_dir, args.task)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not _pytest_ready():
        return 2
    if args.check:
        checks = check_tasks(dirs, cfg)
        for c in checks:
            ref = {True: "passes", False: "FAILS", None: "missing"}[c.reference_passes]
            print(f"{'ok ' if c.ok else 'BAD'} {c.task_id}: reference {ref}, "
                  f"inputs {'fail' if c.starter_fails else 'PASS'} the holdout")
        return 0 if all(c.ok for c in checks) else 1

    out = Path(args.out or Path("reports") / "bench" / time.strftime("%Y-%m-%d_%H-%M-%S"))
    baseline_rounds = args.baseline_max_rounds or 1
    roles = ", ".join(f"{s.role}={s.model_id}/{s.effort}" for s in cfg.role_settings())
    print(f"benchmark: {len(dirs)} task(s) x {args.reps} rep(s), llm_timeout_s={cfg.llm_timeout_s:g}\n"
          f"  actor_factory: {roles}, max_rounds={cfg.max_rounds}\n"
          f"  baseline: {cfg.model_id}/{cfg.effort}, "
          f"{'single pass' if baseline_rounds == 1 else f'up to {baseline_rounds} rounds'}", flush=True)

    def show(run) -> None:
        status = f"error: {run.error}" if run.error else (
            f"{run.outcome}, holdout {'passed' if run.holdout_passed else 'failed'}"
            f"{', own tests set aside' if run.tests_set_aside else ''}")
        print(f"  {run.task_id} [{run.system}] rep {run.rep}: {status}", flush=True)

    try:
        runs = run_benchmark(dirs, config=cfg, reps=args.reps, systems=args.system or SYSTEMS_DEFAULT,
                             runs_dir=args.runs_dir, logs_dir=args.logs_dir, jobs=args.jobs,
                             baseline_max_rounds=baseline_rounds, progress=show)
    except (ValueError, InputError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    summary = summarize(runs)
    write_results(out, runs, summary, config=cfg, baseline_max_rounds=baseline_rounds,
                  runs_dir=args.runs_dir)
    print(format_terminal_table(summary))
    print(f"results: {out} · report: {out / 'report.html'}")
    return 0


SYSTEMS_DEFAULT = ("actor_factory", "single_agent_baseline")


def _pytest_ready() -> bool:
    """Every run grades in a pytest sandbox; check pytest before spending tokens."""
    from actor_factory.sandbox import SandboxError, check_pytest

    try:
        check_pytest()
    except SandboxError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return False
    return True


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
