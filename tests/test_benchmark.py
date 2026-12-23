"""Benchmark runner: both systems on the same tasks, summary and timeout accounting."""

import json
from pathlib import Path

import pytest

from actor_factory.actors import FakeLLMClient, LLMTimeout
from actor_factory.benchmark import (
    BenchRun, check_tasks, discover_tasks, format_table, run_benchmark, summarize, write_results,
)
from actor_factory.cli import main
from actor_factory.inputs import load_task
from actor_factory.schemas import RunConfig

REPO_TASKS = Path(__file__).resolve().parent.parent / "tasks"
GOOD = "def add(a, b):\n    return a + b\n"
SUITE = "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
HOLDOUT = "from calc import add\n\ndef test_hidden():\n    assert add(-1, -2) == -3  # HOLDOUT_MARK\n"
PLAN = {
    "mode": "feature", "summary": "Add add().", "requirements": ["R1: add(a, b) returns the sum"],
    "acceptance_criteria": ["add(1, 2) == 3"], "edge_cases": [], "assumptions": [],
    "interface": {"module_path": "calc.py", "source": 'def add(a, b):\n    """Sum."""\n'},
}
BUILD = {"changes": [{"path": "calc.py", "new_content": GOOD}], "deleted_paths": [], "rationale": "r"}
AF_RUN = {"planner": [PLAN], "builder": [BUILD], "tester": [{"test_code": SUITE, "rationale": "r"}],
          "checker": [{"verdict": "PASS", "target": "none", "reason": "Meets R1."}]}
BASE_RUN = {**BUILD, "test_code": SUITE}


def make_task(root: Path, name: str = "add", reference: str | None = GOOD) -> Path:
    d = root / name
    (d / "holdout").mkdir(parents=True)
    (d / "spec.md").write_text("Add add(a, b) to calc.py. It returns the sum.\n")
    (d / "holdout" / "test_holdout.py").write_text(HOLDOUT)
    if reference is not None:
        (d / "reference").mkdir()
        (d / "reference" / "calc.py").write_text(reference)
    return d


def bench_run(task="t", system="actor_factory", rep=0, *, passed=True, outcome="VERIFIED",
              error=None, tokens=100, rounds=1, wall=10.0) -> BenchRun:
    scored = error is None
    return BenchRun(task, system, rep, f"{task}-{system}-{rep}", outcome, scored,
                    passed if scored else None, scored and outcome == "WRONG_BUT_GREEN",
                    rounds, tokens, wall, bool(error and error.startswith(("LLMTimeout", "TimeoutError"))),
                    error)


def test_both_systems_run_on_the_same_task_and_neither_sees_the_holdout(tmp_path) -> None:
    make_task(tmp_path / "tasks")
    script = {role: replies * 2 for role, replies in AF_RUN.items()}
    llm = FakeLLMClient({**script, "baseline": [BASE_RUN, LLMTimeout("baseline: claude exceeded 300s")]})
    seen = []
    runs = run_benchmark(discover_tasks(tmp_path / "tasks"), reps=2, llm=llm, runs_dir=tmp_path / "runs",
                         logs_dir=tmp_path / "logs", progress=seen.append)
    assert seen == runs
    assert [(r.system, r.rep, r.outcome, r.scored, r.timeout) for r in runs] == [
        ("actor_factory", 0, "VERIFIED", True, False),
        ("single_agent_baseline", 0, "VERIFIED", True, False),
        ("actor_factory", 1, "VERIFIED", True, False),
        ("single_agent_baseline", 1, "GENUINE_FAILURE", False, True),
    ]
    assert all(r.holdout_passed for r in runs if r.scored) and runs[3].holdout_passed is None
    assert not any("HOLDOUT_MARK" in c.system + c.user for c in llm.calls)
    assert {c.role for c in llm.calls} == {"planner", "builder", "tester", "checker", "baseline"}
    assert all((tmp_path / "runs" / r.run_id / "report.json").is_file() for r in runs)


def test_summary_counts_timeouts_apart_and_pairs_by_rep() -> None:
    runs = [
        bench_run(rep=0), bench_run(system="single_agent_baseline", rep=0, passed=False, outcome="WRONG_BUT_GREEN"),
        bench_run(rep=1, error="LLMTimeout: planner: claude exceeded 300s"),
        bench_run(system="single_agent_baseline", rep=1, tokens=40),
        bench_run(rep=2, passed=False, outcome="WRONG_BUT_GREEN", tokens=300, rounds=3),
        bench_run(system="single_agent_baseline", rep=2, error="TimeoutError: baseline did not reply in time"),
        bench_run(rep=3, error="RoleOutputError: bad"), bench_run(system="single_agent_baseline", rep=3, passed=False,
                                                                  outcome="GENUINE_FAILURE"),
    ]
    s = summarize(runs)
    af, base = s["tasks"]["t"]["actor_factory"], s["tasks"]["t"]["single_agent_baseline"]
    assert (af["runs"], af["scored"], af["holdout_passed"], af["wrong_but_green"], af["timeouts"], af["errors"]) == (
        4, 2, 1, 1, 1, 2)
    assert (base["runs"], base["scored"], base["holdout_passed"], base["wrong_but_green"], base["timeouts"]) == (
        4, 3, 1, 1, 1)
    assert af["median_tokens"] == 200 and af["median_rounds"] == 2      # scored runs only
    assert s["pairs_all"] == {"af_wins": 1, "af_loses": 1, "both_pass": 0, "both_fail": 2}
    assert s["pairs_scored"] == {"af_wins": 1, "af_loses": 0, "both_pass": 0, "both_fail": 0}
    assert s["totals"]["actor_factory"] == af
    table = format_table(s)
    assert "| t | 1/2 | 1/2 | 1/3 | 1 | 1 | 1 | 1 | 200 |" in table and "**total**" in table
    assert "pairs_scored: AF wins 1, AF loses 0" in table


