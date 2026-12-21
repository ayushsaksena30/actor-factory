"""SupervisorController: runs one task through the role actors (LLD §6, §7.1).

The Supervisor is the only component that talks to actors. It sends every
request, logs every reply, and applies the deterministic rules in `guards` and
`routing`. The LLM roles never decide what happens next.
"""

import re
import secrets
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, TextIO

import pykka

from actor_factory.actors import (
    BuilderActor, ClaudeCodeCLIClient, LLMClient, LogicCheckerActor, PlannerActor,
    RoleReply, TesterActor,
)
from actor_factory.sandbox import PytestSandboxRunner, temporary_workspace
from actor_factory.schemas import (
    CheckerVerdict, ContextBundle, HoldoutResult, PatchArtifact, RepairFeedback, Route,
    RoundRecord, RunOutcome, RunReport, StagedWorkspace, StructuredSpec, TaskInput,
    TestRunResult, TestSuiteArtifact, VerdictTarget, VerificationBundle,
)
from actor_factory.supervisor.collection import collection_workspace
from actor_factory.supervisor.guards import GuardrailPolicy, ast_sha256
from actor_factory.supervisor.log import MessageLog, Redactor, RunLogDir
from actor_factory.supervisor.routing import (
    classify_outcome, decide_next, repair_or_stop, tests_passed,
)

__all__ = ["HOLDOUT_TEST_PATH", "SupervisorController"]

HOLDOUT_TEST_PATH = "tests/test_holdout.py"
_ACTORS = {"planner": PlannerActor, "builder": BuilderActor,
           "tester": TesterActor, "checker": LogicCheckerActor}
_FUTURE_GRACE_S = 10.0     # lets the client's own timeout fire first and kill its process


class SupervisorController:
    """`llm=None` uses the Claude Code CLI with each task's own config.

    `logs_dir` is resolved against the current directory at run time.
    `stream` receives the live lines when `RunConfig.stream_logs` is set
    (default: stdout).
    """

    def __init__(self, llm: LLMClient | None = None, *, runs_dir: str | Path = "runs",
                 logs_dir: str | Path = "logs", stream: TextIO | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._llm = llm
        self._runs_dir = Path(runs_dir)
        self._logs_dir = Path(logs_dir)
        self._stream = stream
        self._clock = clock
        self.last_logs_dir: Path | None = None

    def run_task(self, task: TaskInput) -> RunReport:
        """Run one task and return its report.

        Never raises for a failed run: an actor or sandbox error is returned in
        `RunReport.error`, and such a run must be repeated, not scored. Writes
        messages.jsonl, payloads/ and report.json to `<runs_dir>/<run_id>/`,
        and always writes the readable logs to `<logs_dir>/<timestamp>/`.
        """
        cfg = task.config
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", task.task_id)[:40]
        run_id = f"{safe}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        logs = RunLogDir.create(
            self._logs_dir, redact=Redactor(task.holdout_tests),
            stream=(self._stream or sys.stdout) if cfg.stream_logs else None,
            previews=cfg.log_previews,
            header={"run_id": run_id, "task_id": task.task_id, "model": cfg.model_id,
                    "effort": cfg.effort, "max_rounds": cfg.max_rounds,
                    "holdout": "yes (content never logged)" if task.holdout_tests else "no",
                    "runs_dir": self._runs_dir / run_id})
        self.last_logs_dir = logs.path
        run = _Run(run_id, task, self._llm or ClaudeCodeCLIClient(cfg),
                   MessageLog(self._runs_dir / run_id, mirror=logs),
                   GuardrailPolicy(cfg, clock=self._clock))
        report = run.execute()
        (self._runs_dir / run_id / "report.json").write_text(
            report.to_json(indent=2), encoding="utf-8")
        logs.finish(report, runs_dir=self._runs_dir / run_id)
        return report


class _BudgetExhausted(Exception):
    """Raised before an LLM call when no budget is left."""


@dataclass(frozen=True, slots=True)
class _Pending:
    role: str
    kind: str
    round_num: int
    future: pykka.Future[Any]
    deadline: float


