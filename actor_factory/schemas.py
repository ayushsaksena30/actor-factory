"""Data schemas for Actor Factory (docs/lld.md §3).

Every record is a frozen, slotted dataclass. Every record serialises to JSON
(for `runs/<run_id>/state.json` and `messages.jsonl`) and reads back into an
equal object:

    text = report.to_json()
    assert RunReport.from_json(text) == report

JSON mapping: enums -> their value, Path -> str, tuple -> list, nested
records -> objects. Decoding checks types and rejects unknown keys, so a
corrupt or outdated state file fails loudly instead of resuming wrongly.
"""

import dataclasses
import json
import types
import typing
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum, IntEnum, StrEnum
from functools import cache
from pathlib import Path
from typing import Any, Literal, Self

from actor_factory import config

__all__ = [
    # enums
    "TaskMode", "SpecSource", "Verdict", "VerdictTarget", "RunOutcome",
    "DriftChoice", "Route",
    # records
    "RunConfig", "InputFile", "ContextBundle", "TaskInput", "InterfaceContract",
    "StructuredSpec", "FileChange", "PatchArtifact", "TestSuiteArtifact",
    "StagedWorkspace", "TestRunResult", "RepairFeedback", "VerificationBundle",
    "CheckerVerdict", "ResourceUsage", "HoldoutResult", "MessageRecord",
    "RoundRecord", "RunReport",
    # serialisation
    "JsonRecord", "to_jsonable", "from_jsonable",
]


# ---------------------------------------------------------------------------
# JSON serialisation
# ---------------------------------------------------------------------------


def to_jsonable(value: Any) -> Any:
    """Convert a schema value into plain JSON types (dict, list, str, int, float, bool, None)."""
    if value is None:
        return None
    if isinstance(value, Enum):  # before str/int: StrEnum and IntEnum subclass them
        return value.value
    if isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Path):
        return str(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, (tuple, list)):
        return [to_jsonable(v) for v in value]
    raise TypeError(f"cannot serialise {type(value).__name__} to JSON")


@cache
def _hints(cls: type) -> dict[str, Any]:
    return typing.get_type_hints(cls)


def from_jsonable(tp: Any, data: Any, where: str = "$") -> Any:
    """Rebuild a value of type `tp` from plain JSON data, checking types on the way."""
    origin = typing.get_origin(tp)

    if tp is type(None):
        if data is not None:
            raise TypeError(f"{where}: expected null, got {data!r}")
        return None

    if origin in (types.UnionType, typing.Union):
        args = typing.get_args(tp)
        if data is None and type(None) in args:
            return None
        errors = []
        for arg in args:
            if arg is type(None):
                continue
            try:
                return from_jsonable(arg, data, where)
            except (TypeError, ValueError) as exc:
                errors.append(str(exc))
        raise TypeError(f"{where}: {data!r} matches no type in {tp} ({'; '.join(errors)})")

    if origin is Literal:
        allowed = typing.get_args(tp)
        if isinstance(data, str) and data in allowed:
            return data
        raise ValueError(f"{where}: {data!r} is not one of {allowed}")

    if origin is tuple:
        if not isinstance(data, list):
            raise TypeError(f"{where}: expected a list, got {type(data).__name__}")
        args = typing.get_args(tp)
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(from_jsonable(args[0], v, f"{where}[{i}]") for i, v in enumerate(data))
        if len(args) != len(data):
            raise ValueError(f"{where}: expected {len(args)} items, got {len(data)}")
        return tuple(from_jsonable(a, v, f"{where}[{i}]") for i, (a, v) in enumerate(zip(args, data)))

    if isinstance(tp, type):
        if issubclass(tp, Enum):
            base = int if issubclass(tp, IntEnum) else str
            if isinstance(data, bool) or not isinstance(data, base):
                raise TypeError(f"{where}: expected {tp.__name__} value, got {data!r}")
            try:
                return tp(data)
            except ValueError:
                raise ValueError(f"{where}: {data!r} is not a valid {tp.__name__}") from None
        if dataclasses.is_dataclass(tp):
            return _record_from_jsonable(tp, data, where)
        if tp is Path:
            if not isinstance(data, str):
                raise TypeError(f"{where}: expected a path string, got {data!r}")
            return Path(data)
        if tp is bool:
            if not isinstance(data, bool):
                raise TypeError(f"{where}: expected bool, got {data!r}")
            return data
        if tp is int:
            if isinstance(data, bool) or not isinstance(data, int):
                raise TypeError(f"{where}: expected int, got {data!r}")
            return data
        if tp is float:
            if isinstance(data, bool) or not isinstance(data, (int, float)):
                raise TypeError(f"{where}: expected number, got {data!r}")
            return float(data)
        if tp is str:
            if not isinstance(data, str):
                raise TypeError(f"{where}: expected str, got {data!r}")
            return data

    raise TypeError(f"{where}: unsupported schema type {tp!r}")


