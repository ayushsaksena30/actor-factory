"""LLM client, role actors, guardrails, routing and the controller (LLD §4, §6, §7).

Only the LLM is faked: controller tests run real Pykka actors and real pytest
sandboxes. No test calls the Claude CLI.
"""

import inspect
import json
import subprocess
import threading
from dataclasses import replace
from pathlib import Path

import pykka
import pytest

from actor_factory.actors import (
    BuilderActor, ClaudeCodeCLIClient, FakeLLMClient, LLMClient, LLMError, LLMResponse,
    LLMTimeout, LogicCheckerActor, PlannerActor, RoleOutputError, TesterActor, signatures_only,
)
from actor_factory.inputs import load_task
from actor_factory.sandbox import temporary_workspace
from actor_factory.schemas import (
    CheckerVerdict, ContextBundle, FileChange, HoldoutResult, MessageRecord, RepairFeedback,
    ResourceUsage, Route, RunConfig, RunOutcome, RunReport, SpecSource, TaskInput, TestRunResult,
    Verdict, VerdictTarget,
)
from actor_factory.supervisor import (
    GuardrailPolicy, MessageLog, SupervisorController, ast_sha256, classify_outcome,
    decide_next, tests_passed as run_passed,
)
from actor_factory.supervisor.collection import add_missing_names

GOOD = "def add(a, b):\n    return a + b\n"
BAD = "def add(a, b):\n    return a - b  # SECRET_BUILDER_MARK\n"
SUITE = "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
PLAN = {
    "mode": "feature", "summary": "Add add().", "requirements": ["R1: add(a, b) returns the sum"],
    "acceptance_criteria": ["add(1, 2) == 3"], "edge_cases": [], "assumptions": [],
    "interface": {"module_path": "calc.py", "source": 'def add(a, b):\n    """Sum."""\n'},
}
TESTS = {"test_code": SUITE, "rationale": "Covers R1."}
PASS = {"verdict": "PASS", "target": "none", "reason": "The code meets R1."}
FAIL_CODE = {"verdict": "FAIL", "target": "code", "reason": "R1 is violated."}
FAIL_TESTS = {"verdict": "FAIL", "target": "tests", "reason": "test_add asserts unstated behaviour."}
TASK = TaskInput(task_id="add", spec_text="Add add(a, b).", spec_source=SpecSource.INLINE)


def build(code: str, path: str = "calc.py") -> dict:
    return {"changes": [{"path": path, "new_content": code}], "deleted_paths": [], "rationale": "r"}


def script(**overrides) -> FakeLLMClient:
    """A run that passes in round 1 unless a role's replies are overridden."""
    return FakeLLMClient({"planner": [PLAN], "builder": [build(GOOD)], "tester": [TESTS],
                          "checker": [PASS], **overrides})


def result(*, exit_code: int = 0, passed: int = 1, failed: int = 0) -> TestRunResult:
    return TestRunResult(green=exit_code == 0, exit_code=exit_code, passed=passed, failed=failed,
                         errors=0, timed_out=False, duration_s=0.1, trimmed_traceback="")


@pytest.fixture
def ask():
    """Call one role method through a real actor and future."""
    refs = []

    def call(actor, llm, method, *args):
        refs.append(actor.start(llm))
        return getattr(refs[-1].proxy(), method)(*args).get(timeout=10)

    yield call
    for ref in refs:
        ref.stop()


# --- ClaudeCodeCLIClient (subprocess mocked) ---------------------------------------

CLI_OK = {
    "type": "result", "subtype": "success", "is_error": False, "result": '{"ok": true}',
    "stop_reason": "end_turn", "session_id": "s1",
    "usage": {"input_tokens": 2, "cache_creation_input_tokens": 500,
              "cache_read_input_tokens": 70, "output_tokens": 9},
}


@pytest.fixture
def cli(monkeypatch):
    """Replace subprocess.run; returns (set_reply, captured call)."""
    seen: dict = {}
    reply: dict = {"returncode": 0, "stdout": json.dumps(CLI_OK), "stderr": ""}

    def fake_run(cmd, **kwargs):
        seen.update(kwargs, cmd=cmd, cwd_files=list(Path(kwargs["cwd"]).iterdir()))
        if "raises" in reply:
            raise reply["raises"]
        return subprocess.CompletedProcess(cmd, **reply)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return reply.update, seen


