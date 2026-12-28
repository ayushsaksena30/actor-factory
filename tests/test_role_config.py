"""Per-role model and effort: fallbacks, overrides, CLI flags, and where they are recorded."""

import json
import subprocess
from pathlib import Path

import pytest

from actor_factory import cli, config
from actor_factory.actors import ClaudeCodeCLIClient, FakeLLMClient
from actor_factory.benchmark import BenchRun, summarize, write_results
from actor_factory.cli import build_parser, config_from_args
from actor_factory.schemas import RoleSetting, RunConfig, RunReport, SpecSource, TaskInput
from actor_factory.supervisor import SupervisorController

GOOD = "def add(a, b):\n    return a + b\n"
SUITE = "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
PLAN = {
    "mode": "feature", "summary": "Add add().", "requirements": ["R1: add(a, b) returns the sum"],
    "acceptance_criteria": ["add(1, 2) == 3"], "edge_cases": [], "assumptions": [],
    "interface": {"module_path": "calc.py", "source": 'def add(a, b):\n    """Sum."""\n'},
}
SCRIPT = {"planner": [PLAN], "tester": [{"test_code": SUITE, "rationale": "r"}],
          "builder": [{"changes": [{"path": "calc.py", "new_content": GOOD}], "deleted_paths": [], "rationale": "r"}],
          "checker": [{"verdict": "PASS", "target": "none", "reason": "Meets R1."}]}


def test_every_role_falls_back_to_the_run_defaults() -> None:
    cfg = RunConfig(model_id="m", effort="medium")
    assert all(cfg.for_role(role) == ("m", "medium") for role in config.AGENT_ROLES)
    assert cfg.for_role("baseline") == ("m", "medium")
    assert RunConfig().for_role("planner") == (config.MODEL_ID, config.EFFORT)
    assert config.ROLE_MODELS == config.ROLE_EFFORTS == dict.fromkeys(config.AGENT_ROLES)


def test_a_role_override_changes_only_that_role_and_only_that_setting() -> None:
    cfg = RunConfig(model_id="m", effort="high", planner_model="big", checker_effort="low")
    assert [(s.role, s.model_id, s.effort) for s in cfg.role_settings()] == [
        ("planner", "big", "high"), ("builder", "m", "high"), ("tester", "m", "high"), ("checker", "m", "low")]


@pytest.mark.parametrize("bad", [{"tester_model": " "}, {"builder_effort": "huge"}])
def test_bad_overrides_are_refused(bad) -> None:
    with pytest.raises(ValueError):
        RunConfig(**bad)


def test_reports_round_trip_and_older_reports_still_load(tmp_path) -> None:
    report = run_task(tmp_path, RunConfig(model_id="m", effort="high", tester_model="t"))
    assert RunReport.from_json(report.to_json()) == report
    old = json.loads(report.to_json())
    del old["role_settings"]
    assert RunReport.from_dict(old).role_settings == ()


def test_the_cli_client_sends_each_role_its_own_model_and_effort(monkeypatch) -> None:
    sent = {}

    def fake_run(cmd, **kwargs):
        sent[cmd[cmd.index("--model") + 1]] = cmd[cmd.index("--effort") + 1]
        out = {"type": "result", "subtype": "success", "is_error": False, "result": "{}",
               "usage": {"input_tokens": 1, "output_tokens": 1}}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    client = ClaudeCodeCLIClient(RunConfig(model_id="m", effort="high", checker_model="small", checker_effort="low"))
    client.complete("s", "u", role="checker")
    client.complete("s", "u", role="builder")
    assert sent == {"small": "low", "m": "high"}


def run_task(tmp_path: Path, cfg: RunConfig) -> RunReport:
    task = TaskInput(task_id="add", spec_text="Add add(a, b).", spec_source=SpecSource.INLINE, config=cfg)
    return SupervisorController(FakeLLMClient(SCRIPT), runs_dir=tmp_path / "runs",
                                logs_dir=tmp_path / "logs").run_task(task)


def test_settings_are_recorded_in_report_summary_and_events(tmp_path) -> None:
    cfg = RunConfig(model_id="m", effort="high", builder_model="b", checker_effort="low")
    report = run_task(tmp_path, cfg)
    assert report.is_scored and report.role_settings == cfg.role_settings()
    saved = json.loads(next((tmp_path / "runs").glob("*/report.json")).read_text())
    assert {"role": "builder", "model_id": "b", "effort": "high"} in saved["role_settings"]
    logs = next((tmp_path / "logs").iterdir())
    summary = json.loads((logs / "summary.json").read_text())
    assert summary["models"]["checker"] == {"model": "m", "effort": "low"} and summary["is_scored"]
    events = [json.loads(line) for line in (logs / "events.jsonl").read_text().splitlines()]
    replies = {e["actor"]: (e["model"], e["effort"]) for e in events if e["actor"] in config.AGENT_ROLES}
    assert replies == {"planner": ("m", "high"), "builder": ("b", "high"), "tester": ("m", "high"),
                       "checker": ("m", "low")}
    assert not any("model" in e for e in events if e["actor"] in ("supervisor", "sandbox"))
    assert "builder=b/high" in (logs / "run.log").read_text()


@pytest.mark.parametrize("command", ["run --spec x", "bench"])
def test_cli_flags_set_defaults_and_overrides(command) -> None:
    args = build_parser().parse_args([*command.split(), "--model", "m", "--effort", "medium",
                                      "--planner-model", "p", "--checker-effort", "low"])
    cfg = config_from_args(args)
    assert (cfg.model_id, cfg.effort) == ("m", "medium")
    assert [(s.model_id, s.effort) for s in cfg.role_settings()] == [
        ("p", "medium"), ("m", "medium"), ("m", "medium"), ("m", "low")]


def test_cli_without_role_flags_keeps_every_role_on_the_defaults() -> None:
    cfg = config_from_args(build_parser().parse_args(["run", "--spec", "x"]))
    assert cfg == RunConfig()


@pytest.mark.parametrize("argv", [["run", "--spec", "x", "--model", ""],
                                  ["run", "--spec", "x", "--builder-model", "  "],
                                  ["bench", "--model", ""]])
def test_blank_model_ids_are_refused_before_any_call(argv) -> None:
    with pytest.raises(SystemExit) as exc:       # argparse exits before any LLM client exists
        cli.main(argv)
    assert exc.value.code == 2
    assert config_from_args(build_parser().parse_args(["run", "--spec", "x", "--model", " m "])).model_id == "m"


def test_bench_baseline_mode_flags() -> None:
    parse = build_parser().parse_args
    assert parse(["bench"]).baseline_max_rounds is None and not parse(["bench"]).baseline_single_pass
    assert parse(["bench", "--baseline-max-rounds", "4"]).baseline_max_rounds == 4
    with pytest.raises(SystemExit):
        parse(["bench", "--baseline-single-pass", "--baseline-max-rounds", "4"])


def test_benchmark_results_record_roles_and_baseline_mode(tmp_path) -> None:
    runs = [BenchRun("t", "actor_factory", 0, "r", "VERIFIED", True, True, False, 1, 1, 1.0, False, None)]
    cfg = RunConfig(model_id="m", effort="high", tester_effort="low")
    out = write_results(tmp_path, runs, summarize(runs), config=cfg, baseline_max_rounds=1)
    meta = json.loads((out / "results.json").read_text())["config"]
    assert meta["roles"]["tester"] == "m/low" and meta["baseline_max_rounds"] == 1
    assert RoleSetting("tester", "m", "low") in cfg.role_settings()
