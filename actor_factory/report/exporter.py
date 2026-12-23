"""ReportExporter: one RunReport -> one self-contained HTML page (LLD §4.2).

The page has inline CSS and JS, loads nothing, and runs nothing: each drift
choice only copies a `resume` command. All text is redacted, then escaped.
"""

import json
import time
from collections.abc import Callable, Mapping
from html import escape
from typing import Any

from actor_factory.grading import result_caveats, tests_passed, tests_set_aside
from actor_factory.report.choices import CHOICES, blocked_reason
from actor_factory.schemas import (
    HoldoutResult,
    RoundRecord,
    RunOutcome,
    RunReport,
    TestRunResult,
    Verdict,
)

__all__ = ["ReportExporter"]

_MEANING = {
    RunOutcome.VERIFIED: ("good", "The Logic Checker found the code correct against the frozen tests."),
    RunOutcome.WRONG_BUT_GREEN: ("bad", "The run's own tests passed, but the hidden holdout tests failed."),
    RunOutcome.DRIFT_ESCALATED: ("warn", "The tests and the spec seem to disagree. A person has to decide."),
    RunOutcome.GENUINE_FAILURE: ("bad", "The code still didn't pass when the rounds ran out."),
    RunOutcome.HALTED_CYCLE: ("warn", "Stopped: the Builder repeated an earlier patch."),
    RunOutcome.HALTED_BUDGET: ("warn", "Stopped: the token or time budget ran out."),
}


