"""Schema-stage checks: imports, defaults, invariants and JSON round-trips."""

import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

from actor_factory import config, schemas
from actor_factory.schemas import (
    CheckerVerdict, ContextBundle, DriftChoice, FileChange, HoldoutResult,
    InputFile, InterfaceContract, MessageRecord, PatchArtifact, RepairFeedback,
    ResourceUsage, RoundRecord, Route, RunConfig, RunOutcome, RunReport,
    SpecSource, StagedWorkspace, StructuredSpec, TaskInput, TaskMode,
    TestRunResult, TestSuiteArtifact, Verdict, VerdictTarget, VerificationBundle,
)

# --- sample instances / mock data ----------------------------------------------------------

SPEC = StructuredSpec(
    task_id="merge_intervals",
    mode=TaskMode.REPAIR,
    summary="Merge overlapping intervals.",
    requirements=("R1 merge overlaps", "R2 keep sorted order"),
    acceptance_criteria=("[(1,3),(2,4)] -> [(1,4)]",),
    edge_cases=("empty list", "touching intervals"),
    interface=InterfaceContract("solution/merge.py", "def merge(xs): ...", provided=True),
    assumptions=("inputs are closed intervals",),
)
PATCH = PatchArtifact(
    round_num=2,
    changes=(FileChange("solution/merge.py", "def merge(xs):\n    return xs\n"),
             FileChange("old.py", None)),
    rationale="Sort before merging.",
    ast_sha256="ab" * 32,
)
TESTS = TestSuiteArtifact("tests/test_generated.py", "def test_x():\n    assert True\n", "Covers R1-R2.", frozen=True)
RED = TestRunResult(False, 1, 3, 1, 0, False, 0.42, "AssertionError: ...")
GREEN = TestRunResult(True, 0, 4, 0, 0, False, 0.40, "")
FAIL_CODE = CheckerVerdict(Verdict.FAIL, VerdictTarget.CODE, "Touching intervals are not merged.")
PASS = CheckerVerdict(Verdict.PASS, None, "Matches the spec.")
CONTEXT = ContextBundle(
    root=Path("/tmp/project"),
    files=(InputFile("solution/merge.py", "py", 120, "def merge(xs): ..."),
           InputFile("data/big.log", "log", 500_000, "head\n...\ntail", truncated=True),
           InputFile("logo.png", "png", 2048, None)),
    skipped=((".git", "ignored dir"), ("huge.csv", "cap: max_file_bytes")),
    total_bytes=500_120,
)
TASK_FULL = TaskInput(
    task_id="merge_intervals", spec_text="Merge overlapping intervals.", spec_source=SpecSource.TASK_DIR,
    context=CONTEXT, config=RunConfig(effort="xhigh"), interface_code="def merge(xs): ...",
    holdout_tests="def test_h(): ...", mode=TaskMode.REPAIR,
)
REPORT = RunReport(
    run_id="20261216-0001", task_id="merge_intervals", system="actor_factory",
    outcome=RunOutcome.VERIFIED, spec=SPEC,
    rounds=(RoundRecord(1, "cd" * 32, RED, FAIL_CODE, Route.REPAIR),
            RoundRecord(2, "ab" * 32, GREEN, PASS, Route.TO_GRADER),
            RoundRecord(3, "ef" * 32, None, None, None)),
    final_patch=PATCH, tests=TESTS,
    holdout=HoldoutResult(True, True, GREEN),
    usage=ResourceUsage(41_000, 9_000, 7, 133.5, 3_200),
    message_log=(MessageRecord(1, 1765900000.0, "supervisor", "planner", "plan", 0, "plan request"),
                 MessageRecord(2, 1765900003.5, "planner", "supervisor", "plan", 0, "spec ready", "payloads/0002.json")),
)

SAMPLES = [
    RunConfig(), CONTEXT, ContextBundle(), TASK_FULL, SPEC, PATCH, TESTS,
    StagedWorkspace(Path("/tmp/ws"), None, ("solution/merge.py",)),
    RED, GREEN, RepairFeedback(2, "AssertionError", "Touching intervals are not merged."),
    VerificationBundle(SPEC, PATCH, TESTS, GREEN, "Sort first.", "Covers R1-R2."),
    PASS, FAIL_CODE, ResourceUsage(), HoldoutResult(False, None, None), REPORT,
]


# --- defaults --------------------------------------------------------------------

def test_run_config_defaults_come_from_config_module():
    cfg = RunConfig()
    assert cfg.model_id == config.MODEL_ID == "claude-haiku-5-5"
    assert cfg.effort == config.EFFORT == "medium"
    assert cfg.max_rounds == 4
    assert (cfg.token_budget, cfg.wall_clock_budget_s, cfg.llm_timeout_s, cfg.sandbox_timeout_s) == (200_000, 900.0, 300.0, 60.0)
    assert cfg.traceback_max_lines == 40
    assert (cfg.max_files, cfg.max_file_bytes, cfg.max_total_bytes) == (200, 200_000, 2_000_000)


