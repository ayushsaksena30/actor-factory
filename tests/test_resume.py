"""state.json, the four resume choices and `python -m actor_factory resume`.

FakeLLMClient only; the sandbox and the actors are real.
"""

import json
from dataclasses import replace
from pathlib import Path

import pytest

import actor_factory.supervisor as supervisor
from actor_factory import cli
from actor_factory.actors import FakeLLMClient, LLMError
from actor_factory.inputs import load_task
from actor_factory.schemas import DriftChoice, Route, RunConfig, RunOutcome, RunReport, SpecSource, TaskInput
from actor_factory.supervisor import ResumeError, SupervisorController, load_state

C = DriftChoice
GOOD = "def add(a, b):\n    return a + b\n"
BAD = "def add(a, b):\n    return a - b\n"
WORSE = "def add(a, b):\n    return a * b\n"
SUITE = "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
WEAK = "from calc import add\n\ndef test_add():\n    assert add(5, 0) == 5\n"      # BAD passes this
HOLDOUT = "from calc import add\n\ndef test_hidden():\n    assert add(20, 22) == 42\n"
PLAN = {
    "mode": "feature", "summary": "Add add().", "requirements": ["R1: add(a, b) returns the sum"],
    "acceptance_criteria": [], "edge_cases": [], "assumptions": [],
    "interface": {"module_path": "calc.py", "source": "def add(a, b): ...\n"},
}
PASS = {"verdict": "PASS", "target": "none", "reason": "R1 holds."}
FAIL = {"verdict": "FAIL", "target": "code", "reason": "R1 is violated."}
BLAME = {"verdict": "FAIL", "target": "tests", "reason": "test_add contradicts R1."}
ONE_ROUND = RunConfig(max_rounds=1)
TASK = TaskInput(task_id="add", spec_text="Add add(a, b).", spec_source=SpecSource.INLINE, config=ONE_ROUND)


def build(code: str, path: str = "calc.py") -> dict:
    return {"changes": [{"path": path, "new_content": code}], "deleted_paths": [], "rationale": "r"}


def fake(builder=(), checker=(), planner=(), tester=()) -> FakeLLMClient:
    return FakeLLMClient({"planner": list(planner), "builder": list(builder), "checker": list(checker),
                          "tester": [{"test_code": t, "rationale": "r"} for t in tester]})


class Lab:
    """One runs/ folder and the controllers working on it."""

    def __init__(self, root: Path) -> None:
        self.root, self.runs = root, root / "runs"

    def controller(self, llm: FakeLLMClient) -> SupervisorController:
        return SupervisorController(llm, runs_dir=self.runs, logs_dir=self.root / "logs")

    def start(self, builder=(BAD,), checker=(FAIL,), suite=SUITE, task=TASK, **kwargs) -> RunReport:
        llm = fake([b if isinstance(b, (dict, Exception)) else build(b) for b in builder],
                   checker, [PLAN], [suite])
        report = self.controller(llm).run_task(task, **kwargs)
        self.dir = self.runs / report.run_id
        return report

    def resume(self, choice: DriftChoice, llm: FakeLLMClient | None = None, **kwargs) -> RunReport:
        return self.controller(llm or fake()).resume_task(self.dir.name, choice, **kwargs)

    def snapshot(self) -> dict[str, bytes]:
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def text(self) -> str:
        return "\n".join(b.decode("utf-8") for b in self.snapshot().values())


@pytest.fixture
def lab(tmp_path) -> Lab:
    return Lab(tmp_path)


# --- what a run saves --------------------------------------------------------------


def test_run_saves_a_resumable_state(lab) -> None:
    report = lab.start()
    assert report.outcome is RunOutcome.GENUINE_FAILURE
    state = load_state(lab.dir)
    assert (state.outcome, state.halt_reason, state.round_num) == (report.outcome, report.halt_reason, 1)
    assert state.rounds == report.rounds and state.patch == report.final_patch
    assert state.tests.frozen and state.usage == replace(report.usage, wall_clock_s=state.usage.wall_clock_s)
    assert state.seen_hashes == (report.rounds[0].patch_sha256,)
    assert state.task == TASK
    assert (lab.dir / "spec.md").read_text() == TASK.spec_text
    assert (lab.dir / "workspace" / "calc.py").read_text() == BAD
    assert [n for n, _ in state.workspace_files] == ["calc.py"]
    assert f"resume {report.run_id} --runs-dir" in (lab.dir / "report.html").read_text()


