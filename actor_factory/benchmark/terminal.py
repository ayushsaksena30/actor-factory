"""The `bench` summary as an aligned plain-text table for the terminal.

`summary.md` keeps its Markdown table (`format_table`); this is only for stdout.
Same numbers, short headers, no Markdown markers, `—` for a missing value.
When the terminal is narrow the task column is truncated with `…`; when even
that does not fit, each task is printed as a wrapped `key value` list instead.
"""

import shutil
from typing import Any

__all__ = ["format_terminal_table"]

MISSING = "—"
ELLIPSIS = "…"
GAP = "  "
MIN_TASK_WIDTH = 8
DEFAULT_WIDTH = 100

# (header, system, stats key, kind): "share" is key/scored, "num" a plain count or median.
COLUMNS: tuple[tuple[str, str, str, str], ...] = (
    ("af_ver", "actor_factory", "verified", "share"),
    ("af_hold", "actor_factory", "holdout_passed", "share"),
    ("base_hold", "single_agent_baseline", "holdout_passed", "share"),
    ("af_wbg", "actor_factory", "wrong_but_green", "num"),
    ("base_wbg", "single_agent_baseline", "wrong_but_green", "num"),
    ("af_to", "actor_factory", "timeouts", "num"),
    ("base_to", "single_agent_baseline", "timeouts", "num"),
    ("af_tok", "actor_factory", "median_tokens", "num"),
    ("base_tok", "single_agent_baseline", "median_tokens", "num"),
    ("af_s", "actor_factory", "median_wall_clock_s", "num"),
    ("base_s", "single_agent_baseline", "median_wall_clock_s", "num"),
)


def format_terminal_table(summary: dict[str, Any], width: int | None = None) -> str:
    """`summary` as `summarize()` returns it; `width` defaults to the terminal's."""
    if width is None:
        width = shutil.get_terminal_size((DEFAULT_WIDTH, 24)).columns
    width = max(width, 20)
    rows = [(_clean(t), [_cell(s, *c[1:]) for c in COLUMNS]) for t, s in summary["tasks"].items()]
    rows.append(("total", [_cell(summary["totals"], *c[1:]) for c in COLUMNS]))
    widths = [max(len(c[0]), *(len(r[1][i]) for r in rows)) for i, c in enumerate(COLUMNS)]
    fixed = sum(widths) + len(GAP) * len(widths)
    task_w = max(len("task"), *(len(t) for t, _ in rows))
    if fixed + task_w > width:
        task_w = max(width - fixed, MIN_TASK_WIDTH)
    lines = (_table(rows, widths, task_w) if fixed + task_w <= width else _stacked(rows, width))
    return "\n".join(lines + _footer(summary))


def _table(rows: list[tuple[str, list[str]]], widths: list[int], task_w: int) -> list[str]:
    def line(task: str, cells: list[str]) -> str:
        return (_fit(task, task_w).ljust(task_w) + GAP
                + GAP.join(c.rjust(w) for c, w in zip(cells, widths, strict=True))).rstrip()

    rule = "─" * (task_w + len(GAP) * len(widths) + sum(widths))
    body = [line(t, cells) for t, cells in rows]
    return [line("task", [c[0] for c in COLUMNS]), rule, *body[:-1], rule, body[-1]]


def _stacked(rows: list[tuple[str, list[str]]], width: int) -> list[str]:
    """One block per task; a `key value` pair is never split across lines."""
    lines: list[str] = []
    for task, cells in rows:
        lines.append(_fit(task, width))
        line = ""
        for column, value in zip(COLUMNS, cells, strict=True):
            pair = f"{column[0]} {value}"
            if line and len(line) + len(GAP) + len(pair) > width:
                lines.append(line)
                line = ""
            line = _fit(f"{line}{GAP}{pair}" if line else f"{GAP}{pair}", width)
        lines.append(line)
    return lines


def _footer(summary: dict[str, Any]) -> list[str]:
    af = summary["totals"].get("actor_factory", {})
    base = summary["totals"].get("single_agent_baseline", {})
    lines = [""]
    if af.get("tests_set_aside") or base.get("tests_set_aside"):
        lines.append(f"tests set aside before grading (scored runs): AF {af.get('tests_set_aside', 0)}, "
                     f"baseline {base.get('tests_set_aside', 0)}")
    for name in ("pairs_all", "pairs_scored"):
        p = summary[name]
        lines.append(f"{name}: AF wins {p['af_wins']}, AF loses {p['af_loses']}, "
                     f"both pass {p['both_pass']}, both fail {p['both_fail']}")
    lines.append("hold/ver over scored runs; wbg wrong-but-green, to timeouts, "
                 "tok/s scored medians (tokens ≠ cost)")
    return lines


def _cell(stats: dict[str, Any], system: str, key: str, kind: str) -> str:
    s = stats.get(system)
    if not s or s.get(key) is None:
        return MISSING
    if kind == "share":
        return f"{s[key]}/{s['scored']}"
    value = s[key]
    return f"{value:,.0f}" if isinstance(value, float) else f"{value:,}"


def _fit(text: str, width: int) -> str:
    return text if len(text) <= width else text[: max(width - 1, 0)] + ELLIPSIS


def _clean(text: str) -> str:
    """Task ids are directory names; keep control characters off the terminal."""
    return "".join(ch if ch.isprintable() else "?" for ch in str(text))
