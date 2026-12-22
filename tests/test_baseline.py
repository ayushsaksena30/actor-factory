"""SingleAgentBaseline: matched with Actor Factory, graded the same way (LLD §4.2).

Only the LLM is faked; the sandbox and the holdout grader are real.
"""

import json
from dataclasses import replace
from pathlib import Path

import pytest

import actor_factory.baseline.single_agent as single_agent
import actor_factory.supervisor.controller as controller
from actor_factory import config
from actor_factory.actors import FakeLLMClient, LLMTimeout
from actor_factory.baseline import SingleAgentBaseline
from actor_factory.inputs import load_task
from actor_factory.schemas import RunConfig, RunOutcome, RunReport, TaskInput
from actor_factory.supervisor import SupervisorController

GOOD = "def add(a, b):\n    return a + b\n"
WRONG = "def add(a, b):\n    return a + b + (a < 0)\n"
OWN_TESTS = "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
RED_TESTS = "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 4\n"
HOLDOUT = ("from calc import add\n\ndef test_hidden():\n"
           "    assert add(-1, -2) == -3  # HOLDOUT_MARK hidden expectation\n")


def reply(code: str = GOOD, tests: str = OWN_TESTS, path: str = "calc.py", **extra) -> dict:
    return {"changes": [{"path": path, "new_content": code}], "deleted_paths": [],
            "test_code": tests, "rationale": "r", **extra}


@pytest.fixture
def task(tmp_path: Path) -> TaskInput:
    d = tmp_path / "tasks" / "add"
    (d / "holdout").mkdir(parents=True)
    (d / "inputs").mkdir()
    (d / "spec.md").write_text("Add add(a, b) to calc.py. It returns the sum.\n")
    (d / "inputs" / "notes.py").write_text("EXISTING = 1\n")
    (d / "interface.py").write_text('def add(a, b):\n    """Sum."""\n')
    (d / "holdout" / "test_holdout.py").write_text(HOLDOUT)
    return load_task(task_dir=d)


def run(tmp_path: Path, llm, task: TaskInput, **mode) -> RunReport:
    return SingleAgentBaseline(llm, runs_dir=tmp_path / "runs", logs_dir=tmp_path / "logs",
                               **mode).run_task(task)


LOOP = {"single_pass": False}                 # the LLD repair loop


def test_uses_the_same_client_config_as_actor_factory(tmp_path, task, monkeypatch) -> None:
    seen = []

    class Recorder(FakeLLMClient):
        def __init__(self, cfg: RunConfig) -> None:
            seen.append(cfg)
            super().__init__({"baseline": [reply()], "planner": [LLMTimeout("stop here")]})

    monkeypatch.setattr(single_agent, "ClaudeCodeCLIClient", Recorder)
    monkeypatch.setattr(controller, "ClaudeCodeCLIClient", Recorder)
    task = replace(task, config=RunConfig(effort="low", max_rounds=3))
    SingleAgentBaseline(runs_dir=tmp_path / "r", logs_dir=tmp_path / "l").run_task(task)
    SupervisorController(runs_dir=tmp_path / "r", logs_dir=tmp_path / "l").run_task(task)
    assert seen == [task.config, task.config]
    assert seen[0].llm_timeout_s == config.LLM_TIMEOUT_S == 300.0


def test_verified_with_the_same_grader_and_nothing_hidden_in_the_prompt(tmp_path, task) -> None:
    llm = FakeLLMClient({"baseline": [reply()]})
    report = run(tmp_path, llm, task)
    assert report.system == "single_agent_baseline" and report.is_scored
    assert report.outcome is RunOutcome.VERIFIED and report.holdout.ran and report.holdout.passed
    assert report.holdout.run.trimmed_traceback == "(holdout output withheld)"
    assert len(report.rounds) == 1 and report.usage.total_tokens == 150 and report.usage.llm_calls == 1
    (call,) = llm.calls
    assert call.role == "baseline"
    for shown in ("It returns the sum.", "EXISTING = 1", '"""Sum."""'):
        assert shown in call.user
    assert "HOLDOUT_MARK" not in call.system + call.user
    run_dir = tmp_path / "runs" / report.run_id
    assert RunReport.from_json((run_dir / "report.json").read_text()) == report
    assert (run_dir / "report.html").is_file()
    written = "".join(p.read_text() for out in ("runs", "logs") for p in (tmp_path / out).rglob("*")
                      if p.is_file())
    assert "hidden expectation" not in written


def test_own_tests_green_but_holdout_red_is_wrong_but_green(tmp_path, task) -> None:
    report = run(tmp_path, FakeLLMClient({"baseline": [reply(WRONG)]}), task)
    assert report.outcome is RunOutcome.WRONG_BUT_GREEN and report.holdout.passed is False