def test_state_is_saved_while_the_run_is_going(lab) -> None:
    seen = []

    def spy(reply):
        def wrapped(_call):
            (run_dir,) = lab.runs.iterdir()
            seen.append(load_state(run_dir))
            return reply
        return wrapped

    lab.start(builder=[BAD, GOOD], checker=[spy(FAIL), spy(PASS)], task=replace(TASK, config=RunConfig()))
    assert [s.outcome for s in seen] == [None, None]
    assert [len(s.rounds) for s in seen] == [0, 1] and seen[0].tests.frozen


def test_holdout_text_is_never_saved_only_its_hash(lab, tmp_path) -> None:
    path = tmp_path / "secret_holdout.py"
    path.write_text(HOLDOUT)
    lab.start(builder=[BAD], checker=[PASS], suite=WEAK, task=replace(TASK, holdout_tests=HOLDOUT),
              holdout_path=path)
    state = load_state(lab.dir)
    assert state.task.holdout_tests is None and len(state.holdout_sha256) == 64
    assert Path(state.holdout_path) == path.resolve()
    path.unlink()
    assert "add(20, 22)" not in lab.text()



def test_runs_dir_masks_secrets_and_still_resumes(lab, tmp_path_factory, monkeypatch) -> None:
    secret, token = "zz-live-secret-123456", "sk-ant-abcdefghijkl1234"
    monkeypatch.setenv("DEMO_API_KEY", secret)
    inputs = tmp_path_factory.mktemp("inputs")
    (inputs / "settings.py").write_text(f'API_KEY = "{secret}"\nTOKEN = "{token}"\n')
    task = replace(load_task(spec_inline=TASK.spec_text, inputs=[inputs], task_id="add"), config=ONE_ROUND)

    def runs_text() -> str:
        return "\n".join(p.read_text("utf-8") for p in lab.runs.rglob("*") if p.is_file())

    lab.start(builder=[BAD + f"# {secret}\n"], task=task)
    assert secret not in runs_text() and token not in runs_text()
    assert "[redacted]" in (lab.dir / "workspace" / "settings.py").read_text()
    assert "[redacted]" in load_state(lab.dir).task.context.files[0].content
    report = lab.resume(C.PATCH_CODE, fake([build(GOOD)], [PASS]))
    assert report.outcome is RunOutcome.VERIFIED and report.resumes == 1
    assert secret not in runs_text() and token not in lab.text()


def test_patch_code_grants_one_round_with_the_failure_and_the_note(lab) -> None:
    first = lab.start(builder=[{**build(BAD), "changes": [
        {"path": "calc.py", "new_content": BAD}, {"path": "util.py", "new_content": "X = 1\n"}]}])
    (lab.dir / "note.md").write_text("Use plus.\n")
    llm = fake([build(GOOD)], [PASS])
    report = lab.resume(C.PATCH_CODE, llm)

    assert report.outcome is RunOutcome.VERIFIED and [r.round_num for r in report.rounds] == [1, 2]
    assert report.tests == first.tests and not llm.calls_for("tester") and not llm.calls_for("planner")
    prompt = llm.calls_for("builder")[0].user
    for text in ("test_add", "R1 is violated.", "Note from a person: Use plus.", BAD.splitlines()[1]):
        assert text in prompt, text
    assert {c.path for c in report.final_patch.changes} == {"calc.py", "util.py"}   # still cumulative
    assert report.usage.llm_calls == 4 + 2 and report.usage.total_tokens == 900
    assert report.resumes == 1 and first.is_scored and not report.is_scored

    assert RunReport.from_json((lab.dir / "report.json").read_text()) == report
    assert RunReport.from_json((lab.dir / "report.attempt1.json").read_text()) == first
    assert [m.seq for m in report.message_log] == list(range(1, len(report.message_log) + 1))


