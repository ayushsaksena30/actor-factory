"""The `bench` stdout table: aligned, short headers, no Markdown, narrow-terminal safe."""

from actor_factory import benchmark
from actor_factory.actors import FakeLLMClient
from actor_factory.benchmark import format_table, format_terminal_table, summarize
from actor_factory.cli import main
from tests.test_benchmark import AF_RUN, BASE_RUN, bench_run, make_task

HEADERS = ["task", "af_ver", "af_hold", "base_hold", "af_wbg", "base_wbg", "af_to", "base_to",
           "af_tok", "base_tok", "af_s", "base_s"]


def mixed_summary() -> dict:
    return summarize([
        bench_run("add", tokens=67_244, wall=141.0),
        bench_run("add", "single_agent_baseline", tokens=22_586, wall=171.0),
        bench_run("a_rather_long_task_name", outcome="WRONG_BUT_GREEN", passed=False),
        bench_run("a_rather_long_task_name", "single_agent_baseline",
                  error="LLMTimeout: baseline: claude exceeded 300s"),
    ])


def test_headers_alignment_and_values() -> None:
    lines = format_terminal_table(mixed_summary(), width=200).splitlines()
    assert lines[0].split() == HEADERS
    rows = {line.split()[0]: line for line in lines if line and line.split()[0] in
            {"add", "a_rather_long_task_name", "total"}}
    assert rows["add"].split()[1:] == ["1/1", "1/1", "1/1", "0", "0", "0", "0",
                                       "67,244", "22,586", "141", "171"]
    # the timed-out baseline run is unscored: no median, shown as —
    assert rows["a_rather_long_task_name"].split()[1:] == ["0/1", "0/1", "0/0", "1", "0", "0", "1",
                                                          "100", "—", "10", "—"]
    assert rows["total"].split()[1:4] == ["1/2", "1/2", "1/1"]
    table = [lines[0], *rows.values()]
    assert len({len(line) for line in table}) == 1                # right-aligned to one width
    ends = {h: lines[0].index(h) + len(h) for h in HEADERS[1:]}
    for line in rows.values():
        assert all(line[end - 1] != " " for end in ends.values())  # values end under their header


def test_no_markdown_markers_and_footer() -> None:
    text = format_terminal_table(mixed_summary(), width=200)
    assert "**" not in text and "|" not in text and "---" not in text
    assert "pairs_all: AF wins 0, AF loses 0, both pass 1, both fail 1" in text
    assert "pairs_scored: AF wins 0, AF loses 0, both pass 1, both fail 0" in text
    assert "tokens ≠ cost" in text


def test_missing_system_is_a_dash() -> None:
    text = format_terminal_table(summarize([bench_run("solo")]), width=200)
    solo = next(line for line in text.splitlines() if line.startswith("solo"))
    assert solo.split()[1:] == ["1/1", "1/1", "—", "0", "—", "0", "—", "100", "—", "10", "—"]


def test_narrow_terminal_truncates_the_task_column() -> None:
    wide = format_terminal_table(mixed_summary(), width=200).splitlines()
    full = len(wide[0])
    narrow = format_terminal_table(mixed_summary(), width=full - 10).splitlines()
    table = [line for line in narrow if line and not line.startswith(("pairs", "hold", "tests"))]
    assert all(len(line) <= full - 10 for line in table)
    assert any("…" in line and line.startswith("a_rather") for line in table)
    assert narrow[0].split() == HEADERS


def test_very_narrow_terminal_falls_back_to_a_list() -> None:
    for width in (40, 1):
        lines = format_terminal_table(mixed_summary(), width=width).splitlines()
        body = lines[:lines.index("")]
        assert all(len(line) <= max(width, 20) for line in body)
        assert "add" in body and "total" in body
        assert "af_tok 67,244" in " ".join(body) and "base_s —" in " ".join(body)


def test_control_characters_in_task_ids_are_neutralised() -> None:
    text = format_terminal_table(summarize([bench_run("evil\x1b[31m")]), width=200)
    assert "\x1b" not in text and "evil?[31m" in text


def test_markdown_summary_is_unchanged() -> None:
    md = format_table(mixed_summary())
    assert md.startswith("| task_id | af_verified | af_holdout | base_holdout |")
    assert "| **total** |" in md and "| - |" not in md.splitlines()[2]


def test_cli_bench_prints_terminal_table_and_keeps_summary_md(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COLUMNS", "160")
    make_task(tmp_path / "tasks")
    real = benchmark.run_benchmark
    llm = FakeLLMClient({**AF_RUN, "baseline": [BASE_RUN]})
    monkeypatch.setattr(benchmark, "run_benchmark", lambda dirs, **kw: real(dirs, llm=llm, **kw))
    out = tmp_path / "reports" / "bench" / "cli"
    assert main(["bench", "--tasks-dir", "tasks", "--out", str(out)]) == 0
    stdout = capsys.readouterr().out
    assert any(line.split() == HEADERS for line in stdout.splitlines())
    assert "**" not in stdout and "| add |" not in stdout
    assert f"report: {out / 'report.html'}" in stdout
    md = (out / "summary.md").read_text("utf-8")
    assert "| task_id | af_verified |" in md and "| **total** |" in md
    assert (out / "report.html").is_file()