def _record_from_jsonable(cls: type, data: Any, where: str) -> Any:
    if not isinstance(data, Mapping):
        raise TypeError(f"{where}: expected an object for {cls.__name__}, got {type(data).__name__}")
    fields = {f.name: f for f in dataclasses.fields(cls) if f.init}
    unknown = sorted(set(data) - set(fields))
    if unknown:
        raise ValueError(f"{where}: unknown field(s) for {cls.__name__}: {', '.join(unknown)}")
    missing = sorted(
        name for name, f in fields.items()
        if name not in data
        and f.default is dataclasses.MISSING
        and f.default_factory is dataclasses.MISSING
    )
    if missing:
        raise ValueError(f"{where}: missing field(s) for {cls.__name__}: {', '.join(missing)}")
    hints = _hints(cls)
    kwargs = {k: from_jsonable(hints[k], v, f"{where}.{k}") for k, v in data.items()}
    return cls(**kwargs)


class JsonRecord:
    """Mixin giving every schema record `to_dict/to_json/from_dict/from_json`."""

    __slots__ = ()

    def to_dict(self) -> dict[str, Any]:
        return to_jsonable(self)

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False, allow_nan=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        return from_jsonable(cls, data)

    @classmethod
    def from_json(cls, text: str) -> Self:
        return cls.from_dict(json.loads(text))


record = dataclass(frozen=True, slots=True)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class TaskMode(StrEnum):
    REPAIR = "repair"          # fix existing code so it meets the spec
    FEATURE = "feature"        # add new functionality / modules from the spec


class SpecSource(StrEnum):
    TASK_DIR = "task_dir"      # --task tasks/<id>  (reads spec.md, interface.py, inputs/, holdout/)
    FILE = "file"              # --spec-file PATH
    INLINE = "inline"          # --spec "TEXT"
    STDIN = "stdin"            # multi-line stdin, ended with Ctrl+D (EOF)