def test_red_own_tests_get_a_repair_round_with_the_failure(tmp_path, task) -> None:
    llm = FakeLLMClient({"baseline": [reply(tests=RED_TESTS), reply()]})
    report = run(tmp_path, llm, task, **LOOP)
    assert report.outcome is RunOutcome.VERIFIED
    assert [(r.run.passed, r.run.failed) for r in report.rounds] == [(0, 1), (1, 0)]
    second = llm.calls[1].user
    assert "<test_failure>" in second and "assert 3 == 4" in second
    assert GOOD in second and RED_TESTS in second            # its own code and tests come back


def test_round_cap_and_repeated_patches_are_counted_not_stopped(tmp_path, task) -> None:
    task = replace(task, config=RunConfig(max_rounds=3))
    llm = FakeLLMClient({"baseline": [reply(WRONG, RED_TESTS)] * 3})
    report = run(tmp_path, llm, task, **LOOP)
    assert len(report.rounds) == 3 and report.oscillations_observed == 2
    assert report.outcome is RunOutcome.GENUINE_FAILURE and report.halt_reason == "not passing after 3 rounds"


def test_pytest_config_patches_are_rejected_like_in_actor_factory(tmp_path, task) -> None:
    cheat = reply(GOOD, RED_TESTS)
    cheat["changes"].append({"path": "conftest.py", "new_content": "collect_ignore = ['tests']\n"})
    llm = FakeLLMClient({"baseline": [cheat, reply()]})
    report = run(tmp_path, llm, task, **LOOP)
    assert report.rounds[0].run is None and "changes pytest configuration" in llm.calls[1].user
    assert report.outcome is RunOutcome.VERIFIED
    assert [c.path for c in report.final_patch.changes] == ["calc.py"]


def test_budget_ends_the_run(tmp_path, task) -> None:
    task = replace(task, config=RunConfig(token_budget=100))
    report = run(tmp_path, FakeLLMClient({"baseline": [reply(tests=RED_TESTS)]}), task)
    assert report.outcome is RunOutcome.HALTED_BUDGET and len(report.rounds) == 1


def test_a_timeout_is_an_error_and_not_scored(tmp_path, task) -> None:
    report = run(tmp_path, FakeLLMClient({"baseline": [LLMTimeout("baseline: claude exceeded 300s")]}), task)
    assert not report.is_scored and report.error.startswith("LLMTimeout")
    assert report.holdout is None and report.rounds == ()
    summary = json.loads(next((tmp_path / "logs").glob("*/summary.json")).read_text())
    assert summary["is_scored"] is False and summary["system"] == "single_agent_baseline"


def test_a_malformed_reply_is_an_error(tmp_path, task) -> None:
    report = run(tmp_path, FakeLLMClient({"baseline": [{"changes": "x"}]}), task)
    assert report.error.startswith("RoleOutputError") and not report.is_scored


def test_single_pass_is_the_default_and_makes_exactly_one_call(tmp_path, task) -> None:
    llm = FakeLLMClient({"baseline": [reply(WRONG, RED_TESTS), reply()]})   # a second reply is never asked for
    report = run(tmp_path, llm, replace(task, config=RunConfig(max_rounds=4)))
    assert len(llm.calls) == 1 and len(report.rounds) == 1
    assert report.outcome is RunOutcome.GENUINE_FAILURE and report.halt_reason == "not passing after 1 round"
    assert report.holdout.ran and report.is_scored
    assert "# mode: single pass" in next((tmp_path / "logs").glob("*/run.log")).read_text()


def test_single_pass_still_grades_a_green_result(tmp_path, task) -> None:
    report = run(tmp_path, FakeLLMClient({"baseline": [reply(WRONG)]}), task, single_pass=True)
    assert report.outcome is RunOutcome.WRONG_BUT_GREEN and len(report.rounds) == 1


def test_repair_loop_rounds_can_be_set_apart_from_actor_factory(tmp_path, task) -> None:
    llm = FakeLLMClient({"baseline": [reply(WRONG, RED_TESTS)] * 2})
    report = run(tmp_path, llm, replace(task, config=RunConfig(max_rounds=4)), single_pass=False, max_rounds=2)
    assert len(report.rounds) == 2 and len(llm.calls) == 2
    assert report.halt_reason == "not passing after 2 rounds"


def test_conflicting_modes_are_refused() -> None:
    with pytest.raises(ValueError, match="single_pass"):
        SingleAgentBaseline(single_pass=True, max_rounds=3)
    with pytest.raises(ValueError, match="at least 1"):
        SingleAgentBaseline(single_pass=False, max_rounds=0)


def test_baseline_uses_the_default_model_not_a_role_override(tmp_path, task) -> None:
    cfg = RunConfig(model_id="m-default", effort="medium", builder_model="m-builder", checker_effort="low")
    report = run(tmp_path, FakeLLMClient({"baseline": [reply()]}), replace(task, config=cfg))
    assert [(s.role, s.model_id, s.effort) for s in report.role_settings] == [("baseline", "m-default", "medium")]
    summary = json.loads(next((tmp_path / "logs").glob("*/summary.json")).read_text())
    assert summary["models"] == {"baseline": {"model": "m-default", "effort": "medium"}}
