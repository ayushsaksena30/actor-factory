"""One self-contained HTML page for a benchmark run: `<out>/report.html`.

Built only from what `write_results` already writes (the settings, the
summary and every `BenchRun`), so it shows the same numbers as
`summary.md`. Inline CSS, no JavaScript, nothing loaded. Every string from
a run (ids, outcomes, errors) is redacted, then escaped. Each run links to
its own `runs/<run_id>/report.html` when that file exists.
"""

import os
from collections.abc import Callable, Mapping, Sequence
from html import escape
from pathlib import Path
from typing import Any

from actor_factory.supervisor.log import Redactor

__all__ = ["render_benchmark_html"]

AF, BASE = "actor_factory", "single_agent_baseline"

SCORING_RULES = (
    ("A run is scored only if it finished without an error and was never resumed by a person "
     "(RunReport.is_scored). Errored runs, LLM timeouts included, are listed but left out of "
     "every pass count, WRONG_BUT_GREEN count and median."),
    ("pairs_all matches each AF run with the baseline run of the same task and rep, and counts "
     "an unscored run as not passing. pairs_scored keeps only pairs in which both runs were scored."),
    "Median tokens and wall-clock seconds are over scored runs only.",
)
COST_NOTE = ("Token counts ≠ dollar cost: prices differ by model and by input, output and cached "
             "tokens, so compare spend only with per-model pricing.")


def render_benchmark_html(meta: Mapping[str, Any], summary: Mapping[str, Any], runs: Sequence[Any], *,
                          out_dir: str | Path, runs_dir: str | Path | None = None,
                          redact: Callable[[str], str] | None = None) -> str:
    """`runs` are `BenchRun`s (or anything with the same attributes). Trace
    links are relative to `out_dir`, so the folder can be moved with `runs/`."""
    if redact is None:
        redact = Redactor()                       # secrets from this process's environment

    def t(value: Any) -> str:
        return escape(redact(str(value)))

    totals = summary.get("totals", {})
    af, base = totals.get(AF, {}), totals.get(BASE, {})
    parts = [_HEAD.replace("{title}", t(f"Benchmark: {meta.get('created', '')}")),
             "<header><h1>Benchmark report</h1>",
             (f"<p class='muted'>Actor Factory vs. the single-agent baseline · {len(runs)} run(s) · "
              f"created {t(meta.get('created', '?'))}</p></header>"),
             _kpis(af, base), _settings(meta, t), _task_table(summary, t), _pairs(summary),
             _caveats(af, base), _runs(runs, t, Path(out_dir), runs_dir),
             "</main></body></html>\n"]
    return "".join(parts)


# -- sections ---------------------------------------------------------------

def _kpis(af: Mapping[str, Any], base: Mapping[str, Any]) -> str:
    def card(label: str, a: str, b: str, note: str = "") -> str:
        note_html = f"<small>{note}</small>" if note else ""
        return (f"<div class='kpi'><h3>{label}</h3><p><b>{a}</b> <span class='muted'>AF</span> · "
                f"<b>{b}</b> <span class='muted'>baseline</span></p>{note_html}</div>")

    cards = [
        card("Holdout passed (scored)", _share(af, "holdout_passed"), _share(base, "holdout_passed"),
             f"of all runs: {_of_all(af)} vs. {_of_all(base)}"),
        card("Verified", _share(af, "verified"), _share(base, "verified")),
        card("WRONG_BUT_GREEN", _num(af, "wrong_but_green"), _num(base, "wrong_but_green")),
        card("Timeouts (unscored)", _num(af, "timeouts"), _num(base, "timeouts"),
             f"all errors: {_num(af, 'errors')} vs. {_num(base, 'errors')}"),
        card("Median tokens", _num(af, "median_tokens"), _num(base, "median_tokens"),
             _ratio(af, base, "median_tokens") + " · token counts ≠ dollar cost"),
        card("Median wall-clock s", _num(af, "median_wall_clock_s"), _num(base, "median_wall_clock_s"),
             _ratio(af, base, "median_wall_clock_s")),
    ]
    return f"<section><h2>Headline</h2><div class='kpis'>{''.join(cards)}</div></section>"


