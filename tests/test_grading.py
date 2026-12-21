"""HoldoutGrader and outcome classification. Real pytest sandbox, no LLM."""

import pytest

from actor_factory.grading import HoldoutGrader, classify_outcome
from actor_factory.sandbox import temporary_workspace
from actor_factory.schemas import (
    FileChange, HoldoutResult, PatchArtifact, Route, RunConfig, RunOutcome, SpecSource, TaskInput,
)

TASK = TaskInput(task_id="t", spec_text="s", spec_source=SpecSource.INLINE)
HOLDOUT = "from calc import add\n\ndef test_hidden():\n    assert add(20, 22) == 42\n"
PASSED = HoldoutResult(ran=True, passed=True, run=None)
FAILED = HoldoutResult(ran=True, passed=False, run=None)
O = RunOutcome


@pytest.mark.parametrize("route, passed, failed, none", [
    (Route.TO_GRADER, O.VERIFIED, O.WRONG_BUT_GREEN, O.VERIFIED),
    (Route.GRADE_AT_CAP, O.DRIFT_ESCALATED, O.GENUINE_FAILURE, O.GENUINE_FAILURE),
    (Route.ESCALATE_TESTS, O.DRIFT_ESCALATED, O.DRIFT_ESCALATED, O.DRIFT_ESCALATED),
    (Route.HALT_BUDGET, O.HALTED_BUDGET, O.HALTED_BUDGET, O.HALTED_BUDGET),
    (None, O.HALTED_CYCLE, O.HALTED_CYCLE, O.HALTED_CYCLE),
])
def test_every_route_and_holdout_result(route, passed, failed, none) -> None:
    assert [classify_outcome(route, h) for h in (PASSED, FAILED, None)] == [passed, failed, none]


def test_repair_is_not_a_final_route() -> None:
    with pytest.raises(ValueError, match="does not end a run"):
        classify_outcome(Route.REPAIR, None)


@pytest.mark.parametrize("body, holdout, passed", [
    ("return a + b", HOLDOUT, True),
    ("return a - b", HOLDOUT, False),
    ("return a + b", "import pytest\n\n@pytest.mark.skip\ndef test_h():\n    pass\n", False),
])
def test_grader_reports_counts_but_never_the_hidden_tests(body, holdout, passed) -> None:
    patch = PatchArtifact(round_num=1, rationale="", ast_sha256="", changes=(
        FileChange(path="calc.py", new_content=f"def add(a, b):\n    {body}\n"),))
    with temporary_workspace(TASK) as ws:
        result = HoldoutGrader(RunConfig()).grade(ws, patch, holdout)
        assert ws.files == ()                                    # graded in a copy
    assert result.ran and result.passed is passed
    assert "add(20, 22)" not in result.to_json()