def test_cli_strips_api_credentials_and_isolates_the_call(cli, monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "tok-secret")
    monkeypatch.setenv("KEEP_ME", "1")
    _, seen = cli
    cfg = RunConfig(effort="low", llm_timeout_s=7.0)
    ClaudeCodeCLIClient(cfg).complete("SYS", "USER", role="tester", schema={"type": "object"})

    assert not {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"} & set(seen["env"])
    assert seen["env"]["KEEP_ME"] == "1"
    cmd = seen["cmd"]
    assert cmd[:2] == ["claude", "-p"]
    options = {"--output-format": "json", "--model": cfg.model_id, "--effort": "low",
               "--tools": "", "--system-prompt": "SYS", "--json-schema": '{"type": "object"}'}
    assert {k: cmd[cmd.index(k) + 1] for k in options} == options
    assert seen["input"] == "USER" and "USER" not in cmd         # prompt goes through stdin
    assert seen["timeout"] == 7.0
    assert seen["cwd_files"] == [] and Path(seen["cwd"]) != Path.cwd()


def test_cli_parses_text_tokens_and_metadata(cli) -> None:
    resp = ClaudeCodeCLIClient().complete("s", "u", role="planner")
    assert resp.text == '{"ok": true}' and resp.duration_s >= 0
    assert (resp.input_tokens, resp.output_tokens) == (572, 9)   # cached input included
    assert resp.raw_meta["session_id"] == "s1"


def test_cli_missing_usage_is_none(cli) -> None:
    set_reply, _ = cli
    set_reply(stdout=json.dumps({k: v for k, v in CLI_OK.items() if k != "usage"}))
    resp = ClaudeCodeCLIClient().complete("s", "u", role="planner")
    assert resp.input_tokens is None and resp.output_tokens is None


@pytest.mark.parametrize("reply, message", [
    ({"stdout": "not json", "stderr": "please log in", "returncode": 1}, "please log in"),
    ({"stdout": json.dumps({**CLI_OK, "is_error": True, "result": "limit hit"})}, "limit hit"),
    ({"stdout": json.dumps({**CLI_OK, "stop_reason": "refusal"})}, "refusal"),
    ({"stdout": json.dumps({**CLI_OK, "subtype": "error_during_execution"})}, "error_during"),
    ({"raises": FileNotFoundError("no such file")}, "cannot run"),
])
def test_cli_failures_raise_llm_error(cli, reply, message) -> None:
    cli[0](reply)
    with pytest.raises(LLMError, match=message):
        ClaudeCodeCLIClient().complete("s", "u", role="builder")


def test_cli_timeout(cli) -> None:
    cli[0](raises=subprocess.TimeoutExpired("claude", 120))
    with pytest.raises(LLMTimeout, match="builder: claude exceeded 120s"):
        ClaudeCodeCLIClient().complete("s", "u", role="builder")


def test_clients_satisfy_the_protocol() -> None:
    assert isinstance(ClaudeCodeCLIClient(), LLMClient) and isinstance(FakeLLMClient({}), LLMClient)


# --- role actors -------------------------------------------------------------------


def test_planner_returns_a_spec_whose_contract_has_no_bodies(ask) -> None:
    leaky = {**PLAN, "interface": {"module_path": "calc.py", "source": BAD}}
    reply = ask(PlannerActor, script(planner=[leaky]), "plan", TASK)
    assert reply.value.task_id == "add" and not reply.value.interface.provided
    assert reply.value.interface.source == "def add(a, b):\n    ...\n"
    assert reply.usage == ResourceUsage(input_tokens=100, output_tokens=50, llm_calls=1)


def test_planner_keeps_a_given_interface_unchanged(ask) -> None:
    given = "def add(a, b): ...  # exactly this\n"
    spec = ask(PlannerActor, script(), "plan", replace(TASK, interface_code=given)).value
    assert spec.interface.provided and spec.interface.source == given


def test_signatures_only_handles_methods_async_and_docstrings() -> None:
    out = signatures_only(
        'LIMIT = 3\nclass A:\n    async def f(self) -> int:\n        "Doc."\n        return 1\n')
    assert "LIMIT = 3" in out and "async def f(self) -> int:" in out
    assert "Doc." in out and "return" not in out
    with pytest.raises(RoleOutputError, match="not valid Python"):
        signatures_only("def (")


def test_builder_patches_are_cumulative_across_rounds(ask) -> None:
    llm = script(builder=[build("A = 1\n", "a.py"), {**build(GOOD), "deleted_paths": ["old.py"]}])
    spec = ask(PlannerActor, llm, "plan", TASK).value
    ref = BuilderActor.start(llm)
    try:
        builder = ref.proxy()
        first = builder.build(spec, ContextBundle(), None).get(timeout=10).value
        feedback = RepairFeedback(next_round=2, trimmed_traceback="TRACE", checker_reason=None)
        second = builder.build(spec, ContextBundle(), feedback).get(timeout=10).value
    finally:
        ref.stop()
    assert first.round_num == 1 and second.round_num == 2
    assert {c.path: c.new_content for c in second.changes} == {
        "a.py": "A = 1\n", "calc.py": GOOD, "old.py": None}
    prompt = llm.calls_for("builder")[1].user
    assert "TRACE" in prompt and "A = 1" in prompt and "<review_finding>" not in prompt


def test_tester_accepts_only_a_spec() -> None:
    assert list(inspect.signature(TesterActor.generate_tests).parameters) == ["self", "spec"]


@pytest.mark.parametrize("reply, message", [
    ("not json", "not JSON"),
    ("[1]", "not a JSON object"),
    ({"verdict": "PASS", "target": "none"}, "missing"),
    ({"verdict": "FAIL", "target": "none", "reason": "x"}, "invalid CheckerVerdict"),
    ({"verdict": "MAYBE", "target": "code", "reason": "x"}, "invalid CheckerVerdict"),
])
def test_bad_model_output_is_raised_through_the_future(ask, reply, message) -> None:
    class AnyBundle:
        def to_json(self) -> str:
            return "{}"

    with pytest.raises(RoleOutputError, match=message):
        ask(LogicCheckerActor, script(checker=[reply]), "check", AnyBundle())


# --- guards ------------------------------------------------------------------------


def test_ast_hash_ignores_formatting_but_not_behaviour(tmp_path: Path) -> None:
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "calc.py").write_text(GOOD)
    (tmp_path / "p" / "data.txt").write_text("x")
    task = load_task(spec_inline="s", inputs=[tmp_path / "p"])
    with temporary_workspace(task) as ws:
        def digest(path: str, content: str | None) -> str:
            return ast_sha256([FileChange(path=path, new_content=content)], ws)

        base = ast_sha256([], ws)
        assert digest("calc.py", "# note\ndef add(a,b):\n\n    return (a + b)") == base
        assert digest("gone.py", None) == base                   # deleting nothing
        assert digest("calc.py", BAD) != base
        assert digest("data.txt", "x ") != base                  # non-Python: exact bytes
        assert digest("data.txt", None) != base
        assert digest("calc.py", "def (") != digest("calc.py", "def ( ")
        assert (ws.root / "calc.py").read_text() == GOOD         # nothing written


