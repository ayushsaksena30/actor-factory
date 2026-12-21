"""Ito-san's checks on one synthetic task, with FakeLLMClient only (no CLI/API calls).

Task: `total(xs)` returns the sum of a list, and 0 for an empty list.
Round 1 forgets the empty-list case (IndexError), round 2 repairs it.
"""

import json
from dataclasses import replace
from pathlib import Path

import pykka

from actor_factory.actors import FakeLLMClient
from actor_factory.schemas import RunOutcome, RunReport, Route, SpecSource, TaskInput
from actor_factory.supervisor import SupervisorController

BUGGY = "def total(xs):\n    return xs[0] + total(xs[1:]) if len(xs) > 1 else xs[0]\n"
FIXED = "def total(xs):\n    return sum(xs)\n"
OWN_SUITE = (
    "from agg import total\n\n"
    "def test_empty_list_is_zero():\n    assert total([]) == 0\n\n"
    "def test_sum():\n    assert total([1, 2, 3]) == 6\n"
)
HOLDOUT = "from agg import total\n\ndef test_h():\n    assert total([]) == 0 and total([5]) == 5\n"
PLAN = {
    "mode": "feature", "summary": "Add total().",
    "requirements": ["R1: total(xs) returns sum(xs)", "R2: total([]) returns 0"],
    "acceptance_criteria": ["total([1, 2, 3]) == 6", "total([]) == 0"],
    "edge_cases": ["empty list"], "assumptions": [],
    "interface": {"module_path": "agg.py", "source": 'def total(xs):\n    """Sum, 0 if empty."""\n'},
}
TESTS = {"test_code": OWN_SUITE, "rationale": "Covers R1 and R2."}
PASS = {"verdict": "PASS", "target": "none", "reason": "R1 and R2 hold."}
FAIL_CODE = {"verdict": "FAIL", "target": "code", "reason": "R2 is violated: total([]) raises."}
TASK = TaskInput(task_id="total-empty", spec_text="total(xs): sum; return 0 for an empty list.",
                 spec_source=SpecSource.INLINE, holdout_tests=HOLDOUT)


def build(code: str) -> dict:
    return {"changes": [{"path": "agg.py", "new_content": code}], "deleted_paths": [],
            "rationale": "r"}


def fake(builder: list, checker: list, tests: dict = TESTS) -> FakeLLMClient:
    return FakeLLMClient({"planner": [PLAN], "builder": builder, "tester": [tests],
                          "checker": checker})


def run(tmp_path: Path, llm: FakeLLMClient, task: TaskInput = TASK) -> RunReport:
    report = SupervisorController(llm, runs_dir=tmp_path / "runs",
                                  logs_dir=tmp_path / "logs").run_task(task)
    assert report.error is None and pykka.ActorRegistry.get_all() == []
    return report


def summarize(report: RunReport) -> dict:
    """One comparison-harness row: own tests vs holdout, time, rounds."""
    last = next((r.run for r in reversed(report.rounds) if r.run is not None), None)
    return {
        "task_id": report.task_id, "system": report.system, "outcome": report.outcome.value,
        "own_pass": last is not None and last.green and last.passed >= 1,
        "holdout_pass": report.holdout.passed if report.holdout else None,
        "elapsed_s": report.usage.wall_clock_s, "rounds": len(report.rounds),
        "llm_calls": report.usage.llm_calls, "scored": report.is_scored,
    }


def test_fails_round_one_repairs_once_and_passes(tmp_path: Path) -> None:
    llm = fake([build(BUGGY), build(FIXED)], [FAIL_CODE, PASS])
    report = run(tmp_path, llm)

    assert report.outcome is RunOutcome.VERIFIED and report.holdout.passed
    assert [r.route for r in report.rounds] == [Route.REPAIR, Route.TO_GRADER]
    first, second = (r.run for r in report.rounds)
    assert not first.green and first.failed == 1 and first.passed == 1
    assert second.green and second.passed == 2

    # (a) the failure reason and traceback reach the Builder's repair prompt
    repair = llm.calls_for("builder")[1].user
    assert "<test_failure>" in repair and "IndexError" in repair
    assert "test_empty_list_is_zero" in repair
    assert "R2 is violated: total([]) raises." in repair

    # (b) the frozen suite is identical in every round
    assert len(llm.calls_for("tester")) == 1
    assert report.tests.frozen and report.tests.test_code == OWN_SUITE
    assert {r.run.passed + r.run.failed for r in report.rounds} == {2}    # same 2 tests
    log = report.message_log
    frozen_at = next(i for i, m in enumerate(log) if m.summary == "TESTS_FROZEN")
    assert not any(m.sender == "tester" for m in log[frozen_at:])      # no suite after freezing
    assert "HOLDOUT" not in json.dumps([c.user for c in llm.calls])     # holdout not leaked
    assert "total([5]) == 5" not in json.dumps([c.user + c.system for c in llm.calls])


def test_repeated_repair_patch_halts_as_a_cycle(tmp_path: Path) -> None:
    # (c) the "repair" only reformats round 1's code: same AST, so no 2nd sandbox run
    reformatted = "# retry\n" + BUGGY.replace("    return", "    return  ")
    llm = fake([build(BUGGY), build(reformatted)], [FAIL_CODE])
    report = run(tmp_path, llm)

    assert report.outcome is RunOutcome.HALTED_CYCLE
    assert report.rounds[0].patch_sha256 == report.rounds[1].patch_sha256
    assert report.rounds[1].run is None and report.rounds[1].route is None
    assert len(llm.calls_for("checker")) == 1


def test_comparison_rows_record_own_pass_vs_holdout(tmp_path: Path) -> None:
    # Own suite misses the empty-list case, so buggy code is green but fails the holdout.
    weak = {"test_code": "from agg import total\n\ndef test_sum():\n    assert total([1, 2]) == 3\n",
            "rationale": "Covers R1."}
    rows = [
        summarize(run(tmp_path / "a", fake([build(BUGGY), build(FIXED)], [FAIL_CODE, PASS]))),
        summarize(run(tmp_path / "b", fake([build(BUGGY)], [PASS], tests=weak))),
    ]
    out = tmp_path / "summary.jsonl"
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))

    verified, wrong = (json.loads(ln) for ln in out.read_text().splitlines())
    assert verified | {"elapsed_s": 0} == {
        "task_id": "total-empty", "system": "actor_factory", "outcome": "VERIFIED",
        "own_pass": True, "holdout_pass": True, "elapsed_s": 0, "rounds": 2,
        "llm_calls": 6, "scored": True}
    assert wrong["outcome"] == "WRONG_BUT_GREEN" and wrong["rounds"] == 1
    assert wrong["own_pass"] is True and wrong["holdout_pass"] is False
    assert all(r["elapsed_s"] > 0 for r in rows)


def test_without_holdout_the_harness_cannot_see_wrong_but_green(tmp_path: Path) -> None:
    weak = {"test_code": "from agg import total\n\ndef test_sum():\n    assert total([1, 2]) == 3\n",
            "rationale": "Covers R1."}
    report = run(tmp_path, fake([build(BUGGY)], [PASS], tests=weak),
                 replace(TASK, holdout_tests=None))
    assert report.outcome is RunOutcome.VERIFIED and summarize(report)["holdout_pass"] is None
