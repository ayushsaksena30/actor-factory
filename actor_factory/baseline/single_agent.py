"""SingleAgentBaseline: one model writes the code and its own tests, then repairs (LLD §4.2).

Matched with Actor Factory: the same `TaskInput` (so the same model, effort,
per-call timeout, token and wall-clock budget, round cap and input files), the
same sandbox, the same patch guard (paths, pytest configuration), the same
`HoldoutGrader` and the same `classify_outcome`. What it lacks is the point of
the comparison: no Planner, no separate Tester, no Logic Checker, no frozen
tests and no cycle guard. Repeated patches are only counted, into
`RunReport.oscillations_observed`. It uses the run's default model and effort,
not the per-role overrides.

Two modes:
- single pass (the default): one call; its own tests and the holdout run once.
- repair loop (`single_pass=False`): up to `max_rounds` rounds (default: the
  task's `RunConfig.max_rounds`, as in the LLD), each fed the previous failure.

The holdout tests are only ever passed to the grader, never to the model.
"""

import json
import re
import secrets
import time
import traceback
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from actor_factory.actors import ClaudeCodeCLIClient, LLMClient
from actor_factory.actors.base import (
    STRING, STRINGS, RoleOutputError, object_schema, render_context,
)
from actor_factory.grading import HoldoutGrader, classify_outcome, tests_passed
from actor_factory.report import ReportExporter
from actor_factory.sandbox import DEFAULT_TEST_PATH, PytestSandboxRunner, temporary_workspace
from actor_factory.schemas import (
    FileChange, HoldoutResult, PatchArtifact, ResourceUsage, RoleSetting, RoundRecord, Route,
    RunOutcome, RunReport, StagedWorkspace, TaskInput, TestRunResult, TestSuiteArtifact,
)
from actor_factory.supervisor.guards import GuardrailPolicy, ast_sha256
from actor_factory.supervisor.log import MessageLog, Redactor, RunLogDir, redacted_json
from actor_factory.supervisor.routing import repair_or_stop

__all__ = ["ROLE", "SYSTEM_PROMPT", "SingleAgentBaseline"]

ROLE = "baseline"
SYSTEM_PROMPT = """\
You are a software engineer working alone. Write the code that satisfies the spec, and a pytest suite that checks it.

- If the task fixes existing files, make the smallest sensible change. Otherwise add the functionality.
- If an interface is given, implement it with exactly the given names and signatures.
- changes: every file you create or edit, with its full new content and a workspace-relative path.
- deleted_paths: files to delete. Usually empty.
- test_code: one complete pytest file. It is saved as tests/test_generated.py and run from the workspace root. Cover every requirement and edge case the spec states.
- Use only the standard library and modules in the existing files. Do not touch pytest configuration (conftest.py, pytest.ini, ...).
- If there is feedback, find the root cause. Fix the code, or the tests if they expect something the spec doesn't say. Never special-case test inputs.
- rationale: at most two sentences."""

_SCHEMA = object_schema(
    changes={"type": "array", "items": object_schema(path=STRING, new_content=STRING)},
    deleted_paths=STRINGS,
    test_code=STRING,
    rationale=STRING,
)