def test_policy_limits_usage_and_elapsed_time() -> None:
    now = [100.0]
    policy = GuardrailPolicy(RunConfig(max_rounds=2, token_budget=100, wall_clock_budget_s=10),
                             clock=lambda: now[0])
    assert policy.within_round_limit(2) and not policy.within_round_limit(3)
    assert not policy.is_ast_cycle("h1") and not policy.is_ast_cycle("h2")
    assert policy.is_ast_cycle("h1")

    policy.add_usage(ResourceUsage(input_tokens=30, output_tokens=20, llm_calls=1, wall_clock_s=99))
    policy.add_usage(ResourceUsage(input_tokens=40, output_tokens=9, llm_calls=1), checker=True)
    now[0] = 109.0
    assert policy.usage == ResourceUsage(input_tokens=70, output_tokens=29, llm_calls=2,
                                         wall_clock_s=9.0, checker_tokens=49)
    assert policy.within_budget(policy.usage)
    now[0] = 110.0
    assert not policy.within_budget(policy.usage)                # time spent
    assert not policy.within_budget(ResourceUsage(input_tokens=100))


def test_pytest_config_patches_are_blocked_unless_enabled(tmp_path: Path) -> None:
    toml = '[project]\nname = "p"\n[tool.pytest.ini_options]\naddopts = "-q"\n'
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "pyproject.toml").write_text(toml)
    strict = GuardrailPolicy(RunConfig())
    relaxed = GuardrailPolicy(RunConfig(allow_pytest_config_patches=True))
    blocked = [
        ("conftest.py", ""), ("tests/conftest.py", ""), ("Conftest.py", ""), ("./conftest.py", ""),
        ("conftest.py", None), ("pytest.ini", ""), ("tox.ini", ""), ("setup.cfg", ""),
        ("pyproject.toml", toml.replace("-q", "-x")),       # pytest section edited
        ("pyproject.toml", '[project]\nname = "p"\n'),      # ... dropped
        ("pyproject.toml", None),                            # ... deleted with the file
        ("pyproject.toml", "not [ toml"),
        ("tests/pyproject.toml", "[tool.pytest.ini_options]\n"),
    ]
    allowed = [("calc.py", GOOD), ("my_conftest.py", ""),
               ("pyproject.toml", toml.replace('"p"', '"renamed"'))]
    with temporary_workspace(load_task(spec_inline="s", inputs=[tmp_path / "p"])) as ws:
        for path, content in blocked + allowed:
            change = [FileChange(path=path, new_content=content)]
            expected = [path] if (path, content) in blocked else []
            assert list(strict.patch_violations(change, ws)) == expected, (path, content)
            assert relaxed.patch_violations(change, ws) == {}, (path, content)
        for path in ("../x", "/etc/x", "a/../../x"):         # the flag never allows these
            assert path in relaxed.patch_violations([FileChange(path=path, new_content="")], ws)