class _Run:
    """All mutable state of one run. Used by one thread."""

    def __init__(self, run_id: str, task: TaskInput, llm: LLMClient,
                 log: MessageLog, policy: GuardrailPolicy) -> None:
        self.run_id, self.task, self.cfg = run_id, task, task.config
        self.log, self.policy = log, policy
        self._llm = llm
        self._refs: dict[str, pykka.ActorRef[Any]] = {}
        self.spec: StructuredSpec | None = None
        self.tests: TestSuiteArtifact | None = None
        self.patch: PatchArtifact | None = None
        self.patch_rejected = False        # a rejected patch is never executed or graded
        self.holdout: HoldoutResult | None = None
        self.rounds: list[RoundRecord] = []
        self.round_num = 0                 # 0 = planning

    # -- lifecycle ----------------------------------------------------------

    def execute(self) -> RunReport:
        outcome = RunOutcome.GENUINE_FAILURE   # placeholder that `error` overrides
        halt_reason = error = None
        try:
            for role, actor in _ACTORS.items():
                self._refs[role] = actor.start(self._llm)
            with temporary_workspace(self.task) as ws:
                try:
                    route, halt_reason = self._pipeline(ws)
                except _BudgetExhausted as exc:
                    route, halt_reason = Route.HALT_BUDGET, str(exc)
                self.holdout = self._grade(ws)
            outcome = classify_outcome(route, self.holdout)
        except Exception as exc:               # any actor/infra failure ends this run only
            error = f"{type(exc).__name__}: {exc}"
            halt_reason = "actor or infrastructure error"
            self._note("error", error, payload=traceback.format_exception(exc), status="error")
        finally:
            self._stop_actors()
        self._state("REPORTED", f"error, not scored: {error}" if error else outcome.value)
        return RunReport(
            run_id=self.run_id, task_id=self.task.task_id, system="actor_factory",
            outcome=outcome, spec=self.spec, rounds=tuple(self.rounds), final_patch=self.patch,
            tests=self.tests, holdout=self.holdout, usage=self.policy.usage,
            message_log=self.log.records, halt_reason=halt_reason, error=error)

    def _stop_actors(self) -> None:
        stopping = [ref.stop(block=False) for ref in self._refs.values()]
        for future in stopping:
            try:
                future.get(timeout=1.0)
            except pykka.Timeout:
                pass    # still inside an LLM call; its daemon thread ends with that call

    # -- pipeline -----------------------------------------------------------

    def _pipeline(self, ws: StagedWorkspace) -> tuple[Route | None, str | None]:
        """Run until a terminal route. Returns (route, halt reason); the route
        is None if a repeated patch stopped the run."""
        self._state("PLANNING")
        spec = self.spec = self._receive(self._send("planner", "plan", "plan", self.task))

        self.round_num = 1
        self._state("BUILDING+TESTING")
        build = self._send("builder", "build", "build", spec, self.task.context, None)
        test = self._send("tester", "generate_tests", "tests", spec)    # both now in flight
        self.patch = self._receive(build)
        tests = self.tests = self._receive(test)

        self._state("VALIDATING_TESTS")
        if not self._collects(ws, spec, tests):
            tests = self.tests = self._receive(
                self._send("tester", "generate_tests", "tests", spec))
            if not self._collects(ws, spec, tests):
                return Route.ESCALATE_TESTS, "the test suite could not be collected twice"
        tests = self.tests = replace(tests, frozen=True)    # never reassigned after this
        self._state("TESTS_FROZEN")

        runner = PytestSandboxRunner(self.cfg, test_path=tests.test_path)
        while True:
            route, reason, feedback = self._round(ws, runner, spec, tests)
            if route is not Route.REPAIR:
                return route, reason
            self.round_num += 1
            self._state("REPAIRING")
            self.patch = self._receive(self._send(
                "builder", "build", "build", spec, self.task.context, feedback,
                payload=feedback))

    def _round(self, ws: StagedWorkspace, runner: PytestSandboxRunner, spec: StructuredSpec,
               tests: TestSuiteArtifact) -> tuple[Route | None, str | None, RepairFeedback | None]:
        """Guard, hash, test, check and route the current patch."""
        n = self.round_num
        self._state("HASHING")
        digest = ast_sha256(self.patch.changes, ws)
        patch = self.patch = replace(self.patch, ast_sha256=digest)
        violations = self.policy.patch_violations(patch.changes, ws)
        self.patch_rejected = bool(violations)
        if violations:
            return self._reject(digest, violations)
        if self.policy.is_ast_cycle(digest):
            self._record(digest, None, None, None)
            return None, f"round {n} repeated an earlier patch", None

        self._state("SANDBOX")
        run = runner.execute(ws, patch, tests.test_code, self.cfg.sandbox_timeout_s)
        self._note("sandbox", _describe(run), payload=run.to_dict(), sender="sandbox",
                   status="pass" if tests_passed(run) else "fail", duration_s=run.duration_s)

        self._state("CHECKING")
        bundle = VerificationBundle(spec=spec, patch=patch, tests=tests, run=run,
                                    builder_rationale=patch.rationale,
                                    tester_rationale=tests.rationale)
        try:
            verdict = self._receive(self._send("checker", "check", "verdict", bundle))
        except _BudgetExhausted:
            self._record(digest, run, None, Route.HALT_BUDGET)
            raise

        route = decide_next(run, verdict, n + 1, self.policy.usage, self.policy)
        self._record(digest, run, verdict, route)
        self._state("ROUTING", route.value)
        match route:
            case Route.TO_GRADER:
                return route, None, None
            case Route.ESCALATE_TESTS:
                return route, f"Logic Checker blamed the tests: {verdict.reason}", None
            case Route.HALT_BUDGET:
                return route, f"budget exhausted after round {n}", None
            case Route.GRADE_AT_CAP:
                return route, f"not passing after {n} rounds", None
        return route, None, _feedback(run, verdict, n + 1)

    def _reject(self, digest: str, violations: dict[str, str],
                ) -> tuple[Route, str | None, RepairFeedback | None]:
        """A forbidden change is the Builder's failure, not a run error: it costs
        the round, and the reason goes back as feedback."""
        n = self.round_num
        reason = "Patch rejected. " + "; ".join(f"{p!r}: {why}" for p, why in violations.items())
        self._state("PATCH_REJECTED", reason)
        route = repair_or_stop(n + 1, self.policy.usage, self.policy)
        self._record(digest, None, None, route)
        self._state("ROUTING", route.value)
        if route is not Route.REPAIR:
            return route, reason, None
        self._refs["builder"].proxy().discard(tuple(violations)).get(timeout=_FUTURE_GRACE_S)
        return route, None, RepairFeedback(next_round=n + 1, trimmed_traceback=None,
                                           checker_reason=reason)

    def _collects(self, ws: StagedWorkspace, spec: StructuredSpec,
                  tests: TestSuiteArtifact) -> bool:
        with collection_workspace(ws, spec.interface) as copy:
            result = PytestSandboxRunner(
                self.cfg, workspace=copy, interface=spec.interface, test_path=tests.test_path,
            ).collect(tests.test_code)
        self._note("collection", f"{'ok' if result.ok else 'FAILED'}: {result.collected} collected",
                   payload=result.output, sender="sandbox",
                   status="ok" if result.ok else "failed")
        return result.ok

    def _grade(self, ws: StagedWorkspace) -> HoldoutResult | None:
        """Run the holdout on the final patch, whatever the route (for metrics).

        A rejected patch is not run, so at the round cap it is a GENUINE_FAILURE.
        """
        if self.task.holdout_tests is None or self.patch is None or self.patch_rejected:
            return None
        self._state("GRADING")
        runner = PytestSandboxRunner(self.cfg, test_path=HOLDOUT_TEST_PATH)
        run = runner.execute(ws, self.patch, self.task.holdout_tests)
        # Failure output quotes the hidden tests, so only the counts are kept.
        run = replace(run, trimmed_traceback="(holdout output withheld)")
        self._note("holdout", _describe(run), sender="grader",
                   status="pass" if tests_passed(run) else "fail", duration_s=run.duration_s)
        return HoldoutResult(ran=True, passed=tests_passed(run), run=run)

    # -- actor messaging ----------------------------------------------------

    def _send(self, role: str, method: str, kind: str, *args: Any,
              payload: RepairFeedback | None = None) -> _Pending:
        """Check the budget, log the request and start the call."""
        if not self.policy.within_budget(self.policy.usage):
            raise _BudgetExhausted(f"budget exhausted before {role}.{method}")
        self.log.append("supervisor", role, f"{kind}_request", self.round_num, f"{role}.{method}()",
                        payload.to_dict() if payload is not None else None,
                        status="sent", preview=_preview_args(args))
        future = getattr(self._refs[role].proxy(), method)(*args)
        deadline = time.monotonic() + self.cfg.llm_timeout_s + _FUTURE_GRACE_S
        return _Pending(role, kind, self.round_num, future, deadline)

    def _receive(self, p: _Pending) -> Any:
        """Wait for a reply, then count and log it. Re-raises actor errors."""
        try:
            reply: RoleReply[Any] = p.future.get(timeout=max(p.deadline - time.monotonic(), 0))
        except pykka.Timeout:
            raise TimeoutError(f"{p.role} did not reply in time") from None
        self.policy.add_usage(reply.usage, checker=p.role == "checker")
        self.log.append(p.role, "supervisor", p.kind, p.round_num,
                        f"{_describe(reply.value)} [{reply.usage.total_tokens} tokens, "
                        f"{reply.usage.wall_clock_s:.1f}s]", reply.value.to_dict(),
                        status="ok", tokens=reply.usage.total_tokens,
                        duration_s=reply.usage.wall_clock_s)
        return reply.value

    # -- logging ------------------------------------------------------------

    def _state(self, name: str, detail: str = "") -> None:
        self._note("state", f"{name}: {detail}" if detail else name)

    def _note(self, kind: str, summary: str, *, payload: Any = None, sender: str = "supervisor",
              status: str = "info", duration_s: float | None = None) -> None:
        self.log.append(sender, "supervisor", kind, self.round_num, summary, payload,
                        status=status, duration_s=duration_s)

    def _record(self, digest: str, run: TestRunResult | None,
                verdict: CheckerVerdict | None, route: Route | None) -> None:
        self.rounds.append(RoundRecord(self.round_num, digest, run, verdict, route))