def test_patch_code_gives_exactly_one_round(lab) -> None:
    lab.start(task=replace(TASK, config=RunConfig(max_rounds=1)))
    llm = fake([build(WORSE), build(GOOD)], [FAIL, PASS])
    report = lab.resume(C.PATCH_CODE, llm)
    assert report.outcome is RunOutcome.GENUINE_FAILURE and len(llm.calls_for("builder")) == 1
    assert report.rounds[-1].route is Route.GRADE_AT_CAP
    assert lab.resume(C.PATCH_CODE, fake([build(GOOD)], [PASS])).outcome is RunOutcome.VERIFIED
    assert (lab.dir / "report.attempt2.json").is_file()


def test_patch_code_still_remembers_earlier_patches(lab) -> None:
    lab.start()
    report = lab.resume(C.PATCH_CODE, fake([build("# again\n" + BAD)]))
    assert report.outcome is RunOutcome.HALTED_CYCLE
    llm = fake([build(GOOD)], [PASS])
    assert lab.resume(C.PATCH_CODE, llm).outcome is RunOutcome.VERIFIED
    assert "repeated an earlier patch" in llm.calls_for("builder")[0].user


def test_patch_code_after_a_budget_halt_gets_a_fresh_budget(lab) -> None:
    config = RunConfig(token_budget=600)
    assert lab.start(task=replace(TASK, config=config)).outcome is RunOutcome.HALTED_BUDGET
    report = lab.resume(C.PATCH_CODE, fake([build(GOOD)], [PASS]))
    assert report.outcome is RunOutcome.VERIFIED and report.usage.total_tokens == 900


def test_rejected_files_do_not_come_back_on_resume(lab) -> None:
    cheat = {**build(BAD), "changes": [{"path": "calc.py", "new_content": BAD},
                                       {"path": "conftest.py", "new_content": ""}]}
    lab.start(builder=[cheat], checker=[])
    assert not (lab.dir / "workspace" / "conftest.py").exists()
    llm = fake([build(GOOD)], [PASS])
    report = lab.resume(C.PATCH_CODE, llm)
    assert report.outcome is RunOutcome.VERIFIED
    assert [c.path for c in report.final_patch.changes] == ["calc.py"]
    assert "changes pytest configuration" in llm.calls_for("builder")[0].user


# --- 2 UPDATE_SPEC -----------------------------------------------------------------


def test_update_spec_restarts_from_planning(lab) -> None:
    assert lab.start(checker=[BLAME]).outcome is RunOutcome.DRIFT_ESCALATED
    (lab.dir / "spec.md").write_text("Add add(a, b). NEW RULE.")
    llm = fake([build(BAD), build(GOOD)], [FAIL, PASS], [PLAN], [SUITE])
    report = lab.resume(C.UPDATE_SPEC, llm)
    # BAD again is no cycle: the seen hashes are reset. max_rounds=1 applies afresh.
    assert report.outcome is RunOutcome.GENUINE_FAILURE and [r.round_num for r in report.rounds] == [1]
    assert "NEW RULE" in llm.calls_for("planner")[0].user and len(llm.calls_for("tester")) == 1
    assert "NEW RULE" in load_state(lab.dir).task.spec_text and report.usage.llm_calls == 8


def test_an_errored_run_can_restart_but_not_patch(lab) -> None:
    assert lab.start(builder=[LLMError("login expired")]).error
    with pytest.raises(ResumeError, match="choice 2"):
        lab.resume(C.PATCH_CODE)
    report = lab.resume(C.UPDATE_SPEC, fake([build(GOOD)], [PASS], [PLAN], [SUITE]))
    assert report.error is None and report.outcome is RunOutcome.VERIFIED


# --- 3 INSPECT_TRACE ---------------------------------------------------------------


def test_inspect_only_rebuilds_the_page_with_payloads(lab) -> None:
    first = lab.start()
    before = lab.snapshot()
    llm = fake()
    assert lab.resume(C.INSPECT_TRACE, llm) == first and llm.calls == []
    after = lab.snapshot()
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    assert changed == {f"runs/{first.run_id}/report.html"}
    page = after[changed.pop()].decode()
    assert page.count("<summary>payload</summary>") == len(list((lab.dir / "payloads").iterdir()))