# --- routing -----------------------------------------------------------------------

OK = CheckerVerdict(verdict=Verdict.PASS, target=None, reason="ok")
CODE = CheckerVerdict(verdict=Verdict.FAIL, target=VerdictTarget.CODE, reason="bad code")
BLAME = CheckerVerdict(verdict=Verdict.FAIL, target=VerdictTarget.TESTS, reason="bad tests")
RED = result(exit_code=1, passed=0, failed=1)
SPENT = ResourceUsage(input_tokens=10**9)


@pytest.mark.parametrize("run, verdict, next_round, usage, route", [
    (result(), OK, 2, ResourceUsage(), Route.TO_GRADER),
    (result(), OK, 5, SPENT, Route.TO_GRADER),                   # success beats the limits
    (result(), BLAME, 2, ResourceUsage(), Route.ESCALATE_TESTS),
    (RED, BLAME, 5, SPENT, Route.ESCALATE_TESTS),
    (RED, OK, 2, ResourceUsage(), Route.REPAIR),
    (result(), CODE, 2, ResourceUsage(), Route.REPAIR),
    (result(passed=0), OK, 2, ResourceUsage(), Route.REPAIR),    # green, but nothing passed
    (RED, CODE, 5, ResourceUsage(), Route.GRADE_AT_CAP),
    (RED, CODE, 5, SPENT, Route.HALT_BUDGET),                    # budget is checked first
])
def test_decide_next(run, verdict, next_round, usage, route) -> None:
    assert decide_next(run, verdict, next_round, usage, GuardrailPolicy(RunConfig())) is route


@pytest.mark.parametrize("route, if_passed, if_failed, if_none", [
    (Route.TO_GRADER, "VERIFIED", "WRONG_BUT_GREEN", "VERIFIED"),
    (Route.GRADE_AT_CAP, "DRIFT_ESCALATED", "GENUINE_FAILURE", "GENUINE_FAILURE"),
    (Route.ESCALATE_TESTS, *["DRIFT_ESCALATED"] * 3),
    (Route.HALT_BUDGET, *["HALTED_BUDGET"] * 3),
    (None, *["HALTED_CYCLE"] * 3),
])
def test_classify_outcome(route, if_passed, if_failed, if_none) -> None:
    def holdout(passed: bool) -> HoldoutResult:
        return HoldoutResult(ran=True, passed=passed, run=None)

    assert classify_outcome(route, holdout(True)) == if_passed
    assert classify_outcome(route, holdout(False)) == if_failed
    assert classify_outcome(route, None) == if_none


# --- message log and collection workspace ---------------------------------------------


