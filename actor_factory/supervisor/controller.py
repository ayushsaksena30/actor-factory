"""SupervisorController: runs one task through the role actors (LLD §6, §7.1).

The Supervisor is the only component that talks to actors. It sends every
request, logs every reply, and applies the deterministic rules in `guards` and
`routing`. The LLM roles never decide what happens next.
"""

import json
import os
import re
import secrets
import shlex
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any, TextIO

import pykka

from actor_factory.actors import (
    BuilderActor, ClaudeCodeCLIClient, LLMClient, LogicCheckerActor, PlannerActor,
    RoleReply, TesterActor,
)
from actor_factory.grading import HOLDOUT_TEST_PATH, HoldoutGrader, classify_outcome, tests_passed
from actor_factory.report import ReportExporter, blocked_reason
from actor_factory.sandbox import PytestSandboxRunner, temporary_workspace
from actor_factory.schemas import (
    CheckerVerdict, ContextBundle, DriftChoice, FileChange, HoldoutResult, PatchArtifact,
    RepairFeedback, ResourceUsage, Route, RoundRecord, RunOutcome, RunReport, StagedWorkspace,
    StructuredSpec, TaskInput, TestRunResult, TestSuiteArtifact, Verdict, VerdictTarget,
    VerificationBundle,
)
from actor_factory.supervisor.collection import collection_workspace
from actor_factory.supervisor.guards import GuardrailPolicy, ast_sha256
from actor_factory.supervisor.log import MessageLog, Redactor, RunLogDir, redacted_json
from actor_factory.supervisor.routing import decide_next, repair_or_stop, set_aside_tests
from actor_factory.supervisor.state import (
    ResumeError, RunState, allowed_changes, load_state, manual_changes, save_state,
    save_workspace, sha256_text, workspace_hashes,
)