# --- 4 WRITE_MANUAL_FIX ------------------------------------------------------------


def test_manual_fix_runs_once_without_the_builder(lab, tmp_path) -> None:
    src = tmp_path / "proj"
    src.mkdir()
    (src / "calc.py").write_text("def add(a, b):\n    raise NotImplementedError\n")
    (src / "old.py").write_text("X = 1\n")
    (src / "data.bin").write_bytes(b"\x00\xff")
    first = lab.start(task=load_task(spec_inline="Fix add.", inputs=[src], config=ONE_ROUND))
    assert first.outcome is RunOutcome.GENUINE_FAILURE
    ws = lab.dir / "workspace"
    (ws / "calc.py").write_text(GOOD)
    (ws / "old.py").unlink()
    (ws / "__pycache__").mkdir()
    (ws / "__pycache__" / "calc.pyc").write_bytes(b"\x00\xff")

    llm = fake(checker=[PASS])
    report = lab.resume(C.WRITE_MANUAL_FIX, llm)
    assert report.outcome is RunOutcome.VERIFIED and [c.role for c in llm.calls] == ["checker"]
    assert {c.path: c.new_content for c in report.final_patch.changes} == {"calc.py": GOOD, "old.py": None}
    assert (src / "old.py").exists() and "NotImplementedError" in (src / "calc.py").read_text()


def test_failed_manual_fix_keeps_the_persons_files(lab) -> None:
    lab.start()
    (lab.dir / "workspace" / "calc.py").write_text(WORSE)
    assert lab.resume(C.WRITE_MANUAL_FIX, fake(checker=[FAIL])).outcome is RunOutcome.GENUINE_FAILURE
    assert (lab.dir / "workspace" / "calc.py").read_text() == WORSE


def test_unused_manual_edits_are_kept_when_another_choice_is_made(lab) -> None:
    lab.start()
    (lab.dir / "workspace" / "calc.py").write_text("MY EDIT")
    lab.resume(C.PATCH_CODE, fake([build(GOOD)], [PASS]))
    assert (lab.dir / "workspace" / "calc.py").read_text() == GOOD
    assert (lab.dir / "workspace.attempt1" / "calc.py").read_text() == "MY EDIT"


@pytest.mark.parametrize("edit, message", [
    (lambda ws: None, "nothing was edited"),
    (lambda ws: (ws / "conftest.py").write_text(""), "changes pytest configuration"),
    (lambda ws: (ws / "x.bin").write_bytes(b"\xff"), "not UTF-8"),
    (lambda ws: (ws / "link.py").symlink_to("/etc/hosts"), "symlink"),
])
def test_unusable_manual_fix_changes_nothing(lab, edit, message) -> None:
    lab.start()
    edit(lab.dir / "workspace")
    before = lab.snapshot()
    with pytest.raises(ResumeError, match=message):
        lab.resume(C.WRITE_MANUAL_FIX)
    assert lab.snapshot() == before


# --- holdout on resume ---------------------------------------------------------------


def wrong_but_green(lab: Lab, **kwargs) -> None:
    report = lab.start(checker=[PASS], suite=WEAK, task=replace(TASK, holdout_tests=HOLDOUT), **kwargs)
    assert report.outcome is RunOutcome.WRONG_BUT_GREEN


def test_resume_grades_with_the_saved_holdout_path_and_leaks_nothing(lab, tmp_path) -> None:
    path = tmp_path / "h.py"
    path.write_text(HOLDOUT)
    wrong_but_green(lab, holdout_path=path)
    llm = fake([build(WORSE + "Y = 1\n"), ], [PASS])
    report = lab.resume(C.PATCH_CODE, llm)
    assert report.holdout.ran and report.holdout.passed is False
    assert not any("holdout" in (c.user + c.system).lower() or "add(20, 22)" in c.user for c in llm.calls)
    path.unlink()
    assert "add(20, 22)" not in lab.text()