class ReportExporter:
    """`redact` masks secrets and holdout text. The default knows the secrets in
    this process's environment; pass one built with the holdout to hide that too."""

    def __init__(self, redact: Callable[[str], str] | None = None) -> None:
        if redact is None:
            from actor_factory.supervisor.log import (
                Redactor,  # supervisor imports this package
            )
            redact = Redactor()
        self._redact = redact

    def render_html(self, report: RunReport, resume_cmd: str | None, *,
                    payloads: Mapping[str, Any] | None = None) -> str:
        """`resume_cmd` is the command without `--choice N`; with it, the drift
        choices are shown. `payloads` (payload_ref -> JSON value) adds the full
        content of each message to the log."""
        parts = [self._header(report)]
        if resume_cmd is not None:
            parts.append(self._drift(report, resume_cmd))
        parts += [self._timeline(report), self._spec(report), self._artifacts(report),
                  self._messages(report, payloads or {})]
        return (_HEAD.replace("{title}", self._t(f"{report.task_id}: {report.outcome.value}"))
                + "".join(parts) + f"</main><script>{_JS}</script></body></html>\n")

    # -- text ---------------------------------------------------------------

    def _t(self, text: str) -> str:
        """Line by line, so one hidden line doesn't blank a whole file."""
        return escape("\n".join(self._redact(line) for line in text.split("\n")))

    def _pre(self, text: str) -> str:
        return f"<pre tabindex='0'>{self._t(text)}</pre>"

    def _details(self, title: str, body: str, *, is_open: bool = False) -> str:
        return (f"<details{' open' if is_open else ''}><summary>{self._t(title)}</summary>"
                f"{body}</details>")

    def _list(self, title: str, items: tuple[str, ...]) -> str:
        if not items:
            return ""
        return f"<h3>{title}</h3><ul>" + "".join(f"<li>{self._t(i)}</li>" for i in items) + "</ul>"

    # -- sections -----------------------------------------------------------

    def _header(self, r: RunReport) -> str:
        tone, meaning = _MEANING[r.outcome]
        label = r.outcome.value
        caveats = result_caveats(r)
        if caveats and tone == "good":
            tone = "warn"                      # a caveated VERIFIED must not look unconditional
        if r.error is not None:
            tone, label = "bad", "ERROR"
            meaning = "An actor or the infrastructure failed, so this run has no result and isn't scored."
        facts = [
            ("Run", r.run_id), ("System", r.system), ("Rounds", str(len(r.rounds))),
            ("Holdout", _holdout(r.holdout)),
            ("Usage", f"{r.usage.llm_calls} calls, {r.usage.total_tokens:,} tokens, "
                      f"{r.usage.wall_clock_s:.1f}s"),
        ]
        if r.resumes:
            facts.append(("Resumed", f"{r.resumes} time(s) by a person; not scored"))
        why = "".join(f"<p><b>{name}:</b> {self._t(text)}</p>" for name, text in
                      (("Reason", r.halt_reason), ("Error", r.error)) if text)
        if caveats and r.error is None:
            why = ("<div class='caveats'><b>Read with care:</b><ul>"
                   + "".join(f"<li>{self._t(c)}</li>" for c in caveats) + "</ul></div>" + why)
        rows = "".join(f"<dt>{k}</dt><dd>{self._t(v)}</dd>" for k, v in facts)
        return (f"<header><h1>{self._t(r.task_id)}</h1>"
                f"<p><span class='badge {tone}'>{label}</span> {meaning}</p>{why}<dl>{rows}</dl></header>")

    def _drift(self, r: RunReport, resume_cmd: str) -> str:
        cards = []
        for choice, (label, before, after) in CHOICES.items():
            blocked = blocked_reason(choice, spec=r.spec, tests=r.tests, patch=r.final_patch)
            if blocked:
                action = f"<p class='muted'><b>Not available.</b> {escape(blocked)}</p>"
            else:
                cmd = escape(f"{resume_cmd} --choice {choice.value}", quote=True)
                action = (f"<code class='cmd'>{cmd}</code>"
                          f"<button type='button' data-cmd=\"{cmd}\">Copy command</button>")
            cards.append(f"<div class='choice'><h3>{choice.value}. {label}</h3>"
                         f"<p><b>First:</b> {before}</p><p><b>Then:</b> {after}</p>{action}</div>")
        return ("<section id='drift'><h2>What next?</h2><p>Pick one, copy its command and run it "
                "in the folder you started the run from. This page runs nothing itself.</p>"
                f"<div class='choices'>{''.join(cards)}</div>"
                "<p id='copied' role='status' aria-live='polite'></p></section>")

    def _timeline(self, r: RunReport) -> str:
        items = "".join(self._round(x) for x in r.rounds) or "<li>No round was completed.</li>"
        return f"<section><h2>Rounds</h2><ol class='timeline'>{items}</ol></section>"

    def _round(self, x: RoundRecord) -> str:
        ok = x.run is not None and tests_passed(x.run)
        tone = ("good" if ok and x.verdict is not None and x.verdict.verdict is Verdict.PASS
                else "bad" if x.run is not None and not tests_set_aside(x) else "warn")
        verdict = "no verdict"
        if x.verdict is not None:
            target = f" ({x.verdict.target.value})" if x.verdict.target else ""
            verdict = f"{x.verdict.verdict.value}{target}: {x.verdict.reason}"
        route = x.route.value if x.route is not None else "stopped: repeated patch"
        trace = ""
        if x.run is not None and x.run.trimmed_traceback:
            trace = self._details("pytest output", self._pre(x.run.trimmed_traceback), is_open=not ok)
        return (f"<li class='{tone}'><h3>Round {x.round_num}</h3><dl>"
                f"<dt>Tests</dt><dd>{_run(x.run)}</dd>"
                f"<dt>Logic Checker</dt><dd>{self._t(verdict)}</dd>"
                f"<dt>Next step</dt><dd>{escape(route)}</dd>"
                f"<dt>Patch hash</dt><dd><code>{escape(x.patch_sha256[:12])}</code></dd></dl>{trace}</li>")

    def _spec(self, r: RunReport) -> str:
        if r.spec is None:
            return "<section><h2>Spec</h2><p>The Planner produced no spec.</p></section>"
        s = r.spec
        return (f"<section><h2>Spec</h2><p>{self._t(s.summary)}</p>"
                + self._list("Requirements", s.requirements)
                + self._list("Acceptance criteria", s.acceptance_criteria)
                + self._list("Edge cases", s.edge_cases) + self._list("Assumptions", s.assumptions)
                + self._details(f"Interface: {s.interface.module_path}", self._pre(s.interface.source))
                + "</section>")

    def _artifacts(self, r: RunReport) -> str:
        out = ["<section><h2>Final patch and tests</h2>"]
        if r.final_patch is None:
            out.append("<p>No patch was produced.</p>")
        else:
            out.append(f"<p>{self._t(r.final_patch.rationale)}</p>")
            for c in r.final_patch.changes:
                out.append(f"<p>Deleted <code>{self._t(c.path)}</code></p>" if c.new_content is None
                           else self._details(c.path, self._pre(c.new_content)))
        if r.tests is not None:
            state = "frozen" if r.tests.frozen else "never frozen"
            out.append(self._details(f"{r.tests.test_path} ({state})", self._pre(r.tests.test_code)))
        return "".join(out) + "</section>"

    def _messages(self, r: RunReport, payloads: Mapping[str, Any]) -> str:
        rows = []
        for m in r.message_log:
            body = self._t(m.summary)
            if m.payload_ref in payloads:
                value = payloads[m.payload_ref]
                text = value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)
                body += self._details("payload", self._pre(text), is_open=True)
            clock = time.strftime("%H:%M:%S", time.localtime(m.ts))
            rows.append(f"<tr><td>{clock}</td><td>{m.round_num}</td><td>{self._t(m.sender)} → "
                        f"{self._t(m.recipient)}</td><td>{self._t(m.kind)}</td><td>{body}</td></tr>")
        table = ("<div class='scroll'><table><thead><tr><th>Time</th><th>Round</th><th>From → to</th>"
                 f"<th>Kind</th><th>Summary</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>")
        return ("<section><h2>Message log</h2>"
                + self._details(f"{len(rows)} messages", table, is_open=bool(payloads)) + "</section>")