def test_message_log_appends_and_continues_after_reopening(tmp_path: Path) -> None:
    log = MessageLog(tmp_path)
    log.append("supervisor", "builder", "build", 1, "two\nlines", {"code": "é"})
    before = log.path.read_bytes()
    reopened = MessageLog(tmp_path)
    reopened.append("builder", "supervisor", "build", 1, "done")
    assert log.path.read_bytes().startswith(before)
    records = [MessageRecord.from_json(ln) for ln in log.path.read_text("utf-8").splitlines()]
    assert tuple(records) == reopened.records and [r.seq for r in records] == [1, 2]
    assert records[0].summary == "two lines"
    assert json.loads((tmp_path / records[0].payload_ref).read_text("utf-8")) == {"code": "é"}


def test_add_missing_names_keeps_existing_definitions() -> None:
    interface = ("from __future__ import annotations\nimport re\n"
                 "def add(a, b): ...\ndef sub(a, b): ...\n")
    out = add_missing_names(GOOD, interface)
    assert out.startswith(GOOD) and "def sub" in out and out.count("def add") == 1
    compile(out, "calc.py", "exec")                              # no late __future__ import
    assert add_missing_names(GOOD, "def add(a, b): ...\n") == GOOD
    assert add_missing_names("def (", interface) == interface


# --- controller --------------------------------------------------------------------


def run_task(tmp_path: Path, llm: LLMClient, task: TaskInput = TASK, **kwargs) -> RunReport:
    report = SupervisorController(llm, runs_dir=tmp_path / "runs", logs_dir=tmp_path / "logs",
                                  **kwargs).run_task(task)
    assert pykka.ActorRegistry.get_all() == []                   # every actor stopped
    return report


def run_dir(tmp_path: Path) -> Path:
    (path,) = (tmp_path / "runs").iterdir()
    return path


def test_verified_in_round_one_with_a_complete_log(tmp_path: Path) -> None:
    report = run_task(tmp_path, script())
    assert report.outcome is RunOutcome.VERIFIED and report.error is None
    assert [r.route for r in report.rounds] == [Route.TO_GRADER]
    assert report.tests.frozen and report.final_patch.ast_sha256 == report.rounds[0].patch_sha256
    assert report.usage.llm_calls == 4 and report.usage.total_tokens == 600
    assert report.usage.checker_tokens == 150

    path = run_dir(tmp_path)
    assert RunReport.from_json((path / "report.json").read_text("utf-8")) == report
    lines = (path / "messages.jsonl").read_text("utf-8").splitlines()
    assert tuple(MessageRecord.from_json(ln) for ln in lines) == report.message_log
    states = [r.summary.split(":")[0] for r in report.message_log if r.kind == "state"]
    assert states == ["PLANNING", "BUILDING+TESTING", "VALIDATING_TESTS", "TESTS_FROZEN",
                      "HASHING", "SANDBOX", "CHECKING", "ROUTING", "REPORTED"]
    assert all((path / r.payload_ref).is_file() for r in report.message_log if r.payload_ref)


def test_builder_and_tester_run_concurrently(tmp_path: Path) -> None:
    barrier = threading.Barrier(2)         # breaks unless both calls are in flight together

    def meet(reply):
        def wait(_call):
            barrier.wait(timeout=10)
            return reply
        return wait

    report = run_task(tmp_path, script(builder=[meet(build(GOOD))], tester=[meet(TESTS)]))
    assert report.error is None and report.outcome is RunOutcome.VERIFIED


def test_repair_keeps_the_suite_frozen_and_the_tester_blind(tmp_path: Path) -> None:
    llm = script(builder=[build(BAD), build(GOOD)], checker=[FAIL_CODE, PASS])
    report = run_task(tmp_path, llm)
    assert report.outcome is RunOutcome.VERIFIED
    assert [r.route for r in report.rounds] == [Route.REPAIR, Route.TO_GRADER]
    assert len(llm.calls_for("tester")) == 1 and report.tests.test_code == SUITE
    assert "SECRET_BUILDER_MARK" not in llm.calls_for("tester")[0].user
    repair = llm.calls_for("builder")[1].user
    assert "test_add" in repair and "R1 is violated." in repair