def test_task_input_optional_fields_default_to_empty():
    task = TaskInput(task_id="t1", spec_text="Add a slugify() helper.", spec_source=SpecSource.INLINE)
    assert task.context == ContextBundle() and task.context.is_empty
    assert task.context.root is None and task.context.files == () and task.context.skipped == ()
    assert task.interface_code is None and task.holdout_tests is None and task.mode is None
    assert task.config == RunConfig()


def test_every_record_is_frozen_and_slotted():
    records = [getattr(schemas, n) for n in schemas.__all__ if dataclasses.is_dataclass(getattr(schemas, n))]
    assert len(records) == 19
    for cls in records:
        params = cls.__dataclass_params__
        assert params.frozen, cls
        assert "__slots__" in cls.__dict__, cls
    with pytest.raises(dataclasses.FrozenInstanceError):
        RunConfig().max_rounds = 9


def test_enum_values():
    assert [c.value for c in DriftChoice] == [1, 2, 3, 4]
    assert {o.value for o in RunOutcome} == {
        "VERIFIED", "WRONG_BUT_GREEN", "DRIFT_ESCALATED", "GENUINE_FAILURE", "HALTED_CYCLE", "HALTED_BUDGET"}
    assert {r.value for r in Route} == {"to_grader", "repair", "escalate_tests", "grade_at_cap", "halt_budget"}


# --- serialisation ----------------------------------------------------------------

@pytest.mark.parametrize("obj", SAMPLES, ids=lambda o: type(o).__name__)
def test_json_round_trip(obj):
    text = obj.to_json()
    json.loads(text)  # plain, valid JSON
    assert type(obj).from_json(text) == obj


def test_json_shape_is_plain():
    data = json.loads(REPORT.to_json())
    assert data["outcome"] == "VERIFIED"
    assert data["rounds"][0]["route"] == "repair"
    assert data["rounds"][0]["verdict"] == {"verdict": "FAIL", "target": "code", "reason": "Touching intervals are not merged."}
    assert data["usage"]["checker_tokens"] == 3_200
    ctx = json.loads(CONTEXT.to_json())
    assert ctx["root"] == "/tmp/project" and ctx["skipped"][0] == [".git", "ignored dir"]


def test_minimal_task_json_omits_nothing_and_reloads():
    task = TaskInput(task_id="t1", spec_text="Add slugify().", spec_source=SpecSource.STDIN)
    data = task.to_dict()
    assert data["context"] == {"root": None, "files": [], "skipped": [], "total_bytes": 0}
    assert TaskInput.from_dict({"task_id": "t1", "spec_text": "Add slugify().", "spec_source": "stdin"}) == task


@pytest.mark.parametrize("bad, match", [
    ({"verdict": "MAYBE", "target": None, "reason": "x"}, "not a valid Verdict"),
    ({"verdict": "PASS", "target": None, "reason": 3}, "expected str"),
    ({"verdict": "PASS", "target": None, "reason": "x", "extra": 1}, "unknown field"),
    ({"verdict": "PASS", "target": None}, "missing field"),
])
def test_decoding_rejects_bad_data(bad, match):
    with pytest.raises((TypeError, ValueError), match=match):
        CheckerVerdict.from_dict(bad)


def test_decoding_rejects_bool_for_int_and_bad_literal():
    data = REPORT.to_dict()
    data["usage"]["llm_calls"] = True
    with pytest.raises(TypeError, match=r"\$\.usage\.llm_calls"):
        RunReport.from_dict(data)
    data = REPORT.to_dict()
    data["system"] = "something_else"
    with pytest.raises(ValueError, match="not one of"):
        RunReport.from_dict(data)


# --- invariants ---------------------------------------------------------------------

@pytest.mark.parametrize("make", [
    lambda: CheckerVerdict(Verdict.PASS, VerdictTarget.CODE, "x"),
    lambda: CheckerVerdict(Verdict.FAIL, None, "x"),
    lambda: TestRunResult(True, 1, 0, 1, 0, False, 0.1, ""),
    lambda: TestRunResult(False, 0, 1, 0, 0, False, 0.1, ""),
    lambda: HoldoutResult(False, True, None),
    lambda: HoldoutResult(True, None, GREEN),
    lambda: RunConfig(effort="turbo"),
    lambda: RunConfig(model_id=" "),
    lambda: RunConfig(max_rounds=0),
    lambda: RunConfig(max_file_bytes=3_000_000),
    lambda: TaskInput(task_id="t", spec_text="  ", spec_source=SpecSource.INLINE),
])
def test_invariants_are_enforced(make):
    with pytest.raises(ValueError):
        make()


# --- entry point ---------------------------------------------------------------------

def test_python_m_actor_factory_imports_cleanly():
    root = Path(__file__).resolve().parents[1]
    proc = subprocess.run([sys.executable, "-m", "actor_factory"], cwd=root, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert "claude-haiku-5-5" in proc.stdout and "max_rounds=4" in proc.stdout