__all__ = ["HOLDOUT_TEST_PATH", "SupervisorController"]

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
        self.last_report_path: Path | None = None

    def run_task(self, task: TaskInput, *, holdout_path: str | Path | None = None) -> RunReport:
        """Run one task and return its report.

        Never raises for a failed run: an actor or sandbox error is returned in
        `RunReport.error`, and such a run must be repeated, not scored. Writes
        messages.jsonl, payloads/, state.json, report.json, report.html and the
        editable spec.md and workspace/ to `<runs_dir>/<run_id>/`, and always
        writes the readable logs to `<logs_dir>/<timestamp>/`.

        `holdout_path` is where `task.holdout_tests` came from. Only the path is
        saved, so that `resume_task` can read the tests again.
        """
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", task.task_id)[:40]
        run_id = f"{safe}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        run = self._open(run_id, task, GuardrailPolicy(task.config, clock=self._clock))
        if task.holdout_tests is not None and holdout_path is not None:
            run.holdout_path = str(Path(holdout_path).resolve())
        (run.log.run_dir / "spec.md").write_text(task.spec_text, encoding="utf-8", newline="")
        return self._finish(run, run.execute(run.from_planning))

    def resume_task(self, run_id: str, choice: DriftChoice, *, holdout_tests: str | None = None,
                    stream_logs: bool | None = None, log_previews: bool | None = None) -> RunReport:
        """Continue a run that wasn't verified, after a person's decision (LLD §7.3).

        PATCH_CODE        one more Builder round, same frozen tests and seen hashes
        UPDATE_SPEC       start again from planning with the edited spec.md
        INSPECT_TRACE     rebuild report.html with all payloads; the run doesn't change
        WRITE_MANUAL_FIX  test, check and grade the edited workspace/ once

        Raises `ResumeError`, changing nothing, if the choice isn't possible.
        Each resume gets a fresh token and time budget; the reported usage is the
        sum of all attempts. The previous report is kept as report.attempt<N>.json.
        `holdout_tests` is needed only if the saved path can't be read.
        """
        choice = DriftChoice(choice)
        if not run_id or Path(run_id).name != run_id or run_id == "..":
            raise ResumeError(f"not a run id: {run_id!r}")
        run_dir = self._runs_dir / run_id
        state = load_state(run_dir)
        if state.outcome is None:
            raise ResumeError(f"{run_id} is still running or was interrupted; start the task again")
        if choice is DriftChoice.INSPECT_TRACE:
            return self._inspect(run_dir, state, holdout_tests)
        if state.outcome is RunOutcome.VERIFIED and state.error is None:
            raise ResumeError(f"{run_id} is already VERIFIED; only choice 3 is possible")
        if blocked := blocked_reason(choice, spec=state.spec, tests=state.tests, patch=state.patch):
            raise ResumeError(blocked)

        cfg = state.task.config
        cfg = replace(cfg, stream_logs=cfg.stream_logs if stream_logs is None else stream_logs,
                      log_previews=cfg.log_previews if log_previews is None else log_previews)
        task = replace(state.task, config=cfg, holdout_tests=_load_holdout(state, holdout_tests))

        if choice is DriftChoice.UPDATE_SPEC:
            task = replace(task, spec_text=_read_text(run_dir / "spec.md", required=True))
            run = self._open(run_id, task, GuardrailPolicy(cfg, clock=self._clock), state, choice)
            return self._finish(run, run.execute(run.from_planning), state)

        # Exactly one more round, whatever the original cap was.
        next_round = state.round_num + 1
        policy = GuardrailPolicy(replace(cfg, max_rounds=next_round), clock=self._clock,
                                 seen=state.seen_hashes)
        with temporary_workspace(task) as ws:
            kept = allowed_changes(state.patch, policy, ws)
            if choice is DriftChoice.WRITE_MANUAL_FIX:
                edits = manual_changes(run_dir, state)
                if bad := policy.patch_violations(edits, ws):
                    raise ResumeError("manual fix rejected: "
                                      + "; ".join(f"{p!r}: {why}" for p, why in bad.items()))
        if choice is DriftChoice.PATCH_CODE:
            feedback = _resume_feedback(state, _read_text(run_dir / "note.md"), next_round)
            run = self._open(run_id, task, policy, state, choice)
            return self._finish(run, run.execute(lambda ws: run.from_repair(ws, kept, feedback)), state)

        merged = {c.path: c for c in (*kept, *edits)}
        patch = PatchArtifact(round_num=next_round, changes=tuple(merged.values()),
                              rationale="Manual fix written by a person.", ast_sha256="")
        run = self._open(run_id, task, policy, state, choice)
        return self._finish(run, run.execute(lambda ws: run.from_manual_fix(ws, patch)), state,
                            keep_workspace=True)

    # -- one run's files ----------------------------------------------------

    def _open(self, run_id: str, task: TaskInput, policy: GuardrailPolicy,
              state: RunState | None = None, choice: DriftChoice | None = None) -> "_Run":
        """Create the log folder and the run, carrying over `state` when resuming."""
        cfg = task.config
        run_dir = self._runs_dir / run_id
        redact = Redactor(task.holdout_tests)
        header = {"run_id": run_id, "task_id": task.task_id, "model": cfg.model_id,
                  "effort": cfg.effort, "max_rounds": cfg.max_rounds,
                  "roles": ", ".join(f"{s.role}={s.model_id}/{s.effort}" for s in cfg.role_settings()),
                  "holdout": "yes (content never logged)" if task.holdout_tests else "no",
                  "runs_dir": run_dir}
        if state is not None and choice is not None:
            header["resume"] = f"{choice.value} {choice.name} (resume {state.resumes + 1})"
        logs = RunLogDir.create(self._logs_dir, redact=redact, previews=cfg.log_previews, header=header,
                                settings=cfg.role_settings(),
                                stream=(self._stream or sys.stdout) if cfg.stream_logs else None)
        self.last_logs_dir = logs.path
        run = _Run(run_id, task, self._llm or ClaudeCodeCLIClient(cfg),
                   MessageLog(run_dir, mirror=logs), policy)
        if state is not None and choice is not None:
            run.carry_over(state, choice)
        return run

    def _finish(self, run: "_Run", report: RunReport, state: RunState | None = None, *,
                keep_workspace: bool = False) -> RunReport:
        run_dir = run.log.run_dir
        if state is not None and (run_dir / "report.json").is_file():
            os.replace(run_dir / "report.json", run_dir / f"report.attempt{state.resumes + 1}.json")
        (run_dir / "report.json").write_text(redacted_json(report), encoding="utf-8")
        files = (workspace_hashes(run_dir) if keep_workspace else
                 save_workspace(run_dir, run.task, run.patch, run.policy, state))
        save_state(run_dir, run.state(report, files))
        self._write_html(run_dir, report, Redactor(run.task.holdout_tests))
        run.log.mirror.finish(report, runs_dir=run_dir)
        return report

    def _inspect(self, run_dir: Path, state: RunState, holdout_tests: str | None) -> RunReport:
        try:
            report = RunReport.from_json((run_dir / "report.json").read_text(encoding="utf-8"))
            payloads = {m.payload_ref: json.loads((run_dir / m.payload_ref).read_text(encoding="utf-8"))
                        for m in report.message_log if m.payload_ref is not None}
        except (OSError, ValueError, TypeError) as exc:
            raise ResumeError(f"cannot read the saved run: {exc}") from None
        try:
            holdout = _load_holdout(state, holdout_tests)
        except ResumeError:
            holdout = None                 # nothing on disk holds it; this only adds a check
        self.last_logs_dir = None          # nothing runs, so there is nothing to log
        self._write_html(run_dir, report, Redactor(holdout), payloads)
        return report

    def _write_html(self, run_dir: Path, report: RunReport, redact: Redactor,
                    payloads: dict[str, Any] | None = None) -> None:
        cmd = None
        if report.outcome is not RunOutcome.VERIFIED or report.error is not None:
            cmd = f"python -m actor_factory resume {shlex.quote(report.run_id)}"
            if self._runs_dir != Path("runs"):
                cmd += f" --runs-dir {shlex.quote(str(self._runs_dir))}"
        path = run_dir / "report.html"
        path.write_text(ReportExporter(redact).render_html(report, cmd, payloads=payloads),
                        encoding="utf-8")
        self.last_report_path = path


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
        self.holdout_path: str | None = None
        self.resumes = 0
        self._earlier = ResourceUsage()    # spent by earlier attempts

    # -- lifecycle ----------------------------------------------------------

    def carry_over(self, state: RunState, choice: DriftChoice) -> None:
        """Continue from a saved state. UPDATE_SPEC keeps only the usage."""
        self.holdout_path = state.holdout_path
        self.resumes = state.resumes + 1
        self._earlier = state.usage
        if choice is not DriftChoice.UPDATE_SPEC:
            self.spec, self.tests, self.patch = state.spec, state.tests, state.patch
            self.rounds = list(state.rounds)
            self.round_num = state.round_num + 1
        self._state("RESUMED", f"choice {choice.value} {choice.name}")

    @property
    def usage(self) -> ResourceUsage:
        a, b = self._earlier, self.policy.usage
        return ResourceUsage(**{f.name: getattr(a, f.name) + getattr(b, f.name) for f in fields(a)})

    def state(self, report: RunReport | None = None,
              workspace_files: tuple[tuple[str, str], ...] = ()) -> RunState:
        holdout = self.task.holdout_tests
        return RunState(
            run_id=self.run_id, task=replace(self.task, holdout_tests=None),
            holdout_sha256=sha256_text(holdout) if holdout is not None else None,
            holdout_path=self.holdout_path, round_num=self.round_num, spec=self.spec,
            tests=self.tests, patch=self.patch, rounds=tuple(self.rounds),
            seen_hashes=self.policy.seen_hashes, usage=self.usage,
            outcome=report.outcome if report else None,
            halt_reason=report.halt_reason if report else None,
            error=report.error if report else None,
            resumes=self.resumes, workspace_files=workspace_files)

    def _checkpoint(self) -> None:
        """Save progress. A resumed run keeps the last finished state until it
        ends, so an interrupted resume can simply be started again."""
        if self.resumes == 0:
            save_state(self.log.run_dir, self.state())

    def execute(self, start: Callable[[StagedWorkspace], tuple[Route | None, str | None]],
                ) -> RunReport:
        """Run `start` until a terminal route, then grade, classify and report."""
        outcome = RunOutcome.GENUINE_FAILURE   # placeholder that `error` overrides
        halt_reason = error = None
        try:
            self._checkpoint()
            for role, actor in _ACTORS.items():
                self._refs[role] = actor.start(self._llm)
            with temporary_workspace(self.task) as ws:
                try:
                    route, halt_reason = start(ws)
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
            tests=self.tests, holdout=self.holdout, usage=self.usage,
            message_log=self.log.records, halt_reason=halt_reason, error=error,
            resumes=self.resumes, role_settings=self.cfg.role_settings())

    def _stop_actors(self) -> None:
        stopping = [ref.stop(block=False) for ref in self._refs.values()]
        for future in stopping:
            try:
                future.get(timeout=1.0)
            except pykka.Timeout:
                pass    # still inside an LLM call; its daemon thread ends with that call

    # -- pipeline -----------------------------------------------------------

    def from_planning(self, ws: StagedWorkspace) -> tuple[Route | None, str | None]:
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
        self._checkpoint()
        return self._rounds(ws, spec, tests)

    def from_repair(self, ws: StagedWorkspace, changes: tuple[FileChange, ...],
                    feedback: RepairFeedback) -> tuple[Route | None, str | None]:
        """PATCH_CODE: a new Builder takes over the old changes for one more round."""
        self._refs["builder"].proxy().restore(changes).get(timeout=_FUTURE_GRACE_S)
        self._state("REPAIRING")
        self.patch = self._receive(self._send(
            "builder", "build", "build", self.spec, self.task.context, feedback, payload=feedback))
        return self._rounds(ws, self.spec, self.tests)

    def from_manual_fix(self, ws: StagedWorkspace,
                        patch: PatchArtifact) -> tuple[Route | None, str | None]:
        """WRITE_MANUAL_FIX: one round without the Builder. The cycle guard stops
        endless repairs, so it doesn't apply to a person's single attempt."""
        self.patch = patch
        self._note("manual_fix", _describe(patch), payload=patch.to_dict())
        runner = PytestSandboxRunner(self.cfg, test_path=self.tests.test_path)
        route, reason, _ = self._round(ws, runner, self.spec, self.tests, check_cycle=False)
        return route, reason

    def _rounds(self, ws: StagedWorkspace, spec: StructuredSpec,
                tests: TestSuiteArtifact) -> tuple[Route | None, str | None]:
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
               tests: TestSuiteArtifact, *, check_cycle: bool = True,
               ) -> tuple[Route | None, str | None, RepairFeedback | None]:
        """Guard, hash, test, check and route the current patch."""
        n = self.round_num
        self._state("HASHING")
        digest = ast_sha256(self.patch.changes, ws)
        patch = self.patch = replace(self.patch, ast_sha256=digest)
        violations = self.policy.patch_violations(patch.changes, ws)
        self.patch_rejected = bool(violations)
        if violations:
            return self._reject(digest, violations)
        if self.policy.is_ast_cycle(digest) and check_cycle:
            self._record(digest, None, None, None)
            return None, f"round {n} repeated an earlier patch", None

        self._state("SANDBOX")
        run = runner.execute(ws, patch, tests.test_code, self.cfg.sandbox_timeout_s)
        self._note("sandbox", _describe(run), payload=run.to_dict(), sender="sandbox",
                   status="pass" if tests_passed(run) else "fail", duration_s=run.duration_s)

        self._state("CHECKING")
        bundle = VerificationBundle(spec=spec, patch=patch, tests=tests, run=run,
                                    builder_rationale=patch.rationale,
                                    tester_rationale=tests.rationale,
                                    raw_spec=self.task.spec_text, context=self.task.context)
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
                names = set_aside_tests(run, verdict)
                if not names:
                    return route, None, None
                reason = (f"{len(names)} failing test(s) set aside as contradicting the spec "
                          f"({', '.join(names)}): {verdict.reason}")
                self._state("TESTS_SET_ASIDE", reason)
                return route, reason, None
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
        result = HoldoutGrader(self.cfg).grade(ws, self.patch, self.task.holdout_tests)
        self._note("holdout", _describe(result.run), sender="grader",
                   status="pass" if result.passed else "fail", duration_s=result.run.duration_s)
        return result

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
        self._checkpoint()


