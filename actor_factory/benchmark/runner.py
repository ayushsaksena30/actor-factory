"""Run Actor Factory and the single-agent baseline on the same tasks and compare them.

A task directory follows the LLD layout (§2): `spec.md`, optional `interface.py`
and `inputs/`, `holdout/test_holdout.py` and `reference/`. Both systems get the
same `TaskInput`, loaded once per task, so the model, effort, timeouts, budgets
and input files are identical. `load_task` never puts `holdout/` or
`reference/` into the context, and only the HoldoutGrader sees the holdout.

Metrics count scored runs only (`RunReport.is_scored`). Errored runs, timeouts
included, are counted separately and should be re-run, as the LLD says.
"""

import json
import statistics
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from actor_factory.actors import LLMClient
from actor_factory.baseline import SingleAgentBaseline
from actor_factory.benchmark.html import render_benchmark_html
from actor_factory.grading import HoldoutGrader, tests_set_aside
from actor_factory.inputs import load_task
from actor_factory.inputs.loader import TASK_HOLDOUT, TASK_SPEC
from actor_factory.sandbox import temporary_workspace
from actor_factory.schemas import FileChange, PatchArtifact, RunConfig, RunOutcome, RunReport, TaskInput
from actor_factory.supervisor import SupervisorController

__all__ = ["SYSTEMS", "BenchRun", "TaskCheck", "check_tasks", "discover_tasks", "format_table",
           "run_benchmark", "summarize", "write_results"]

System = Literal["actor_factory", "single_agent_baseline"]
SYSTEMS: tuple[System, ...] = ("actor_factory", "single_agent_baseline")
_TIMEOUT_ERRORS = ("LLMTimeout", "TimeoutError")    # client timeout, or no actor reply in time
_REFERENCE = "reference"


@dataclass(frozen=True, slots=True)
class BenchRun:
    """One run of one system on one task."""

    task_id: str
    system: System
    rep: int
    run_id: str
    outcome: str
    scored: bool
    holdout_passed: bool | None            # None: not graded (error, or a rejected patch)
    wrong_but_green: bool                  # passed its own checks, failed the holdout
    rounds: int
    tokens: int
    wall_clock_s: float
    timeout: bool                          # an LLM call ran out of time (the run is not scored)
    error: str | None
    tests_set_aside: bool = False          # graded although some of its own tests failed (Checker set aside)

    @classmethod
    def from_report(cls, report: RunReport, rep: int) -> "BenchRun":
        holdout = report.holdout.passed if report.holdout is not None else None
        return cls(task_id=report.task_id, system=report.system, rep=rep, run_id=report.run_id,
                   outcome=report.outcome.value, scored=report.is_scored,
                   holdout_passed=holdout if report.is_scored else None,
                   wrong_but_green=report.is_scored and report.outcome is RunOutcome.WRONG_BUT_GREEN,
                   rounds=len(report.rounds), tokens=report.usage.total_tokens,
                   wall_clock_s=round(report.usage.wall_clock_s, 3),
                   timeout=bool(report.error and report.error.startswith(_TIMEOUT_ERRORS)),
                   error=report.error,
                   tests_set_aside=bool(report.rounds) and tests_set_aside(report.rounds[-1]))


@dataclass(frozen=True, slots=True)
class TaskCheck:
    """Whether a task's holdout tells right from wrong: the reference must pass
    it and the unchanged inputs must not."""

    task_id: str
    reference_passes: bool | None          # None: no reference/ directory
    starter_fails: bool

    @property
    def ok(self) -> bool:
        return self.reference_passes is not False and self.starter_fails


def discover_tasks(tasks_dir: str | Path, only: Sequence[str] = ()) -> list[Path]:
    """Task directories in name order. Each needs a spec and a holdout, because
    a benchmark run that can't be graded measures nothing."""
    root = Path(tasks_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"no tasks directory: {root}")
    found = {p.name: p for p in sorted(root.iterdir()) if (p / TASK_SPEC).is_file()}
    missing = [n for n in only if n not in found]
    if missing:
        raise FileNotFoundError(f"no such task(s) in {root}: {', '.join(missing)}")
    dirs = [found[n] for n in only] if only else list(found.values())
    no_holdout = [d.name for d in dirs if not (d / TASK_HOLDOUT).is_file()]
    if no_holdout:
        raise FileNotFoundError(f"task(s) without {TASK_HOLDOUT}: {', '.join(no_holdout)}")
    if not dirs:
        raise FileNotFoundError(f"no tasks (directories with {TASK_SPEC}) in {root}")
    return dirs