class SingleAgentBaseline:
    """`llm=None` uses the Claude Code CLI with each task's own config, exactly
    as `SupervisorController` does. Writes `report.json` and `report.html` to
    `<runs_dir>/<run_id>/` and the readable logs to `<logs_dir>/<timestamp>/`."""

    def __init__(self, llm: LLMClient | None = None, *, runs_dir: str | Path = "runs",
                 logs_dir: str | Path = "logs", single_pass: bool = True,
                 max_rounds: int | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if single_pass and max_rounds not in (None, 1):
            raise ValueError("single_pass allows exactly one round; use single_pass=False for more")
        if max_rounds is not None and max_rounds < 1:
            raise ValueError("max_rounds must be at least 1")
        self.single_pass = single_pass
        self.max_rounds = 1 if single_pass else max_rounds
        self._llm = llm
        self._runs_dir = Path(runs_dir)
        self._logs_dir = Path(logs_dir)
        self._clock = clock
        self.last_logs_dir: Path | None = None
        self.last_report_path: Path | None = None

    def run_task(self, task: TaskInput) -> RunReport:
        """Never raises for a failed run: an LLM or sandbox error is returned in
        `RunReport.error`, and such a run must be repeated, not scored."""
        cfg = task.config
        rounds = self.max_rounds or cfg.max_rounds
        mode = "single pass" if self.single_pass else f"repair loop, up to {rounds} rounds"
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", task.task_id)[:40]
        run_id = f"{safe}-baseline-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        run_dir = self._runs_dir / run_id
        redact = Redactor(task.holdout_tests)
        logs = RunLogDir.create(self._logs_dir, redact=redact, previews=cfg.log_previews, header={
            "run_id": run_id, "task_id": task.task_id, "system": "single_agent_baseline",
            "model": cfg.model_id, "effort": cfg.effort, "mode": mode, "max_rounds": rounds,
            "holdout": "yes (content never logged)" if task.holdout_tests else "no",
            "runs_dir": run_dir}, settings=[RoleSetting(ROLE, *cfg.for_role(ROLE))])
        self.last_logs_dir = logs.path
        loop_cfg = replace(cfg, max_rounds=rounds)     # only the round cap differs from the task's config
        run = _BaselineRun(run_id, task, self._llm or ClaudeCodeCLIClient(cfg),
                           MessageLog(run_dir, mirror=logs), GuardrailPolicy(loop_cfg, clock=self._clock))
        report = run.execute()
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "report.json").write_text(redacted_json(report), encoding="utf-8")
        path = run_dir / "report.html"
        path.write_text(ReportExporter(redact).render_html(report, None), encoding="utf-8")
        self.last_report_path = path
        logs.finish(report, runs_dir=run_dir)
        return report