def _feedback(run: TestRunResult, verdict: CheckerVerdict, next_round: int) -> RepairFeedback:
    trace = None
    if not run.green:
        trace = run.trimmed_traceback
    elif not tests_passed(run):
        trace = f"pytest exited with 0 but no test passed.\n{run.trimmed_traceback}"
    reason = verdict.reason if verdict.target is VerdictTarget.CODE else None
    return RepairFeedback(next_round=next_round, trimmed_traceback=trace, checker_reason=reason)


def _resume_feedback(state: RunState, note: str, next_round: int) -> RepairFeedback:
    """The last failure, the reason the run stopped and the person's note. Never
    says that a holdout exists or failed."""
    trace, reasons = None, []
    last = next((r for r in reversed(state.rounds) if r.run is not None), None)
    if last is not None:
        if not tests_passed(last.run):
            trace = last.run.trimmed_traceback
        if last.verdict is not None and last.verdict.verdict is Verdict.FAIL:
            reasons.append(last.verdict.reason)
    if state.rounds and state.rounds[-1].run is None and state.halt_reason and state.error is None:
        reasons.append(f"The last patch was not run: {state.halt_reason}. Try a different approach.")
    if trace is None and not reasons:
        reasons.append("A person asked for another round. Check every requirement and edge case again.")
    if note.strip():
        reasons.append(f"Note from a person: {note.strip()}")
    return RepairFeedback(next_round=next_round, trimmed_traceback=trace,
                          checker_reason="\n".join(reasons) or None)


def _read_text(path: Path, *, required: bool = False) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    except (OSError, UnicodeDecodeError) as exc:
        raise ResumeError(f"cannot read {path}: {exc}") from None
    if required and not text.strip():
        raise ResumeError(f"{path} is missing or empty")
    return text


def _load_holdout(state: RunState, given: str | None) -> str | None:
    """The holdout tests of the original run. Without them a wrong result could
    come out as VERIFIED, so a missing or changed holdout is an error."""
    if state.holdout_sha256 is None:
        if given is not None:
            raise ResumeError("the original run had no holdout tests, so the resume can't use any")
        return None
    if given is None and state.holdout_path is not None:
        given = _read_text(Path(state.holdout_path))
    if not given:
        raise ResumeError("this run was graded with holdout tests that can't be found; "
                          "pass them again (--holdout PATH)")
    if sha256_text(given) != state.holdout_sha256:
        raise ResumeError("the holdout tests have changed since the original run")
    return given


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