def run_benchmark(task_dirs: Iterable[str | Path], *, config: RunConfig | None = None,
                  reps: int = 1, systems: Sequence[System] = SYSTEMS, llm: LLMClient | None = None,
                  runs_dir: str | Path = "runs", logs_dir: str | Path = "logs", jobs: int = 1,
                  baseline_max_rounds: int = 1,
                  progress: Callable[[BenchRun], None] | None = None) -> list[BenchRun]:
    """Run every system `reps` times on every task. `llm=None` uses the Claude
    Code CLI. Runs are independent, so `jobs` of them may run at once.

    `baseline_max_rounds=1` is a strict single pass; more gives the baseline the
    LLD repair loop. Actor Factory always uses `config.max_rounds`."""
    if reps < 1 or jobs < 1 or baseline_max_rounds < 1:
        raise ValueError("reps, jobs and baseline_max_rounds must be at least 1")
    single = baseline_max_rounds == 1
    config = config or RunConfig()
    tasks = [(Path(d), load_task(task_dir=d, config=config)) for d in task_dirs]
    work = [(d, task, rep, system) for rep in range(reps) for d, task in tasks for system in systems]

    def one(item: tuple[Path, TaskInput, int, System]) -> BenchRun:
        task_dir, task, rep, system = item
        if system == "actor_factory":
            report = SupervisorController(llm, runs_dir=runs_dir, logs_dir=logs_dir).run_task(
                task, holdout_path=task_dir / TASK_HOLDOUT)
        else:
            report = SingleAgentBaseline(llm, runs_dir=runs_dir, logs_dir=logs_dir, single_pass=single,
                                         max_rounds=None if single else baseline_max_rounds).run_task(task)
        run = BenchRun.from_report(report, rep)
        if progress is not None:
            progress(run)
        return run

    if jobs == 1:
        return [one(item) for item in work]
    with ThreadPoolExecutor(jobs) as pool:
        return list(pool.map(one, work))


def summarize(runs: Sequence[BenchRun]) -> dict[str, Any]:
    """Per task and system, plus paired wins and losses (same task, same rep).

    `pairs_all` counts an unscored run as not passing; `pairs_scored` keeps
    only the pairs in which both runs were scored."""
    tasks: dict[str, dict[str, Any]] = {}
    for task_id in dict.fromkeys(r.task_id for r in runs):
        tasks[task_id] = {system: _stats([r for r in runs if r.task_id == task_id and r.system == system])
                          for system in SYSTEMS if any(r.task_id == task_id and r.system == system for r in runs)}
    by_key = {(r.task_id, r.rep, r.system): r for r in runs}
    pairs_all, pairs_scored = _no_pairs(), _no_pairs()
    for (task_id, rep, system), af in by_key.items():
        base = by_key.get((task_id, rep, "single_agent_baseline"))
        if system != "actor_factory" or base is None:
            continue
        _pair(pairs_all, af.holdout_passed is True, base.holdout_passed is True)
        if af.scored and base.scored:
            _pair(pairs_scored, bool(af.holdout_passed), bool(base.holdout_passed))
    totals = {system: _stats([r for r in runs if r.system == system])
              for system in SYSTEMS if any(r.system == system for r in runs)}
    return {"tasks": tasks, "totals": totals, "pairs_all": pairs_all, "pairs_scored": pairs_scored}


def _stats(runs: Sequence[BenchRun]) -> dict[str, Any]:
    scored = [r for r in runs if r.scored]

    def median(values: list[float]) -> float | None:
        return statistics.median(values) if values else None

    return {
        "runs": len(runs), "scored": len(scored),
        "verified": sum(r.outcome == RunOutcome.VERIFIED.value for r in scored),
        "holdout_passed": sum(r.holdout_passed is True for r in scored),
        "wrong_but_green": sum(r.wrong_but_green for r in scored),
        "tests_set_aside": sum(r.tests_set_aside for r in scored),
        "timeouts": sum(r.timeout for r in runs),
        "errors": sum(r.error is not None for r in runs),
        "median_rounds": median([r.rounds for r in scored]),
        "median_tokens": median([r.tokens for r in scored]),
        "median_wall_clock_s": median([r.wall_clock_s for r in scored]),
    }


def _no_pairs() -> dict[str, int]:
    return {"af_wins": 0, "af_loses": 0, "both_pass": 0, "both_fail": 0}


def _pair(counts: dict[str, int], af: bool, base: bool) -> None:
    key = ("both_pass" if af and base else "af_wins" if af else "af_loses" if base else "both_fail")
    counts[key] += 1