def _settings(meta: Mapping[str, Any], t: Callable[[Any], str]) -> str:
    roles = meta.get("roles") or {}
    rows = [("Baseline model / effort", f"{meta.get('model', '?')} / {meta.get('effort', '?')}"),
            *((f"AF {role}", spec) for role, spec in roles.items()),
            ("AF max_rounds", meta.get("max_rounds", "?")),
            ("Baseline max_rounds", _baseline_rounds(meta.get("baseline_max_rounds"))),
            ("llm_timeout_s", meta.get("llm_timeout_s", "?")),
            ("token_budget", meta.get("token_budget", "?")),
            ("wall_clock_budget_s", meta.get("wall_clock_budget_s", "?"))]
    dl = "".join(f"<dt>{t(k)}</dt><dd>{t(v)}</dd>" for k, v in rows)
    rules = "".join(f"<li>{escape(r)}</li>" for r in SCORING_RULES)
    return (f"<section><h2>Run settings and parity</h2><p class='muted'>Both systems got the same task "
            f"input, timeouts and budgets.</p><dl>{dl}</dl><h3>is_scored rules</h3><ul>{rules}</ul></section>")


def _task_table(summary: Mapping[str, Any], t: Callable[[Any], str]) -> str:
    head = ("<tr><th>task_id</th><th>af_verified</th><th>af_holdout</th><th>base_holdout</th>"
            "<th>af WRONG_BUT_<wbr>GREEN</th><th>base WRONG_BUT_<wbr>GREEN</th><th>af timeouts</th>"
            "<th>base timeouts</th><th>af med tokens</th><th>base med tokens</th>"
            "<th>af med s</th><th>base med s</th></tr>")
    rows = [(task_id, s, "") for task_id, s in summary.get("tasks", {}).items()]
    rows.append(("total", summary.get("totals", {}), " class='total'"))
    body = []
    for task_id, s, cls in rows:
        af, base = s.get(AF, {}), s.get(BASE, {})
        cells = [_share(af, "verified"), _share(af, "holdout_passed"), _share(base, "holdout_passed"),
                 _num(af, "wrong_but_green"), _num(base, "wrong_but_green"), _num(af, "timeouts"),
                 _num(base, "timeouts"), _num(af, "median_tokens"), _num(base, "median_tokens"),
                 _num(af, "median_wall_clock_s"), _num(base, "median_wall_clock_s")]
        body.append(f"<tr{cls}><td>{t(task_id)}</td>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    return ("<section><h2>Per task</h2><p class='muted'>Shares are over scored runs; medians are over "
            "scored runs; timeouts are unscored.</p><div class='scroll'><table class='num'>"
            f"<thead>{head}</thead><tbody>{''.join(body)}</tbody></table></div></section>")