def _run(run: TestRunResult | None) -> str:
    if run is None:
        return "not run"
    return (f"{'passed' if tests_passed(run) else 'failed'}: {run.passed} passed, {run.failed} failed, "
            f"{run.errors} errors{', timed out' if run.timed_out else ''} ({run.duration_s:.1f}s)")


def _holdout(h: HoldoutResult | None) -> str:
    if h is None or not h.ran:
        return "not run: this result rests on the run's own tests only"
    counts = f" ({h.run.passed} passed, {h.run.failed} failed, {h.run.errors} errors)" if h.run else ""
    return f"{'passed' if h.passed else 'failed'}{counts}"


_HEAD = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>{title}</title><style>
:root{color-scheme:light dark;--bg:#f7f7f8;--card:#fff;--ink:#1b1b1f;--dim:#5d5d66;--line:#dcdce2;--accent:#1b64be;--good:#0a7a1c;--warn:#8a5a00;--bad:#b3261e}
@media(prefers-color-scheme:dark){:root{--bg:#101012;--card:#1b1b1f;--ink:#ececf0;--dim:#a2a2ad;--line:#36363d;--accent:#84b9f3;--good:#5cc96d;--warn:#f0b64a;--bad:#f28b82}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
main{max-width:960px;margin:0 auto;padding:24px 16px}h1{margin:0;font-size:24px;overflow-wrap:anywhere}h2{margin:0 0 12px;font-size:18px}h3{margin:12px 0 4px;font-size:15px}
header,section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:20px;margin-bottom:16px}
.badge{display:inline-block;border:1px solid;border-radius:4px;padding:1px 8px;font-weight:700}.good{--tone:var(--good)}.warn{--tone:var(--warn)}.bad{--tone:var(--bad)}.badge{color:var(--tone)}.muted{color:var(--dim)}.caveats{border-left:4px solid var(--warn);padding:2px 10px;margin:8px 0}.caveats ul{margin:4px 0}
dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:2px 16px;margin:8px 0}dt{color:var(--dim)}dd{margin:0;overflow-wrap:anywhere}
.choices{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,380px),1fr));gap:12px}.choice{border:1px solid var(--line);border-radius:6px;padding:12px 16px}.choice h3{margin-top:0}.choice p{margin:4px 0}
.cmd{display:block;margin:8px 0;padding:8px;background:var(--bg);border-radius:4px;overflow-wrap:anywhere;user-select:all}
button{font:inherit;padding:6px 14px;border:1px solid var(--accent);border-radius:6px;background:none;color:var(--accent);cursor:pointer}button:focus-visible,summary:focus-visible,pre:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.timeline{list-style:none;margin:0;padding:0}.timeline>li{border-left:3px solid var(--tone,var(--line));padding:0 0 16px 16px}.timeline h3{margin-top:0}
pre{margin:8px 0;padding:12px;background:var(--bg);border-radius:4px;overflow:auto;max-height:480px;font:13px/1.45 ui-monospace,monospace}code{font-family:ui-monospace,monospace;font-size:13px}
summary{cursor:pointer}details{margin:6px 0}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;vertical-align:top;padding:4px 8px;border-bottom:1px solid var(--line)}th{color:var(--dim)}td:last-child{overflow-wrap:anywhere;min-width:260px}td:nth-child(3){white-space:nowrap}
</style></head><body><main>"""

# file:// pages may have no clipboard API, so fall back to a selected textarea.
_JS = """
document.querySelectorAll('button[data-cmd]').forEach(function(b){b.addEventListener('click',function(){
var cmd=b.dataset.cmd,out=document.getElementById('copied');
function say(ok){out.textContent=ok?'Copied: '+cmd:'Could not copy. Select the command and copy it by hand.';}
function old(){var t=document.createElement('textarea');t.value=cmd;document.body.appendChild(t);t.select();
var ok=false;try{ok=document.execCommand('copy');}catch(e){}t.remove();b.focus();say(ok);}
if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(cmd).then(function(){say(true);},old);}else{old();}
});});
"""