def test_results_are_written_with_the_settings(tmp_path) -> None:
    runs = [bench_run(), bench_run(system="single_agent_baseline")]
    out = write_results(tmp_path / "out", runs, summarize(runs), config=RunConfig(effort="medium"))
    results = json.loads((out / "results.json").read_text())
    assert results["config"]["effort"] == "medium" and results["config"]["llm_timeout_s"] == 300.0
    assert len(results["runs"]) == 2 and results["runs"][0]["holdout_passed"] is True
    assert json.loads((out / "summary.json").read_text())["pairs_all"]["both_pass"] == 1
    assert "| t |" in (out / "summary.md").read_text()


def test_discover_needs_a_holdout_and_known_names(tmp_path) -> None:
    root = tmp_path / "tasks"
    make_task(root, "b")
    make_task(root, "a")
    (root / "notes").mkdir()                                   # no spec: not a task
    assert [d.name for d in discover_tasks(root)] == ["a", "b"]
    assert [d.name for d in discover_tasks(root, ["b"])] == ["b"]
    with pytest.raises(FileNotFoundError, match="zzz"):
        discover_tasks(root, ["zzz"])
    (root / "a" / "holdout" / "test_holdout.py").unlink()
    with pytest.raises(FileNotFoundError, match="without holdout"):
        discover_tasks(root)


def test_check_tells_a_good_task_from_a_broken_one(tmp_path) -> None:
    root = tmp_path / "tasks"
    good, wrong, none = make_task(root, "good"), make_task(root, "wrong", "def add(a, b):\n    return 0\n"), \
        make_task(root, "none", None)
    checks = check_tasks([good, wrong, none])
    assert [(c.task_id, c.reference_passes, c.starter_fails, c.ok) for c in checks] == [
        ("good", True, True, True), ("wrong", False, True, False), ("none", None, True, True)]
    assert main(["bench", "--check", "--tasks-dir", str(root), "--task", "good"]) == 0
    assert main(["bench", "--check", "--tasks-dir", str(root), "--task", "wrong"]) == 1
    assert main(["bench", "--tasks-dir", str(tmp_path / "missing")]) == 2


def test_the_repo_tasks_are_complete_and_never_show_hidden_files() -> None:
    dirs = discover_tasks(REPO_TASKS)
    assert len(dirs) >= 8
    for d in dirs:
        assert (d / "reference").is_dir(), d.name
        task = load_task(task_dir=d)
        shown = {f.rel_path for f in task.context.files}
        assert not any(p.startswith(("holdout", "reference")) for p in shown), d.name
        assert task.holdout_tests and task.holdout_tests not in "".join(f.content or "" for f in task.context.files)


def test_baseline_is_single_pass_by_default_and_the_loop_is_selectable(tmp_path) -> None:
    make_task(tmp_path / "tasks")
    red = {**BASE_RUN, "test_code": SUITE.replace("== 3", "== 4")}
    dirs = discover_tasks(tmp_path / "tasks")
    kw = {"systems": ["single_agent_baseline"], "runs_dir": tmp_path / "runs", "logs_dir": tmp_path / "logs"}
    one = FakeLLMClient({"baseline": [red, BASE_RUN]})
    (single,) = run_benchmark(dirs, llm=one, **kw)
    assert single.rounds == 1 and len(one.calls) == 1
    assert single.outcome == "DRIFT_ESCALATED" and single.holdout_passed     # own test wrong, code right
    loop = FakeLLMClient({"baseline": [red, BASE_RUN]})
    (repaired,) = run_benchmark(dirs, llm=loop, baseline_max_rounds=3, **kw)
    assert repaired.rounds == 2 and repaired.outcome == "VERIFIED"
    with pytest.raises(ValueError):
        run_benchmark(dirs, llm=loop, baseline_max_rounds=0, **kw)


def test_set_aside_runs_are_counted_and_called_out() -> None:
    from dataclasses import replace

    runs = [replace(bench_run(), tests_set_aside=True), bench_run(rep=1),
            bench_run(system="single_agent_baseline"), bench_run(system="single_agent_baseline", rep=1)]
    s = summarize(runs)
    assert s["totals"]["actor_factory"]["tests_set_aside"] == 1
    assert s["totals"]["single_agent_baseline"]["tests_set_aside"] == 0
    assert "tests set aside before grading" in format_table(s) and "AF 1, baseline 0" in format_table(s)
    assert "tests set aside" not in format_table(summarize([bench_run()]))