def _feedback(run: TestRunResult, verdict: CheckerVerdict, next_round: int) -> RepairFeedback:
    trace = None
    if not run.green:
        trace = run.trimmed_traceback
    elif not tests_passed(run):
        trace = f"pytest exited with 0 but no test passed.\n{run.trimmed_traceback}"
    reason = verdict.reason if verdict.target is VerdictTarget.CODE else None
    return RepairFeedback(next_round=next_round, trimmed_traceback=trace, checker_reason=reason)


def _preview_args(args: tuple[Any, ...]) -> str:
    """One line describing what a request carries. Never the holdout: a
    TaskInput is shown by its spec text only."""
    parts = []
    for arg in args:
        match arg:
            case TaskInput():
                parts.append(f"spec: {arg.spec_text}; {len(arg.context.files)} file(s)")
            case ContextBundle():
                parts.append(f"{len(arg.files)} existing file(s)")
            case RepairFeedback():
                if arg.trimmed_traceback:
                    last = arg.trimmed_traceback.strip().splitlines()[-1:]
                    parts.append(f"failure: {last[0] if last else ''}")
                if arg.checker_reason:
                    parts.append(f"finding: {arg.checker_reason}")
            case VerificationBundle():
                parts.append(f"round bundle: {_describe(arg.run)}; patch {arg.patch.ast_sha256[:12]}")
            case None:
                continue
            case _:
                parts.append(_describe(arg))
    return " | ".join(parts)


def _describe(value: Any) -> str:
    """One line for the report timeline."""
    match value:
        case StructuredSpec():
            return f"{value.mode.value}: {value.summary}"
        case PatchArtifact():
            return f"patch: {', '.join(c.path for c in value.changes) or 'no changes'}"
        case TestSuiteArtifact():
            return f"suite: {value.test_path}, {len(value.test_code.splitlines())} lines"
        case CheckerVerdict():
            target = f":{value.target.value}" if value.target else ""
            return f"{value.verdict.value}{target}: {value.reason}"
        case TestRunResult():
            return (f"{'pass' if tests_passed(value) else 'fail'}: {value.passed} passed, "
                    f"{value.failed} failed, {value.errors} errors"
                    f"{', timed out' if value.timed_out else ''}")
    return type(value).__name__