class Verdict(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"


class VerdictTarget(StrEnum):
    CODE = "code"
    TESTS = "tests"


class RunOutcome(StrEnum):
    VERIFIED = "VERIFIED"                  # own tests green + PASS + holdout passed (or no holdout)
    WRONG_BUT_GREEN = "WRONG_BUT_GREEN"    # own tests green + PASS, holdout failed
    DRIFT_ESCALATED = "DRIFT_ESCALATED"    # FAIL:tests, uncollectable tests, or red at cap but holdout passed
    GENUINE_FAILURE = "GENUINE_FAILURE"    # red at round cap and holdout failed / absent
    HALTED_CYCLE = "HALTED_CYCLE"          # AST-normalised patch hash seen before
    HALTED_BUDGET = "HALTED_BUDGET"        # token or wall-clock budget exhausted


class DriftChoice(IntEnum):
    PATCH_CODE = 1
    UPDATE_SPEC = 2
    INSPECT_TRACE = 3
    WRITE_MANUAL_FIX = 4


class Route(StrEnum):
    TO_GRADER = "to_grader"                # green + PASS
    REPAIR = "repair"                      # red or FAIL:code, guards allow another round
    ESCALATE_TESTS = "escalate_tests"      # FAIL:tests
    GRADE_AT_CAP = "grade_at_cap"          # red or FAIL:code, round limit reached
    HALT_BUDGET = "halt_budget"            # red or FAIL:code, budget exhausted


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@record
class RunConfig(JsonRecord):
    """Per-run settings. Defaults come from `actor_factory.config`."""

    model_id: str = config.MODEL_ID                  # pinned, identical for Actor Factory and baseline
    effort: str = config.EFFORT                      # explicit effort setting, identical for both
    max_rounds: int = config.MAX_ROUNDS              # 1 build + up to 3 repairs
    token_budget: int = config.TOKEN_BUDGET          # per task, all roles incl. Logic Checker
    wall_clock_budget_s: float = config.WALL_CLOCK_BUDGET_S  # per task
    llm_timeout_s: float = config.LLM_TIMEOUT_S      # per actor call (future.get timeout)
    sandbox_timeout_s: float = config.SANDBOX_TIMEOUT_S      # per pytest run
    traceback_max_lines: int = config.TRACEBACK_MAX_LINES
    max_files: int = config.MAX_FILES
    max_file_bytes: int = config.MAX_FILE_BYTES
    max_total_bytes: int = config.MAX_TOTAL_BYTES
    allow_pytest_config_patches: bool = config.ALLOW_PYTEST_CONFIG_PATCHES
    stream_logs: bool = config.STREAM_LOGS            # live actor lines on stdout
    log_previews: bool = config.LOG_PREVIEWS          # one-line prompt/reply previews
    # Per-role overrides; None falls back to model_id / effort (see `for_role`).
    planner_model: str | None = config.ROLE_MODELS["planner"]
    builder_model: str | None = config.ROLE_MODELS["builder"]
    tester_model: str | None = config.ROLE_MODELS["tester"]
    checker_model: str | None = config.ROLE_MODELS["checker"]
    planner_effort: str | None = config.ROLE_EFFORTS["planner"]
    builder_effort: str | None = config.ROLE_EFFORTS["builder"]
    tester_effort: str | None = config.ROLE_EFFORTS["tester"]
    checker_effort: str | None = config.ROLE_EFFORTS["checker"]

    def __post_init__(self) -> None:
        if not self.model_id.strip():
            raise ValueError("model_id must be a non-empty, pinned model ID")
        if self.effort not in config.EFFORT_LEVELS:
            raise ValueError(f"effort must be one of {config.EFFORT_LEVELS}, got {self.effort!r}")
        for name in ("max_rounds", "token_budget", "traceback_max_lines",
                     "max_files", "max_file_bytes", "max_total_bytes",
                     "wall_clock_budget_s", "llm_timeout_s", "sandbox_timeout_s"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if self.max_file_bytes > self.max_total_bytes:
            raise ValueError("max_file_bytes cannot exceed max_total_bytes")
        for role in config.AGENT_ROLES:
            model, effort = getattr(self, f"{role}_model"), getattr(self, f"{role}_effort")
            if model is not None and not model.strip():
                raise ValueError(f"{role}_model must be None or a non-empty, pinned model ID")
            if effort is not None and effort not in config.EFFORT_LEVELS:
                raise ValueError(f"{role}_effort must be one of {config.EFFORT_LEVELS}, got {effort!r}")

    def for_role(self, role: str) -> tuple[str, str]:
        """(model, effort) for one role. Roles without an override, and other
        callers such as the baseline, get model_id and effort."""
        if role not in config.AGENT_ROLES:
            return self.model_id, self.effort
        return (getattr(self, f"{role}_model") or self.model_id,
                getattr(self, f"{role}_effort") or self.effort)

    def role_settings(self) -> "tuple[RoleSetting, ...]":
        """The resolved setting of every agent role, for reports and logs."""
        return tuple(RoleSetting(role, *self.for_role(role)) for role in config.AGENT_ROLES)


@record
class InputFile(JsonRecord):
    rel_path: str                          # relative to the input root, POSIX style
    kind: str                              # suffix without dot: "py", "json", "csv", "yaml", "md", "log", ...
    size_bytes: int
    content: str | None                    # None if binary or skipped by cap
    truncated: bool = False                # head+tail kept for oversized text files


@record
class ContextBundle(JsonRecord):
    """Optional code/data context. `ContextBundle()` is the empty bundle."""

    root: Path | None = None               # project dir if one was given, else None
    files: tuple[InputFile, ...] = ()
    skipped: tuple[tuple[str, str], ...] = ()   # (rel_path, reason): ignored dir, binary, cap hit
    total_bytes: int = 0

    @property
    def is_empty(self) -> bool:
        return not self.files


@record
class TaskInput(JsonRecord):
    task_id: str
    spec_text: str
    spec_source: SpecSource
    context: ContextBundle = field(default_factory=ContextBundle)  # empty = pure feature task
    config: RunConfig = field(default_factory=RunConfig)
    interface_code: str | None = None      # OPTIONAL explicit interface (signatures + docstrings)
    holdout_tests: str | None = None       # OPTIONAL holdout suite (benchmark runs)
    mode: TaskMode | None = None           # None = let PlannerActor decide

    def __post_init__(self) -> None:
        if not self.task_id.strip():
            raise ValueError("task_id must be non-empty")
        if not self.spec_text.strip():
            raise ValueError("spec_text must be non-empty")


@record
class InterfaceContract(JsonRecord):
    module_path: str                       # e.g. "solution/merge.py"
    source: str                            # signatures + docstrings only, no bodies
    provided: bool                         # True = from interface_code, False = inferred by Planner


@record
class StructuredSpec(JsonRecord):
    task_id: str
    mode: TaskMode
    summary: str
    requirements: tuple[str, ...]          # numbered R1..Rn, each traceable to the raw spec
    acceptance_criteria: tuple[str, ...]
    edge_cases: tuple[str, ...]
    interface: InterfaceContract
    assumptions: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()          # public signatures of the other existing modules, no bodies


@record
class FileChange(JsonRecord):
    path: str                              # relative path inside the workspace
    new_content: str | None                # full new file content; None = delete


@record
class PatchArtifact(JsonRecord):
    round_num: int
    changes: tuple[FileChange, ...]
    rationale: str                         # <= 2 sentences, passed to the Logic Checker
    ast_sha256: str                        # filled by the Supervisor, not by the Builder


@record
class TestSuiteArtifact(JsonRecord):
    __test__ = False                       # not a pytest test class

    test_path: str                         # e.g. "tests/test_generated.py"
    test_code: str
    rationale: str                         # <= 2 sentences, passed to the Logic Checker
    frozen: bool = False                   # True after Round 1 validation


@record
class StagedWorkspace(JsonRecord):
    root: Path                             # temp dir; deleted after the run unless kept for resume
    source_root: Path | None               # original location (read-only for the loop)
    files: tuple[str, ...]                 # staged relative paths


@record
class TestRunResult(JsonRecord):
    __test__ = False                       # not a pytest test class

    green: bool                            # True iff exit_code == 0
    exit_code: int
    passed: int
    failed: int
    errors: int
    timed_out: bool
    duration_s: float
    trimmed_traceback: str                 # <= RunConfig.traceback_max_lines

    def __post_init__(self) -> None:
        if self.green != (self.exit_code == 0):
            raise ValueError("green must be True iff exit_code == 0")


@record
class RepairFeedback(JsonRecord):
    next_round: int
    trimmed_traceback: str | None          # present when the run was red
    checker_reason: str | None             # present when the verdict was FAIL:code


@record
class VerificationBundle(JsonRecord):
    spec: StructuredSpec                   # includes the InterfaceContract
    patch: PatchArtifact
    tests: TestSuiteArtifact               # the frozen suite
    run: TestRunResult
    builder_rationale: str
    tester_rationale: str
    raw_spec: str = ""                     # the person's own words; the plan may have lost some
    context: ContextBundle = ContextBundle()   # the input files, before the patch


@record
class CheckerVerdict(JsonRecord):
    verdict: Verdict
    target: VerdictTarget | None           # None iff verdict == PASS
    reason: str                            # one sentence

    def __post_init__(self) -> None:
        if (self.verdict is Verdict.PASS) != (self.target is None):
            raise ValueError("target must be None for PASS and set (code|tests) for FAIL")


@record
class ResourceUsage(JsonRecord):
    input_tokens: int = 0
    output_tokens: int = 0
    llm_calls: int = 0
    wall_clock_s: float = 0.0
    checker_tokens: int = 0                # Logic Checker share, reported separately

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@record
class HoldoutResult(JsonRecord):
    ran: bool                              # False when TaskInput.holdout_tests is None
    passed: bool | None
    run: TestRunResult | None

    def __post_init__(self) -> None:
        if not self.ran and (self.passed is not None or self.run is not None):
            raise ValueError("a holdout that did not run has passed=None and run=None")
        if self.ran and self.passed is None:
            raise ValueError("a holdout that ran must record passed")


@record
class MessageRecord(JsonRecord):
    seq: int                               # strictly increasing per run
    ts: float
    sender: str                            # "supervisor", "planner", "builder", ...
    recipient: str
    kind: str                              # "plan", "build", "tests", "verdict", "sandbox", ...
    round_num: int
    summary: str                           # one line for the report timeline
    payload_ref: str | None = None         # file under runs/<run_id>/ holding the full payload


@record
class RoundRecord(JsonRecord):
    round_num: int
    patch_sha256: str
    run: TestRunResult | None              # None if halted before the sandbox (cycle)
    verdict: CheckerVerdict | None
    route: Route | None


@record
class RoleSetting(JsonRecord):
    """The model and effort one role actually ran with."""

    role: str
    model_id: str
    effort: str


@record
class RunReport(JsonRecord):
    run_id: str
    task_id: str
    system: Literal["actor_factory", "single_agent_baseline"]
    outcome: RunOutcome
    spec: StructuredSpec | None
    rounds: tuple[RoundRecord, ...]
    final_patch: PatchArtifact | None
    tests: TestSuiteArtifact | None
    holdout: HoldoutResult | None          # also recorded for halted runs (metrics only)
    usage: ResourceUsage
    message_log: tuple[MessageRecord, ...]
    halt_reason: str | None = None
    error: str | None = None               # actor/infra error; such runs are re-run, not scored
    oscillations_observed: int = 0         # baseline only: repeated hashes found after the run
    resumes: int = 0                       # how often a person resumed the run
    role_settings: tuple[RoleSetting, ...] = ()   # resolved (model, effort) per role

    @property
    def is_scored(self) -> bool:
        """False for errored runs, whose `outcome` is only a placeholder, and for
        resumed runs, whose outcome had human help. Leave both out of every metric."""
        return self.error is None and self.resumes == 0