def _pairs(summary: Mapping[str, Any]) -> str:
    rows = []
    for name, note in (("pairs_all", "unscored counts as not passing"),
                       ("pairs_scored", "only pairs where both runs were scored")):
        p = summary.get(name) or {}
        rows.append(f"<tr><td><code>{name}</code><br><small class='muted'>{note}</small></td>"
                    + "".join(f"<td>{int(p.get(k, 0))}</td>"
                              for k in ("af_wins", "af_loses", "both_pass", "both_fail")) + "</tr>")
    return ("<section><h2>Paired comparison</h2><p class='muted'>Same task, same rep. A win means "
            "AF passed the holdout and the baseline did not.</p><div class='scroll'><table class='num'>"
            "<thead><tr><th></th><th>AF wins</th><th>AF loses</th><th>both pass</th><th>both fail</th>"
            f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>")


def _caveats(af: Mapping[str, Any], base: Mapping[str, Any]) -> str:
    items = [COST_NOTE]
    a, b = int(af.get("tests_set_aside", 0) or 0), int(base.get("tests_set_aside", 0) or 0)
    if a or b:
        items.insert(0, f"Tests set aside before grading: AF {a}, baseline {b} scored run(s). The Logic "
                        "Checker set some of the run's own failing tests aside as contradicting the spec, "
                        "so a VERIFIED among them did not pass its whole own suite.")
    unscored = int(af.get("errors", 0) or 0) + int(base.get("errors", 0) or 0)
    if unscored:
        items.append(f"{unscored} run(s) errored and are unscored; the LLD says to re-run them.")
    lis = "".join(f"<li>{escape(i)}</li>" for i in items)
    return f"<section class='caveats'><h2>Read with care</h2><ul>{lis}</ul></section>"


def _runs(runs: Sequence[Any], t: Callable[[Any], str], out_dir: Path,
          runs_dir: str | Path | None) -> str:
    rows = []
    for r in runs:
        link = "<span class='muted'>none</span>"
        if runs_dir is not None:
            page = Path(runs_dir) / str(r.run_id) / "report.html"
            if page.is_file():
                href = Path(os.path.relpath(page.resolve(), out_dir.resolve())).as_posix()
                link = f"<a href=\"{escape(href, quote=True)}\">report.html</a>"
        holdout = {True: "passed", False: "failed", None: "not graded"}[r.holdout_passed]
        status = t(r.error) if r.error else t(r.outcome)
        flags = []
        if not r.scored:
            flags.append("unscored")
        if getattr(r, "tests_set_aside", False):
            flags.append("tests set aside")
        rows.append(f"<tr><td>{t(r.task_id)}</td><td>{t(r.system)}</td><td>{int(r.rep)}</td>"
                    f"<td>{status}</td><td>{holdout}</td><td>{escape(', '.join(flags))}</td>"
                    f"<td>{int(r.tokens):,}</td><td>{float(r.wall_clock_s):.0f}</td>"
                    f"<td><code>{t(r.run_id)}</code></td><td>{link}</td></tr>")
    table = ("<div class='scroll'><table><thead><tr><th>task</th><th>system</th><th>rep</th>"
             "<th>outcome / error</th><th>holdout</th><th>flags</th><th>tokens</th><th>s</th>"
             f"<th>run_id</th><th>trace</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>")
    return (f"<section><h2>Every run</h2><details><summary>{len(rows)} run(s) with links to each "
            f"run's own report</summary>{table}</details></section>")


# -- formatting -------------------------------------------------------------

def _share(stats: Mapping[str, Any], key: str) -> str:
    return f"{stats[key]}/{stats['scored']}" if stats else "-"


def _of_all(stats: Mapping[str, Any]) -> str:
    return f"{stats['holdout_passed']}/{stats['runs']}" if stats else "-"


def _num(stats: Mapping[str, Any], key: str) -> str:
    value = stats.get(key)
    if value is None:
        return "-"
    return f"{value:,.0f}" if isinstance(value, float) else f"{value:,}"


def _ratio(af: Mapping[str, Any], base: Mapping[str, Any], key: str) -> str:
    a, b = af.get(key), base.get(key)
    return f"AF ÷ baseline {a / b:.2f}×" if a and b else "AF ÷ baseline: n/a"


def _baseline_rounds(n: Any) -> str:
    return "1 (single pass)" if n in (1, None) else str(n)


_HEAD = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{title}</title><style>
:root{color-scheme:light dark;--bg:#f7f7f8;--card:#fff;--ink:#1b1b1f;--dim:#5d5d66;--line:#dcdce2;--accent:#1b64be;--warn:#8a5a00}
@media(prefers-color-scheme:dark){:root{--bg:#101012;--card:#1b1b1f;--ink:#ececf0;--dim:#a2a2ad;--line:#36363d;--accent:#84b9f3;--warn:#f0b64a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
main{max-width:1120px;margin:0 auto;padding:24px 16px}h1{margin:0;font-size:24px}h2{margin:0 0 12px;font-size:18px}h3{margin:12px 0 4px;font-size:15px}
header,section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:20px;margin-bottom:16px}
.muted{color:var(--dim)}a{color:var(--accent)}code{font-family:ui-monospace,monospace;font-size:12.5px;overflow-wrap:anywhere}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));gap:12px}
.kpi{border:1px solid var(--line);border-radius:6px;padding:10px 14px}.kpi h3{margin:0 0 4px;font-size:13px;color:var(--dim)}.kpi p{margin:0;font-size:17px}.kpi small{color:var(--dim)}
dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:2px 16px;margin:8px 0}dt{color:var(--dim)}dd{margin:0;overflow-wrap:anywhere}
.caveats{border-left:4px solid var(--warn)}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;vertical-align:top;padding:4px 8px;border-bottom:1px solid var(--line)}th{color:var(--dim);font-weight:600}
table.num td:not(:first-child),table.num th:not(:first-child){text-align:right}table.num td{white-space:nowrap}table.num th{vertical-align:bottom}tr.total td{font-weight:700;border-top:2px solid var(--line)}
summary{cursor:pointer}summary:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
</style></head><body><main>"""
