"""The benchmark's self-contained report.html. FakeLLMClient and synthetic runs only."""

import json
import re
from dataclasses import replace
from html.parser import HTMLParser
from pathlib import Path

from actor_factory import benchmark
from actor_factory.actors import FakeLLMClient, LLMTimeout
from actor_factory.benchmark import (
    discover_tasks,
    run_benchmark,
    summarize,
    write_results,
)
from actor_factory.benchmark.html import COST_NOTE, render_benchmark_html
from actor_factory.cli import main
from actor_factory.schemas import RunConfig
from actor_factory.supervisor.log import Redactor
from tests.test_benchmark import AF_RUN, BASE_RUN, bench_run, make_task

SECRET = "sk-ant-api03-bench-secret-value-98765"


class Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []
        self.tags: set[str] = set()

    def handle_starttag(self, tag, attrs) -> None:
        self.tags.add(tag)
        self.hrefs += [v for k, v in attrs if k == "href" and v]


def parse(html: str) -> Links:
    p = Links()
    p.feed(html)
    return p


def fake_bench(tmp_path: Path) -> tuple[list, Path]:
    """Two reps; the baseline's second run times out (unscored)."""
    make_task(tmp_path / "tasks")
    script = {role: replies * 2 for role, replies in AF_RUN.items()}
    llm = FakeLLMClient({**script, "baseline": [BASE_RUN, LLMTimeout("baseline: claude exceeded 300s")]})
    runs = run_benchmark(discover_tasks(tmp_path / "tasks"), reps=2, llm=llm, runs_dir=tmp_path / "runs",
                         logs_dir=tmp_path / "logs")
    return runs, tmp_path / "runs"


def test_bench_writes_a_self_contained_report_with_trace_links(tmp_path) -> None:
    runs, runs_dir = fake_bench(tmp_path)
    out = write_results(tmp_path / "reports" / "bench" / "demo", runs, summarize(runs),
                        config=RunConfig(effort="medium"), runs_dir=runs_dir)
    html = (out / "report.html").read_text("utf-8")
    assert {p.name for p in out.iterdir()} == {"results.json", "summary.json", "summary.md", "report.html"}

    page = parse(html)
    assert "script" not in page.tags and not re.search(r"(?:src|href)=\"?https?:", html)
    assert "default-src 'none'" in html                                   # loads nothing

    # Settings, rules, KPIs, table, pairs, caveats.
    for text in ("max_rounds", "llm_timeout_s", "token_budget", "wall_clock_budget_s",
                 "1 (single pass)", "AF planner", "is_scored rules", "never resumed by a person",
                 "pairs_all", "pairs_scored", "Token counts ≠ dollar cost", "AF ÷ baseline"):
        assert text in html, text
    assert re.search(r"<tr class='total'><td>total</td><td>2/2</td><td>2/2</td><td>1/1</td>", html)
    assert "of all runs: 2/2 vs. 1/2" in html                             # timeout still in denominator
    assert "unscored" in html and "LLMTimeout" in html

    # One trace link per run; each resolves to that run's own report.html.
    assert len(page.hrefs) == len(runs) == 4
    for href, run in zip(page.hrefs, runs, strict=True):
        target = (out / href).resolve()
        assert target == (runs_dir / run.run_id / "report.html").resolve() and target.is_file()
        assert not Path(href).is_absolute()

    assert "HOLDOUT_MARK" not in html and "add(-1, -2)" not in html       # holdout never shown


def test_numbers_match_summary_json(tmp_path) -> None:
    runs, runs_dir = fake_bench(tmp_path)
    out = write_results(tmp_path / "out", runs, summarize(runs), config=RunConfig(), runs_dir=runs_dir)
    s = json.loads((out / "summary.json").read_text())
    html = (out / "report.html").read_text("utf-8")
    p = s["pairs_all"]
    assert (f"<td>{p['af_wins']}</td><td>{p['af_loses']}</td><td>{p['both_pass']}</td>"
            f"<td>{p['both_fail']}</td>") in html
    af, base = s["totals"]["actor_factory"], s["totals"]["single_agent_baseline"]
    assert af["scored"] == 2 and base["scored"] == 1 and base["timeouts"] == 1
    assert f"<b>{af['holdout_passed']}/{af['scored']}</b>" in html


def test_missing_traces_are_not_linked(tmp_path) -> None:
    runs = [bench_run(), bench_run(system="single_agent_baseline")]
    out = write_results(tmp_path / "out", runs, summarize(runs), config=RunConfig(),
                        runs_dir=tmp_path / "no-runs-here")
    html = (out / "report.html").read_text("utf-8")
    assert parse(html).hrefs == [] and "report.html</a>" not in html
    out2 = write_results(tmp_path / "out2", runs, summarize(runs), config=RunConfig())   # no runs_dir
    assert parse((out2 / "report.html").read_text("utf-8")).hrefs == []


def test_set_aside_and_error_caveats(tmp_path) -> None:
    runs = [replace(bench_run(), tests_set_aside=True), bench_run(rep=1),
            bench_run(system="single_agent_baseline"),
            bench_run(system="single_agent_baseline", rep=1, error="LLMTimeout: exceeded 300s")]
    html = render_benchmark_html({}, summarize(runs), runs, out_dir=tmp_path, redact=Redactor(environ={}))
    assert "Tests set aside before grading: AF 1, baseline 0" in html
    assert "1 run(s) errored and are unscored" in html
    assert "tests set aside" in html                                       # per-run flag
    plain = render_benchmark_html({}, summarize(runs[1:3]), runs[1:3], out_dir=tmp_path,
                                  redact=Redactor(environ={}))
    assert "Tests set aside" not in plain and "errored" not in plain
    assert COST_NOTE.split(":")[0] in plain                                # always there


def test_run_text_is_redacted_and_escaped(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    evil = "<script>alert(1)</script>"
    runs = [bench_run(task=evil), bench_run(task=evil, system="single_agent_baseline",
                                            error=f"LLMError: bad key {SECRET}")]
    out = write_results(tmp_path / "out", runs, summarize(runs), config=RunConfig())
    html = (out / "report.html").read_text("utf-8")
    assert SECRET not in html and "[redacted]" in html
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "script" not in parse(html).tags


def test_cli_bench_writes_report_html(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    make_task(tmp_path / "tasks")
    real = benchmark.run_benchmark
    llm = FakeLLMClient({**AF_RUN, "baseline": [BASE_RUN]})
    monkeypatch.setattr(benchmark, "run_benchmark", lambda dirs, **kw: real(dirs, llm=llm, **kw))
    out = tmp_path / "reports" / "bench" / "cli"
    assert main(["bench", "--tasks-dir", "tasks", "--out", str(out)]) == 0
    assert f"report: {out / 'report.html'}" in capsys.readouterr().out
    html = (out / "report.html").read_text("utf-8")
    hrefs = parse(html).hrefs
    assert len(hrefs) == 2 and all((out / h).resolve().is_file() for h in hrefs)