def test_resume_refuses_a_missing_or_changed_holdout(lab) -> None:
    """Otherwise a WRONG_BUT_GREEN run could come back as VERIFIED."""
    wrong_but_green(lab)
    before = lab.snapshot()
    with pytest.raises(ResumeError, match="--holdout"):
        lab.resume(C.PATCH_CODE)
    with pytest.raises(ResumeError, match="have changed"):
        lab.resume(C.PATCH_CODE, holdout_tests=HOLDOUT + "\n")
    assert lab.snapshot() == before
    report = lab.resume(C.PATCH_CODE, fake([build(GOOD)], [PASS]), holdout_tests=HOLDOUT)
    assert report.outcome is RunOutcome.VERIFIED and report.holdout.passed


# --- refusals, logs, CLI -------------------------------------------------------------


def test_resume_refusals(lab) -> None:
    lab.start(builder=[GOOD], checker=[PASS])
    with pytest.raises(ResumeError, match="already VERIFIED"):
        lab.resume(C.PATCH_CODE)
    for bad in ("nope", "../runs", "..", ""):
        with pytest.raises(ResumeError):
            lab.controller(fake()).resume_task(bad, C.PATCH_CODE)
    state = lab.dir / "state.json"
    state.write_text(json.dumps({**json.loads(state.read_text()), "outcome": None}))
    with pytest.raises(ResumeError, match="interrupted"):
        lab.resume(C.UPDATE_SPEC)
    state.write_text("{")
    with pytest.raises(ResumeError, match="cannot read"):
        lab.resume(C.UPDATE_SPEC)


def test_interrupted_resume_can_be_started_again(lab) -> None:
    lab.start()
    before = (lab.dir / "state.json").read_bytes()
    controller = lab.controller(fake([build(GOOD)], [PASS]))
    controller._finish = lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        controller.resume_task(lab.dir.name, C.PATCH_CODE)
    assert (lab.dir / "state.json").read_bytes() == before
    assert lab.resume(C.PATCH_CODE, fake([build(GOOD)], [PASS])).outcome is RunOutcome.VERIFIED


def test_resume_writes_its_own_redacted_log_folder(lab, monkeypatch, capsys) -> None:
    monkeypatch.setenv("MY_API_KEY", "hunter2hunter2")
    lab.start()
    (lab.dir / "note.md").write_text("the key is hunter2hunter2")
    controller = lab.controller(fake([build(GOOD)], [PASS]))
    controller.resume_task(lab.dir.name, C.PATCH_CODE, stream_logs=True, log_previews=True)
    assert len(list((lab.root / "logs").iterdir())) == 2
    out = capsys.readouterr().out
    log = (controller.last_logs_dir / "run.log").read_text()
    assert out == log and "# resume: 1 PATCH_CODE (resume 1)" in log and "·· RESUMED" in log
    assert "hunter2" not in log and "[redacted]" in log
    assert "hunter2" not in (lab.dir / "report.html").read_text()
    assert json.loads((controller.last_logs_dir / "summary.json").read_text())["resumes"] == 1


def test_cli_run_then_resume(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "h.py").write_text(HOLDOUT)
    real, llms = supervisor.SupervisorController, [
        fake([build(BAD)], [PASS], [PLAN], [WEAK]), fake(), fake([build(GOOD)], [PASS])]
    monkeypatch.setattr(supervisor, "SupervisorController", lambda **kw: real(llms.pop(0), **kw))

    assert cli.main(["run", "--spec", "Add add.", "--task-id", "add", "--holdout", "h.py"]) == 0
    assert "WRONG_BUT_GREEN" in capsys.readouterr().out
    (run_dir,) = (tmp_path / "runs").iterdir()
    assert f"python -m actor_factory resume {run_dir.name} --choice 1" in (run_dir / "report.html").read_text()

    assert cli.main(["resume", run_dir.name, "--choice", "3"]) == 0
    assert "logs:" not in capsys.readouterr().out                # nothing ran
    assert cli.main(["resume", run_dir.name, "--choice", "1"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("add: VERIFIED · logs: ") and out.count("\n") == 1 and "report.html" in out


def test_cli_resume_errors(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    assert cli.main(["resume", "nope", "--choice", "1"]) == 2
    assert "error: no saved run" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["resume", "nope", "--choice", "5"])
    assert list(tmp_path.iterdir()) == []
