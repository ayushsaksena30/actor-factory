"""Always-on ./logs/<timestamp>/ files and the opt-in terminal stream.

FakeLLMClient only; no CLI or API calls.
"""

import io
import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from actor_factory import cli
from actor_factory.actors import FakeLLMClient, LLMError
from actor_factory.schemas import RunConfig, RunOutcome, SpecSource, TaskInput
from actor_factory.supervisor import SupervisorController
from actor_factory.supervisor.log import (
    ROLE_COLORS,
    ROLES,
    Redactor,
    stream_supports_color,
)

SECRET = "sk-ant-api03-very-secret-value-123456"
GOOD = "def add(a, b):\n    return a + b\n"
BAD = "def add(a, b):\n    return a - b\n"
SUITE = "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
HOLDOUT = "from calc import add\n\ndef test_hidden():\n    assert add(20, 22) == 42  # HOLDOUT_MARK\n"
PLAN = {
    "mode": "feature", "summary": "Add add().", "requirements": ["R1: add(a, b) returns the sum"],
    "acceptance_criteria": ["add(1, 2) == 3"], "edge_cases": [], "assumptions": [],
    "interface": {"module_path": "calc.py", "source": "def add(a, b): ...\n"},
}
TESTS = {"test_code": SUITE, "rationale": "Covers R1."}
PASS = {"verdict": "PASS", "target": "none", "reason": "R1 holds."}
FAIL_CODE = {"verdict": "FAIL", "target": "code", "reason": "R1 is violated."}
LINE = re.compile(r"^\[\d\d:\d\d:\d\d\] \[R\d+\] \[[A-Z ]{11}\] (->|\|\||<-|··|!!|DONE) ")
STAMP = re.compile(r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(_\d+)?$")


def build(code: str, rationale: str = "r") -> dict:
    return {"changes": [{"path": "calc.py", "new_content": code}], "deleted_paths": [],
            "rationale": rationale}


def fake(**overrides) -> FakeLLMClient:
    """Fails round 1, repairs in round 2. The repair's rationale quotes a secret."""
    return FakeLLMClient({"planner": [PLAN], "tester": [TESTS], "checker": [FAIL_CODE, PASS],
                          "builder": [build(BAD), build(GOOD, f"fixed; key was {SECRET}")],
                          **overrides})


def task(**config) -> TaskInput:
    return TaskInput(task_id="add", spec_text="Add add(a, b).", spec_source=SpecSource.INLINE,
                     holdout_tests=HOLDOUT, config=RunConfig(**config))


@pytest.fixture
def in_tmp(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    return tmp_path


def run(in_tmp: Path, llm: FakeLLMClient | None = None, **config):
    controller = SupervisorController(llm or fake(), runs_dir=in_tmp / "runs")
    report = controller.run_task(task(**config))
    return report, controller.last_logs_dir


def everything(log_dir: Path) -> str:
    return "\n".join(p.read_text("utf-8") for p in log_dir.rglob("*") if p.is_file())


def test_logs_are_written_to_cwd_and_nothing_is_printed_by_default(in_tmp, capsys) -> None:
    report, log_dir = run(in_tmp)
    assert report.outcome is RunOutcome.VERIFIED
    assert log_dir.parent == in_tmp.resolve() / "logs" and STAMP.match(log_dir.name)
    assert {p.relative_to(log_dir).as_posix() for p in log_dir.rglob("*") if p.is_file()} == {
        "run.log", "events.jsonl", "summary.json", *(f"agents/{r}.log" for r in ROLES)}
    out, err = capsys.readouterr()
    assert out == "" and err == ""

    text = (log_dir / "run.log").read_text("utf-8")
    assert "# holdout: yes (content never logged)" in text
    assert "──── Planning ────" in text and "──── Round 2 ────" in text
    assert re.search(r"\[SUPERVISOR \] DONE VERIFIED · 2 round\(s\) · 6 calls", text)
    assert "┆" not in text                                      # previews are opt-in


def test_runs_in_the_same_second_get_separate_directories(in_tmp) -> None:
    dirs = {run(in_tmp, fake())[1] for _ in range(3)}
    assert len(dirs) == 3 and all(STAMP.match(d.name) for d in dirs)


def test_stream_prints_fixed_width_role_lines(in_tmp, capsys) -> None:
    _, log_dir = run(in_tmp, stream_logs=True)
    out = capsys.readouterr().out
    lines = out.splitlines()
    body = [ln for ln in lines if not ln.startswith("─")]
    assert body and all(LINE.match(ln) for ln in body if not ln.startswith("#")), out
    assert any("[BUILDER    ] -> builder.build()" in ln for ln in lines)
    assert any("[TESTER     ] || tester.generate_tests()" in ln for ln in lines)  # concurrent
    assert any("[CHECKER    ] <- FAIL:code" in ln for ln in lines)
    assert any("[GRADER     ] <- pass" in ln for ln in lines)
    assert sum(ln.startswith("────") for ln in lines) == 3        # Planning, Round 1, Round 2
    assert re.search(r"\[SUPERVISOR \] DONE VERIFIED · 2 round\(s\) · 6 calls · 900 tokens · "
                     r"[\d.]+s$", lines[-1])
    assert "┆" not in out
    assert out == (log_dir / "run.log").read_text("utf-8")      # the stream is run.log


def test_previews_are_one_line_and_redacted(in_tmp, capsys) -> None:
    _, log_dir = run(in_tmp, stream_logs=True, log_previews=True)
    out = capsys.readouterr().out
    previews = [ln for ln in out.splitlines() if "┆" in ln]
    assert any("┆ prompt: spec: Add add(a, b)." in ln for ln in previews)
    assert any("┆ prompt: " in ln and "failure:" in ln and "finding: R1 is violated." in ln
               for ln in previews)                                    # repair request
    assert any("┆ reply: " in ln and "test_add" in ln for ln in previews)  # suite not over-redacted
    assert all(len(ln.split("┆ ", 1)[1]) <= 160 for ln in previews)
    assert any("[redacted]" in ln for ln in previews)                # the builder's secret

    for text in (out, everything(log_dir)):
        assert SECRET not in text and "HOLDOUT_MARK" not in text and "add(20, 22)" not in text


def test_previews_without_stream_only_go_to_run_log(in_tmp, capsys) -> None:
    _, log_dir = run(in_tmp, log_previews=True)
    assert capsys.readouterr().out == ""
    assert "┆ prompt:" in (log_dir / "run.log").read_text("utf-8")


def test_events_summary_and_agent_logs(in_tmp) -> None:
    report, log_dir = run(in_tmp)
    events = [json.loads(ln) for ln in (log_dir / "events.jsonl").read_text("utf-8").splitlines()]
    assert len(events) == len(report.message_log)
    assert all({"ts", "round", "actor", "kind", "status", "tokens", "duration_s", "summary"}
               <= e.keys() for e in events)
    replies = [e for e in events if e["actor"] == "builder" and e["status"] == "ok"]
    assert [e["round"] for e in replies] == [1, 2] and all(e["tokens"] == 150 for e in replies)
    assert {e["status"] for e in events if e["actor"] == "sandbox" and e["kind"] == "sandbox"} \
        == {"fail", "pass"}
    assert [e["status"] for e in events if e["actor"] == "grader"] == ["pass"]

    summary = json.loads((log_dir / "summary.json").read_text("utf-8"))
    assert summary["outcome"] == "VERIFIED" and summary["is_scored"] is True
    assert summary["rounds"] == 2 and summary["holdout"] == {"ran": True, "passed": True}
    actors = summary["actors"]
    assert {r: actors[r]["calls"] for r in ROLES} == {
        "supervisor": 0, "planner": 1, "builder": 2, "tester": 1, "checker": 2,
        "sandbox": 3, "grader": 1}                               # sandbox: 1 collection + 2 runs
    assert actors["builder"]["tokens"] == 300
    assert summary["usage"]["total_tokens"] == 6 * 150

    for role in ROLES:
        lines = (log_dir / "agents" / f"{role}.log").read_text("utf-8").splitlines()
        assert lines, role
        if role != "supervisor":
            assert all(f"[{role.upper():<11}]" in ln for ln in lines), role
    supervisor = (log_dir / "agents" / "supervisor.log").read_text("utf-8")
    assert "DONE VERIFIED" in supervisor and "-> builder.build()" in supervisor


def test_errored_run_is_logged_as_not_scored(in_tmp, capsys) -> None:
    report, log_dir = run(in_tmp, fake(builder=[LLMError("login expired")]), stream_logs=True)
    assert report.error and not report.is_scored
    summary = json.loads((log_dir / "summary.json").read_text("utf-8"))
    assert summary["is_scored"] is False and "login expired" in summary["error"]
    out = capsys.readouterr().out
    assert "!! LLMError: login expired" in out and "DONE GENUINE_FAILURE · NOT SCORED" in out


def test_drift_reason_is_recorded(in_tmp) -> None:
    blame = {"verdict": "FAIL", "target": "tests", "reason": "test_add contradicts R1, it is unstated."}
    _, log_dir = run(in_tmp, fake(checker=[blame], builder=[build(GOOD)]))
    summary = json.loads((log_dir / "summary.json").read_text("utf-8"))
    assert summary["outcome"] == "DRIFT_ESCALATED" and "unstated" in summary["drift_reason"]


def test_redactor_masks_env_secrets_tokens_and_holdout_bodies() -> None:
    redact = Redactor(HOLDOUT, environ={"MY_API_TOKEN": "hunter2hunter2", "HOME": "/Users/x"})
    assert redact("token hunter2hunter2 in /Users/x") == "token [redacted] in /Users/x"
    assert redact("key ghp_" + "a" * 30) == "key [redacted]"
    assert redact("from calc import add") == "from calc import add"      # shared import line
    assert redact('"assert add(20, 22) == 42  # HOLDOUT_MARK"') == "[redacted: holdout]"


@pytest.mark.parametrize("argv, stream, previews", [
    ([], False, False), (["--log-stream"], True, False),
    (["--log-stream", "--log-previews"], True, True), (["--log-previews"], False, True),
])
def test_cli_flags_set_the_config(argv, stream, previews) -> None:
    args = cli.build_parser().parse_args(["run", "--spec", "x", *argv])
    cfg = cli.config_from_args(args)
    assert (cfg.stream_logs, cfg.log_previews) == (stream, previews)
    assert replace(cfg, stream_logs=False, log_previews=False) == RunConfig()


@pytest.mark.parametrize("flag", [[], ["--log-stream"]])
def test_cli_run_streams_only_with_the_flag(in_tmp, monkeypatch, capsys, flag) -> None:
    import actor_factory.supervisor as supervisor

    real = supervisor.SupervisorController
    monkeypatch.setattr(supervisor, "SupervisorController",
                        lambda **kw: real(fake(builder=[build(GOOD)], checker=[PASS]), **kw))
    assert cli.main(["run", "--spec", "Add add(a, b).", "--task-id", "add", *flag]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-1].startswith(f"add: VERIFIED · logs: {in_tmp.resolve() / 'logs'}/")
    assert any("[BUILDER    ]" in ln for ln in out) is bool(flag)
    assert len(list((in_tmp / "logs").iterdir())) == 1


# -- ANSI colour on the live stream -------------------------------------------

ESC = "\x1b"
ANSI = re.compile(r"\x1b\[[0-9;]*m")


class Tty(io.StringIO):
    """A captured stream that claims to be a terminal."""

    def isatty(self) -> bool:
        return True


def stream_run(in_tmp: Path, stream: io.StringIO, llm: FakeLLMClient | None = None):
    controller = SupervisorController(llm or fake(), runs_dir=in_tmp / "runs", stream=stream)
    report = controller.run_task(task(stream_logs=True, log_previews=True))
    return report, controller.last_logs_dir


@pytest.fixture
def color_env(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")


@pytest.mark.parametrize("environ, tty, expected", [
    ({"TERM": "xterm"}, True, True),
    ({"TERM": "xterm"}, False, False),                        # pipe or file
    ({"TERM": "xterm", "NO_COLOR": "1"}, True, False),
    ({"TERM": "xterm", "NO_COLOR": ""}, True, False),         # set at all means no colour
    ({"TERM": "dumb"}, True, False),
    ({}, True, True),
])
def test_stream_supports_color(environ, tty, expected) -> None:
    stream = Tty() if tty else io.StringIO()
    assert stream_supports_color(stream, environ) is expected
    assert stream_supports_color(None, environ) is False


def test_stream_supports_color_tolerates_odd_streams() -> None:
    closed = io.StringIO()
    closed.close()                                          # isatty() raises ValueError
    assert stream_supports_color(closed, {}) is False
    assert stream_supports_color(object(), {}) is False      # no isatty at all


def test_non_tty_stream_is_plain(in_tmp, color_env) -> None:
    stream = io.StringIO()
    _, log_dir = stream_run(in_tmp, stream)
    out = stream.getvalue()
    assert ESC not in out and "[BUILDER    ] -> builder.build()" in out
    assert out == (log_dir / "run.log").read_text("utf-8")


def test_no_color_keeps_a_tty_stream_plain(in_tmp, color_env, monkeypatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    stream = Tty()
    _, log_dir = stream_run(in_tmp, stream)
    assert ESC not in stream.getvalue()
    assert stream.getvalue() == (log_dir / "run.log").read_text("utf-8")


def test_dumb_terminal_stays_plain(in_tmp, color_env, monkeypatch) -> None:
    monkeypatch.setenv("TERM", "dumb")
    stream = Tty()
    stream_run(in_tmp, stream)
    assert ESC not in stream.getvalue()


def test_tty_stream_gets_role_colours_dividers_and_markers(in_tmp, color_env) -> None:
    stream = Tty()
    _, log_dir = stream_run(in_tmp, stream)
    out = stream.getvalue()
    for role, code in ROLE_COLORS.items():
        assert f"{ESC}[{code}m[{role.upper():<11}]{ESC}[0m" in out, role
    assert len(set(ROLE_COLORS.values())) == len(ROLE_COLORS)           # all distinct
    assert f"{ESC}[2m──────────── Round 2 ────────────{ESC}[0m" in out    # dim divider
    assert f"{ESC}[1mDONE{ESC}[0m {ESC}[1;32mVERIFIED{ESC}[0m" in out
    assert re.search(rf"{ESC}\[2m┆ prompt: |{ESC}\[2m {{28}}┆ prompt: ", out)  # dim previews

    # Strip the colour and it is exactly run.log: same lines, same redaction.
    assert ANSI.sub("", out) == (log_dir / "run.log").read_text("utf-8")
    assert SECRET not in out and "HOLDOUT_MARK" not in out and "[redacted]" in out


def test_tty_error_line_is_marked(in_tmp, color_env) -> None:
    stream = Tty()
    stream_run(in_tmp, stream, fake(builder=[LLMError("login expired")]))
    out = stream.getvalue()
    assert f"{ESC}[1;31m!!{ESC}[0m{ESC}[31m LLMError: login expired" in out
    assert f"{ESC}[1;31mGENUINE_FAILURE{ESC}[0m · NOT SCORED" in out


def test_persisted_logs_never_contain_escape_codes(in_tmp, color_env) -> None:
    """A colour stream, and an LLM reply that itself carries escape codes."""
    sneaky = build(GOOD, f"{ESC}[31mfixed{ESC}[0m {ESC}]0;title\x07done")
    stream = Tty()
    report, log_dir = stream_run(in_tmp, stream, fake(builder=[build(BAD), sneaky]))
    assert report.outcome is RunOutcome.VERIFIED and ESC in stream.getvalue()
    files = {p.relative_to(log_dir).as_posix(): p.read_text("utf-8")
             for p in log_dir.rglob("*") if p.is_file()}
    assert {"run.log", "events.jsonl", "summary.json", "agents/builder.log"} <= files.keys()
    for name, text in files.items():
        assert ESC not in text and "\\u001b" not in text, name
    assert "fixed done" in files["run.log"]                     # text kept, codes gone
    # The stream shows the reply's text but none of its own escape codes.
    reply = next(ln for ln in stream.getvalue().splitlines() if "fixed done" in ln)
    assert "]0;title" not in reply and f"{ESC}[31mfixed" not in reply