class _BaselineRun:
    def __init__(self, run_id: str, task: TaskInput, llm: LLMClient, log: MessageLog,
                 policy: GuardrailPolicy) -> None:
        self.run_id, self.task, self.llm, self.log, self.policy = run_id, task, llm, log, policy
        self.cfg = task.config
        self.changes: dict[str, str | None] = {}
        self.test_code = ""
        self.rationale = ""
        self.patch: PatchArtifact | None = None
        self.patch_rejected = False
        self.rounds: list[RoundRecord] = []
        self.hashes: list[str] = []

    def execute(self) -> RunReport:
        outcome, route, halt_reason, error, holdout = RunOutcome.GENUINE_FAILURE, None, None, None, None
        try:
            with temporary_workspace(self.task) as ws:
                route, halt_reason = self._rounds(ws)
                holdout = self._grade(ws)
            outcome = classify_outcome(route, holdout)
        except Exception as exc:               # any LLM/infra failure ends this run only
            error = f"{type(exc).__name__}: {exc}"
            halt_reason = "LLM or infrastructure error"
            self.log.append("baseline", "baseline", "error", len(self.rounds), error,
                            traceback.format_exception(exc), status="error")
        tests = (TestSuiteArtifact(DEFAULT_TEST_PATH, self.test_code, self.rationale)
                 if self.test_code else None)
        return RunReport(
            run_id=self.run_id, task_id=self.task.task_id, system="single_agent_baseline",
            outcome=outcome, spec=None, rounds=tuple(self.rounds), final_patch=self.patch,
            tests=tests, holdout=holdout, usage=self.policy.usage, message_log=self.log.records,
            halt_reason=halt_reason, error=error,
            oscillations_observed=len(self.hashes) - len(set(self.hashes)),
            role_settings=(RoleSetting(ROLE, *self.cfg.for_role(ROLE)),))

    def _rounds(self, ws: StagedWorkspace) -> tuple[Route, str | None]:
        runner = PytestSandboxRunner(self.cfg)
        feedback: str | None = None
        n = 1
        while True:
            if not self.policy.within_budget(self.policy.usage):
                return Route.HALT_BUDGET, f"budget exhausted before round {n}"
            self._ask(n, feedback)
            digest = ast_sha256(self.patch.changes, ws)
            self.hashes.append(digest)
            violations = self.policy.patch_violations(self.patch.changes, ws)
            self.patch_rejected = bool(violations)
            run = None
            if violations:
                for path in violations:            # later patches leave them out
                    self.changes.pop(path, None)
                feedback = "Patch rejected. " + "; ".join(f"{p!r}: {why}" for p, why in violations.items())
                self.log.append("supervisor", "baseline", "rejected", n, feedback, status="fail")
            else:
                run = runner.execute(ws, self.patch, self.test_code, self.cfg.sandbox_timeout_s)
                self.log.append("sandbox", "baseline", "sandbox", n, _describe(run), run.to_dict(),
                                status="pass" if tests_passed(run) else "fail",
                                duration_s=run.duration_s)
                feedback = f"<test_failure>\n{run.trimmed_traceback}\n</test_failure>"
            route = (Route.TO_GRADER if run is not None and tests_passed(run)
                     else repair_or_stop(n + 1, self.policy.usage, self.policy))
            self.rounds.append(RoundRecord(n, digest, run, None, route))
            match route:
                case Route.TO_GRADER:
                    return route, None
                case Route.GRADE_AT_CAP:
                    return route, f"not passing after {n} round{'s' * (n != 1)}"
                case Route.HALT_BUDGET:
                    return route, f"budget exhausted after round {n}"
            n += 1

    def _ask(self, n: int, feedback: str | None) -> None:
        user = _prompt(self.task)
        if feedback is not None:
            user += (f"\n\n<your_previous_changes>\n{_render(self.changes)}\n</your_previous_changes>"
                     f"\n\n<your_previous_tests>\n{self.test_code}\n</your_previous_tests>"
                     f"\n\n<feedback>\n{feedback}\n</feedback>")
        self.log.append("supervisor", "baseline", "build_request", n, "baseline.complete()",
                        status="sent")
        resp = self.llm.complete(SYSTEM_PROMPT, user, role=ROLE, schema=_SCHEMA)
        usage = ResourceUsage(input_tokens=resp.input_tokens or 0,
                              output_tokens=resp.output_tokens or 0,
                              llm_calls=1, wall_clock_s=resp.duration_s)
        self.policy.add_usage(usage)
        data = _decode(resp.text)
        self.changes |= {c["path"]: c["new_content"] for c in data["changes"]}
        self.changes |= dict.fromkeys(data["deleted_paths"])
        self.test_code, self.rationale = data["test_code"], data["rationale"]
        self.patch = PatchArtifact(n, tuple(FileChange(p, c) for p, c in self.changes.items()),
                                   self.rationale, "")
        self.log.append("baseline", "supervisor", "build", n,
                        f"{len(self.changes)} file(s) changed, {len(self.test_code.splitlines())} test lines "
                        f"[{usage.total_tokens} tokens, {usage.wall_clock_s:.1f}s]",
                        data, status="ok", tokens=usage.total_tokens, duration_s=usage.wall_clock_s)

    def _grade(self, ws: StagedWorkspace) -> HoldoutResult | None:
        """The same rule as Actor Factory: a rejected final patch is not run."""
        if self.task.holdout_tests is None or self.patch is None or self.patch_rejected:
            return None
        result = HoldoutGrader(self.cfg).grade(ws, self.patch, self.task.holdout_tests)
        self.log.append("grader", "supervisor", "holdout", len(self.rounds), _describe(result.run),
                        status="pass" if result.passed else "fail", duration_s=result.run.duration_s)
        return result


def _prompt(task: TaskInput) -> str:
    """Exactly what a person gave: spec, existing files and interface. Never the holdout."""
    user = (f"<spec>\n{task.spec_text}\n</spec>\n\n"
            f"<existing_files>\n{render_context(task.context)}\n</existing_files>")
    if task.interface_code:
        user += f"\n\n<interface>\n{task.interface_code}\n</interface>"
    return user


def _decode(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
        changes = [(c["path"], c["new_content"]) for c in data["changes"]]
        ok = (all(isinstance(p, str) and isinstance(c, str) for p, c in changes)
              and all(isinstance(p, str) for p in data["deleted_paths"])
              and isinstance(data["test_code"], str) and isinstance(data["rationale"], str))
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise RoleOutputError(f"{ROLE}: invalid reply: {exc!r}") from None
    if not ok:
        raise RoleOutputError(f"{ROLE}: invalid reply: wrong field types")
    return data


def _render(changes: dict[str, str | None]) -> str:
    return "\n".join(f'<deleted path="{p}"/>' if c is None else f'<file path="{p}">\n{c}\n</file>'
                     for p, c in changes.items())


def _describe(run: TestRunResult) -> str:
    return (f"{run.passed} passed, {run.failed} failed, {run.errors} errors"
            f"{', timed out' if run.timed_out else ''}")