def format_table(summary: dict[str, Any]) -> str:
    """A Markdown table: holdout passes and wrong-but-green over scored runs."""
    head = ("| task_id | af_verified | af_holdout | base_holdout | af_wrong_but_green | base_wrong_but_green "
            "| af_timeouts | base_timeouts | af_med_tokens | base_med_tokens | af_med_s | base_med_s |")
    lines = [head, "|" + "---|" * head.count(" | ") + "---|"]
    rows = [(t, s) for t, s in summary["tasks"].items()] + [("**total**", summary["totals"])]
    for task_id, s in rows:
        af, base = s.get("actor_factory", {}), s.get("single_agent_baseline", {})
        lines.append("| " + " | ".join([
            task_id, _share(af, "verified"), _share(af, "holdout_passed"), _share(base, "holdout_passed"),
            _num(af, "wrong_but_green"), _num(base, "wrong_but_green"), _num(af, "timeouts"),
            _num(base, "timeouts"), _num(af, "median_tokens"), _num(base, "median_tokens"),
            _num(af, "median_wall_clock_s"), _num(base, "median_wall_clock_s")]) + " |")
    af, base = summary["totals"].get("actor_factory", {}), summary["totals"].get("single_agent_baseline", {})
    if af.get("tests_set_aside") or base.get("tests_set_aside"):
        lines.append(f"\ntests set aside before grading (scored runs; a VERIFIED among them did not pass "
                     f"its whole own suite): AF {af.get('tests_set_aside', 0)}, "
                     f"baseline {base.get('tests_set_aside', 0)}")
    for name in ("pairs_all", "pairs_scored"):
        p = summary[name]
        lines.append(f"\n{name}: AF wins {p['af_wins']}, AF loses {p['af_loses']}, "
                     f"both pass {p['both_pass']}, both fail {p['both_fail']}")
    return "\n".join(lines)


def _share(stats: dict[str, Any], key: str) -> str:
    return f"{stats[key]}/{stats['scored']}" if stats else "-"


def _num(stats: dict[str, Any], key: str) -> str:
    value = stats.get(key)
    if value is None:
        return "-"
    return f"{value:,.0f}" if isinstance(value, float) else f"{value:,}"


def write_results(out_dir: str | Path, runs: Sequence[BenchRun], summary: dict[str, Any],
                  *, config: RunConfig, baseline_max_rounds: int = 1,
                  runs_dir: str | Path | None = None) -> Path:
    """results.json (every run), summary.json, summary.md and report.html in
    `out_dir`. With `runs_dir`, report.html links each run's own report.html."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    meta = {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": config.model_id,
            "effort": config.effort, "max_rounds": config.max_rounds,
            "roles": {s.role: f"{s.model_id}/{s.effort}" for s in config.role_settings()},
            "baseline_max_rounds": baseline_max_rounds,
            "llm_timeout_s": config.llm_timeout_s, "token_budget": config.token_budget,
            "wall_clock_budget_s": config.wall_clock_budget_s}
    (out / "results.json").write_text(
        json.dumps({"config": meta, "runs": [asdict(r) for r in runs]}, indent=2), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps({"config": meta, **summary}, indent=2), encoding="utf-8")
    settings = ", ".join(f"{k}={v}" for k, v in meta.items())
    (out / "summary.md").write_text(f"# Benchmark summary\n\n{settings}\n\n{format_table(summary)}\n",
                                    encoding="utf-8")
    (out / "report.html").write_text(
        render_benchmark_html(meta, summary, runs, out_dir=out, runs_dir=runs_dir), encoding="utf-8")
    return out


def check_tasks(task_dirs: Iterable[str | Path], config: RunConfig | None = None) -> list[TaskCheck]:
    """Grade each task's reference and its unchanged inputs. No LLM calls."""
    config = config or RunConfig()
    checks = []
    for d in map(Path, task_dirs):
        task = load_task(task_dir=d, config=config)
        reference = d / _REFERENCE
        ref_ok = None
        if reference.is_dir():
            changes = tuple(FileChange(p.relative_to(reference).as_posix(), p.read_text(encoding="utf-8"))
                            for p in sorted(reference.rglob("*"))
                            if p.is_file() and "__pycache__" not in p.parts)
            ref_ok = _grade(task, changes, config)
        checks.append(TaskCheck(task.task_id, ref_ok, starter_fails=not _grade(task, (), config)))
    return checks


def _grade(task: TaskInput, changes: tuple[FileChange, ...], config: RunConfig) -> bool:
    patch = PatchArtifact(1, changes, "", "")
    with temporary_workspace(task) as ws:
        return bool(HoldoutGrader(config).grade(ws, patch, task.holdout_tests or "").passed)