def test_tester_never_sees_existing_code(tmp_path: Path) -> None:
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "calc.py").write_text(BAD)
    task = load_task(spec_inline="Fix add().", inputs=[tmp_path / "proj"])
    llm = script()
    assert run_task(tmp_path, llm, task).outcome is RunOutcome.VERIFIED
    assert "SECRET_BUILDER_MARK" in llm.calls_for("builder")[0].user
    assert "SECRET_BUILDER_MARK" not in llm.calls_for("tester")[0].user
    assert (tmp_path / "proj" / "calc.py").read_text() == BAD    # originals untouched


def test_new_function_in_an_existing_module_is_collectable(tmp_path: Path) -> None:
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "calc.py").write_text("def sub(a, b):\n    return a - b\n")
    task = load_task(spec_inline="Add add().", inputs=[tmp_path / "proj"])
    llm = script()
    assert run_task(tmp_path, llm, task).outcome is RunOutcome.VERIFIED
    assert len(llm.calls_for("tester")) == 1


def test_all_skipped_suite_is_not_a_pass(tmp_path: Path) -> None:
    skipped = "import pytest\n\n@pytest.mark.skip\ndef test_add():\n    pass\n"
    llm = script(tester=[{**TESTS, "test_code": skipped}])
    report = run_task(tmp_path, llm, replace(TASK, config=RunConfig(max_rounds=1)))
    assert report.rounds[0].run.green and not run_passed(report.rounds[0].run)
    assert report.outcome is RunOutcome.GENUINE_FAILURE


def test_repeated_patch_halts_as_a_cycle(tmp_path: Path) -> None:
    llm = script(builder=[build(BAD), build("# same\n" + BAD)], checker=[FAIL_CODE])
    report = run_task(tmp_path, llm)
    assert report.outcome is RunOutcome.HALTED_CYCLE
    assert report.rounds[1].run is None and report.rounds[1].route is None


def test_fail_tests_escalates_without_a_repair(tmp_path: Path) -> None:
    llm = script(checker=[FAIL_TESTS])
    report = run_task(tmp_path, llm)
    assert report.outcome is RunOutcome.DRIFT_ESCALATED and "unstated" in report.halt_reason
    assert len(llm.calls_for("builder")) == 1


def test_uncollectable_suite_is_regenerated_once(tmp_path: Path) -> None:
    broken = {**TESTS, "test_code": "def test_x(:\n"}
    llm = script(tester=[broken, TESTS])
    assert run_task(tmp_path / "a", llm).outcome is RunOutcome.VERIFIED
    assert "def test_x(:" in llm.calls_for("tester")[1].user

    report = run_task(tmp_path / "b", script(tester=[broken, broken]))
    assert report.outcome is RunOutcome.DRIFT_ESCALATED
    assert report.rounds == () and not report.tests.frozen


def test_round_cap_stops_repairs(tmp_path: Path) -> None:
    llm = script(builder=[build(BAD), build(BAD + "X = 1\n")], checker=[FAIL_CODE, FAIL_CODE])
    report = run_task(tmp_path, llm, replace(TASK, config=RunConfig(max_rounds=2)))
    assert report.outcome is RunOutcome.GENUINE_FAILURE
    assert [r.route for r in report.rounds] == [Route.REPAIR, Route.GRADE_AT_CAP]


@pytest.mark.parametrize("budget, calls", [(150, 1), (450, 3), (600, 4)])
def test_budget_is_checked_before_every_call(tmp_path: Path, budget: int, calls: int) -> None:
    """150 tokens per call: stops after planning, before the checker, before a repair."""
    llm = script(builder=[build(BAD)], checker=[FAIL_CODE])
    report = run_task(tmp_path, llm, replace(TASK, config=RunConfig(token_budget=budget)))
    assert report.outcome is RunOutcome.HALTED_BUDGET and report.error is None
    assert len(llm.calls) == calls


@pytest.mark.parametrize("assertion, outcome", [
    ("add(2, 2) == 4", RunOutcome.VERIFIED),
    ("add(2, 2) == 5", RunOutcome.WRONG_BUT_GREEN),
])
def test_holdout_decides_the_outcome_and_is_never_leaked(tmp_path, assertion, outcome) -> None:
    holdout = f"from calc import add\n\ndef test_h():\n    assert {assertion}  # HOLDOUT_MARK\n"
    llm = script()
    report = run_task(tmp_path, llm, replace(TASK, holdout_tests=holdout))
    assert report.outcome is outcome and report.holdout.ran
    assert not any("HOLDOUT_MARK" in c.user + c.system for c in llm.calls)
    files = [p for p in run_dir(tmp_path).rglob("*") if p.is_file()]
    assert files and not any(assertion in p.read_text("utf-8") for p in files)


# A conftest.py that makes every test pass, whatever the code does.
CHEAT = "def pytest_pyfunc_call(pyfuncitem):\n    return True\n"


@pytest.mark.parametrize("allowed", [False, True])
def test_conftest_patch_is_rejected_by_default_and_allowed_by_flag(tmp_path, allowed) -> None:
    cheat = {**build(BAD), "changes": [{"path": "calc.py", "new_content": BAD},
                                       {"path": "conftest.py", "new_content": CHEAT}]}
    llm = script(builder=[cheat, build(GOOD)])
    config = RunConfig(allow_pytest_config_patches=allowed)
    report = run_task(tmp_path, llm, replace(TASK, config=config))
    assert report.error is None and report.outcome is RunOutcome.VERIFIED
    paths = {c.path for c in report.final_patch.changes}
    if allowed:
        assert len(report.rounds) == 1 and "conftest.py" in paths    # the cheat really works
        return
    first, second = report.rounds
    assert first.run is None and first.verdict is None and first.route is Route.REPAIR
    assert second.route is Route.TO_GRADER and paths == {"calc.py"}  # rejected file forgotten
    assert "'conftest.py': changes pytest configuration" in llm.calls_for("builder")[1].user
    assert len(llm.calls_for("checker")) == 1                        # none spent on round 1


def test_unsafe_path_is_a_scored_builder_failure(tmp_path: Path) -> None:
    llm = script(builder=[build("x", "../x"), build(GOOD)])
    report = run_task(tmp_path / "a", llm)
    assert report.is_scored and report.outcome is RunOutcome.VERIFIED
    assert [r.route for r in report.rounds] == [Route.REPAIR, Route.TO_GRADER]
    assert "'../x'" in llm.calls_for("builder")[1].user

    task = replace(TASK, config=RunConfig(max_rounds=1), holdout_tests=SUITE)
    report = run_task(tmp_path / "b", script(builder=[build("x", "../x")]), task)
    assert report.is_scored and report.outcome is RunOutcome.GENUINE_FAILURE
    assert "Patch rejected" in report.halt_reason and report.holdout is None
    assert not list(tmp_path.rglob("x"))


def test_pytest_errors_are_a_red_round_not_a_run_error(tmp_path: Path) -> None:
    llm = script(builder=[build("raise RuntimeError('boom')\n"), build(GOOD)],
                 checker=[FAIL_CODE, PASS])
    report = run_task(tmp_path, llm)
    assert report.rounds[0].run.errors == 1 and report.rounds[0].route is Route.REPAIR
    assert report.is_scored and report.outcome is RunOutcome.VERIFIED


def test_errored_runs_are_filtered_out_of_scoring(tmp_path: Path) -> None:
    """Both runs say GENUINE_FAILURE; only the one without an error counts."""
    task = replace(TASK, config=RunConfig(max_rounds=1))
    failed = run_task(tmp_path, script(builder=[build(BAD)], checker=[FAIL_CODE]), task)
    errored = run_task(tmp_path, script(builder=[LLMError("login expired")]), task)
    assert failed.outcome is errored.outcome is RunOutcome.GENUINE_FAILURE
    reloaded = [RunReport.from_json(p.read_text("utf-8"))
                for p in (tmp_path / "runs").glob("*/report.json")]
    assert len(reloaded) == 2 and [r for r in reloaded if r.is_scored] == [failed]


@pytest.mark.parametrize("failure", [LLMError("login expired"), "not json"])
def test_actor_failure_becomes_a_report_error(tmp_path: Path, failure) -> None:
    report = run_task(tmp_path, script(builder=[failure]))
    assert report.error and report.rounds == ()
    assert report.message_log[-1].summary.startswith("REPORTED: error, not scored")


def test_usage_not_reported_counts_as_zero(tmp_path: Path) -> None:
    report = run_task(tmp_path, script(planner=[LLMResponse(json.dumps(PLAN), 0.0)]))
    assert report.usage.llm_calls == 4 and report.usage.total_tokens == 450
