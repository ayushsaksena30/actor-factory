"""Run logging (LLD §7.2).

`MessageLog` is the append-only record of one run: `runs/<run_id>/messages.jsonl`
plus one file per large payload. Every record can also be mirrored to a
`RunLogDir`, the human-facing log written to `./logs/<YYYY-MM-DD_HH-MM-SS>/`:

    run.log            every event, in order, one readable line each
    events.jsonl       the same events as JSON objects
    summary.json       outcome and per-actor totals (written by `finish`)
    agents/<role>.log  the lines that involve one role

The same lines go to the terminal only when `RunConfig.stream_logs` is set.
Summaries and previews pass through a `Redactor` first, so holdout test lines
and secret environment values never reach the console or these files.

On a colour terminal the stream gets docker-compose-style ANSI colours: one
per role tag, dim round dividers, and marked error and DONE lines. Colour is
used only when the stream is a TTY, `NO_COLOR` is unset and `TERM` isn't
`dumb`. The files never contain escape codes: they are always written plain,
and escape sequences already present in summaries are stripped first.

`runs/<run_id>/` is kept for resume, so it holds real code. Secret
environment values and token-shaped strings are still masked there: in
payloads and summaries here, and via `redact_json` in state.json and
report.json (holdout text never reaches runs/ in the first place).
"""

import json
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, TextIO

from actor_factory.schemas import MessageRecord, RoleSetting, RunReport

__all__ = ["ROLES", "MessageLog", "Redactor", "RunLogDir", "redact_json", "redacted_json",
           "stream_supports_color"]

ROLES = ("supervisor", "planner", "builder", "tester", "checker", "sandbox", "grader")
TAG_WIDTH = 11
PREVIEW_CHARS = 140

_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH", re.I)
_SHARED_PREFIXES = ("import ", "from ", "def ", "async def ", "class ", "@", "#")
_SECRET_SHAPE = re.compile(r"\b(?:sk-ant-[\w-]{8,}|sk-[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,})")

# Live-stream colours (SGR codes). The grader uses a 256-colour orange so that
# seven roles stay distinct without red, which is kept for errors.
ROLE_COLORS = {
    "supervisor": "1", "planner": "35", "builder": "36", "tester": "33",
    "checker": "34", "sandbox": "32", "grader": "38;5;208",
}
_DIM, _BOLD, _RED, _GREEN, _YELLOW, _RESET = "2", "1", "1;31", "1;32", "1;33", "\x1b[0m"
_ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-_])?")
# The same sequences as they appear inside JSON-encoded previews.
_JSON_ESCAPES = re.compile(r"\\u001[bB](?:\[[0-?]*[ -/]*[@-~]|\][^\\]*(?:\\u0007)?)?")
_TAGGED = re.compile(r"^(\[\d\d:\d\d:\d\d\] \[R\d+\] )\[([A-Z ]+)\] (.*)$")


def stream_supports_color(stream: TextIO | None, environ: Mapping[str, str] | None = None) -> bool:
    """True only for a TTY stream with `NO_COLOR` unset and `TERM` not `dumb`."""
    env = os.environ if environ is None else environ
    if stream is None or "NO_COLOR" in env or env.get("TERM") == "dumb":
        return False
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError, OSError):        # no isatty, or a closed stream
        return False


def _sgr(code: str, text: str) -> str:
    return f"\x1b[{code}m{text}{_RESET}"


def _strip_escapes(text: str) -> str:
    return _JSON_ESCAPES.sub("", _ESCAPES.sub("", text))


class MessageLog:
    """Written only by the Supervisor's thread, so `seq` is a total order.

    Each record is on disk before `append` returns. Reopening a run directory
    continues its sequence. With a `mirror`, each record is also passed on.
    Summaries and payloads are saved through `redact`; the default masks
    secret environment values and token-shaped strings (no holdout lines:
    that would replace whole payload strings, and runs/ never sees the holdout).
    """

    def __init__(self, run_dir: Path, mirror: "RunLogDir | None" = None,
                 redact: Callable[[str], str] | None = None) -> None:
        self.run_dir = run_dir
        self._redact = redact or Redactor()
        self.path = run_dir / "messages.jsonl"
        self.mirror = mirror
        (run_dir / "payloads").mkdir(parents=True, exist_ok=True)
        self._records: list[MessageRecord] = []
        if self.path.exists():
            with self.path.open(encoding="utf-8") as fh:
                self._records = [MessageRecord.from_json(line) for line in fh]

    @property
    def records(self) -> tuple[MessageRecord, ...]:
        return tuple(self._records)

    def append(self, sender: str, recipient: str, kind: str, round_num: int,
               summary: str, payload: Any = None, *, status: str = "info",
               tokens: int | None = None, duration_s: float | None = None,
               preview: str | None = None) -> MessageRecord:
        """`payload` is any JSON-serialisable value, stored in its own file.

        The keyword arguments only feed the mirror. `preview` is a one-line
        prompt summary for requests; replies are previewed from `payload`.
        """
        seq = len(self._records) + 1
        ref = None
        summary = self._redact(summary)
        if payload is not None:
            payload = redact_json(payload, self._redact)
            ref = f"payloads/{seq:04d}_{kind}.json"
            (self.run_dir / ref).write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        rec = MessageRecord(seq=seq, ts=time.time(), sender=sender, recipient=recipient,
                            kind=kind, round_num=round_num,
                            summary=" ".join(summary.split()), payload_ref=ref)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(rec.to_json() + "\n")
        self._records.append(rec)
        if self.mirror is not None:
            if preview is None and payload is not None and status == "ok":   # actor replies
                preview = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            self.mirror.record(rec, status=status, tokens=tokens, duration_s=duration_s,
                               preview=preview)
        return rec


class Redactor:
    """Masks secret environment values, token-shaped strings and holdout text."""

    def __init__(self, holdout: str | None = None,
                 environ: Mapping[str, str] | None = None) -> None:
        env = os.environ if environ is None else environ
        self._secrets = sorted({v for k, v in env.items() if _SECRET_NAME.search(k) and len(v) >= 8},
                               key=len, reverse=True)
        # Imports and `def test_...` lines are shared with the visible suite;
        # the bodies (assertions, fixtures' data) are what must stay hidden.
        lines = {ln.strip() for ln in (holdout or "").splitlines()}
        lines = {ln for ln in lines if len(ln) >= 12 and not ln.startswith(_SHARED_PREFIXES)}
        self._holdout = lines | {json.dumps(ln)[1:-1] for ln in lines}

    def __call__(self, text: str) -> str:
        if any(line in text for line in self._holdout):
            return "[redacted: holdout]"
        for value in self._secrets:
            text = text.replace(value, "[redacted]")
        return _SECRET_SHAPE.sub("[redacted]", text)


def redact_json(value: Any, redact: Callable[[str], str]) -> Any:
    """`value` (plain JSON types) with `redact` applied to every string in it.

    Keys and structure are kept, so the result still loads as the same schema."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, Mapping):
        return {k: redact_json(v, redact) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_json(v, redact) for v in value]
    return value


def redacted_json(record: Any) -> str:
    """A schema record as indented JSON for runs/, with secrets masked."""
    return json.dumps(redact_json(record.to_dict(), Redactor()), indent=2, ensure_ascii=False,
                      allow_nan=False)


class RunLogDir:
    """The `./logs/<timestamp>/` folder of one run, plus the optional terminal stream."""

    def __init__(self, path: Path, *, redact: Redactor, stream: TextIO | None = None,
                 previews: bool = False, settings: Iterable[RoleSetting] = (),
                 color: bool | None = None) -> None:
        """`color=None` decides by `stream_supports_color(stream)`; files are always plain."""
        self.path = path
        self._color = stream_supports_color(stream) if color is None else color and stream is not None
        self._settings = {s.role: s for s in settings}
        self._redact = redact
        self._stream = stream
        self._previews = previews
        self._round: int | None = None
        self._pending: set[str] = set()
        self._totals = {role: {"calls": 0, "tokens": 0, "duration_s": 0.0} for role in ROLES}
        (path / "agents").mkdir(parents=True, exist_ok=True)
        for name in ("run.log", "events.jsonl", *(f"agents/{r}.log" for r in ROLES)):
            (path / name).touch()

    @classmethod
    def create(cls, logs_dir: str | Path, *, redact: Redactor, stream: TextIO | None = None,
               previews: bool = False, header: Mapping[str, Any] = {},
               settings: Iterable[RoleSetting] = (), color: bool | None = None) -> "RunLogDir":
        """Make `<logs_dir>/<YYYY-MM-DD_HH-MM-SS>/`; a suffix keeps runs in the same second apart."""
        base = Path(logs_dir).resolve()
        base.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        for n in range(1, 1000):
            path = base / (stamp if n == 1 else f"{stamp}_{n}")
            try:
                path.mkdir()
                break
            except FileExistsError:
                continue
        else:
            raise FileExistsError(f"too many runs in {base} at {stamp}")
        log = cls(path, redact=redact, stream=stream, previews=previews, settings=settings,
                  color=color)
        for key, value in header.items():
            log._write(f"# {key}: {redact(str(value))}", ())
        return log

    def record(self, rec: MessageRecord, *, status: str = "info", tokens: int | None = None,
               duration_s: float | None = None, preview: str | None = None) -> None:
        if rec.round_num != self._round:
            self._round = rec.round_num
            title = "Planning" if rec.round_num == 0 else f"Round {rec.round_num}"
            self._write(f"{'─' * 12} {title} {'─' * 12}", ())

        if rec.kind.endswith("_request"):
            actor, arrow = rec.recipient, "||" if self._pending else "->"
            self._pending.add(rec.recipient)
        elif rec.kind == "state":
            actor, arrow = "supervisor", "··"
        elif rec.kind == "error":
            actor, arrow = "supervisor", "!!"
            self._pending.clear()
        else:
            actor, arrow = rec.sender, "<-"
            self._pending.discard(rec.sender)
            if status != "info" and actor in self._totals and actor != "supervisor":
                t = self._totals[actor]
                t["calls"] += 1
                t["tokens"] += tokens or 0
                t["duration_s"] += duration_s or 0.0

        summary = _strip_escapes(self._redact(rec.summary))
        roles = {actor, rec.sender, rec.recipient} & set(ROLES)
        self._write(self._line(rec.ts, rec.round_num, actor, f"{arrow} {summary}"), roles)
        if self._previews and preview:
            label = "prompt" if rec.kind.endswith("_request") else "reply"
            self._write(f"{'':>{17 + TAG_WIDTH}}┆ {label}: {self._preview(preview)}", roles)
        event = {"seq": rec.seq, "ts": rec.ts, "round": rec.round_num, "actor": actor,
                 "from": rec.sender, "to": rec.recipient, "kind": rec.kind, "status": status,
                 "tokens": tokens, "duration_s": duration_s, "summary": summary}
        if (setting := self._settings.get(actor)) is not None:
            event |= {"model": setting.model_id, "effort": setting.effort}
        with (self.path / "events.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")

    def finish(self, report: RunReport, *, runs_dir: Path | None = None) -> dict[str, Any]:
        """Write summary.json and the DONE line; returns the summary."""
        usage = report.usage
        self._totals["supervisor"]["duration_s"] = usage.wall_clock_s
        reason = self._redact(report.halt_reason) if report.halt_reason else None
        summary = {
            "run_id": report.run_id, "task_id": report.task_id, "system": report.system,
            "outcome": report.outcome.value, "is_scored": report.is_scored,
            "error": self._redact(report.error) if report.error else None,
            "halt_reason": reason,
            "drift_reason": reason if report.outcome.value == "DRIFT_ESCALATED" else None,
            "rounds": len(report.rounds), "resumes": report.resumes,
            "models": {s.role: {"model": s.model_id, "effort": s.effort} for s in report.role_settings},
            "holdout": (None if report.holdout is None
                        else {"ran": report.holdout.ran, "passed": report.holdout.passed}),
            "usage": {"llm_calls": usage.llm_calls, "total_tokens": usage.total_tokens,
                      "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                      "checker_tokens": usage.checker_tokens, "wall_clock_s": usage.wall_clock_s},
            "actors": {r: {**t, "duration_s": round(t["duration_s"], 3)}
                       for r, t in self._totals.items()},
            "runs_dir": str(runs_dir) if runs_dir is not None else None,
        }
        (self.path / "summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        tail = (f"NOT SCORED · {summary['error']}" if report.error
                else f"{len(report.rounds)} round(s) · {usage.llm_calls} calls · "
                     f"{usage.total_tokens} tokens · {usage.wall_clock_s:.1f}s")
        if reason and not report.error:
            tail += f" · {reason}"
        self._write(self._line(time.time(), self._round or 0, "supervisor",
                               f"DONE {report.outcome.value} · {tail}"), ("supervisor",))
        return summary

    # -- output -------------------------------------------------------------

    @staticmethod
    def _line(ts: float, round_num: int, actor: str, text: str) -> str:
        clock = time.strftime("%H:%M:%S", time.localtime(ts))
        return f"[{clock}] [R{round_num}] [{actor.upper():<{TAG_WIDTH}}] {text}"

    def _preview(self, text: str) -> str:
        flat = _strip_escapes(self._redact(" ".join(text.split())))
        return flat if len(flat) <= PREVIEW_CHARS else flat[:PREVIEW_CHARS - 1] + "…"

    def _paint(self, line: str) -> str:
        """The ANSI-coloured terminal form of one plain log line."""
        if line.startswith("─"):
            return _sgr(_DIM, line)                              # round divider
        if line.startswith("#") or "┆ " in line:
            return _sgr(_DIM, line)                              # header and previews
        m = _TAGGED.match(line)
        if m is None:
            return line
        prefix, tag, text = m.groups()
        code = ROLE_COLORS.get(tag.strip().lower(), "")
        painted_tag = _sgr(code, f"[{tag}]") if code else f"[{tag}]"
        if text.startswith("!! "):
            text = _sgr(_RED, "!!") + _sgr("31", text[2:])
        elif text.startswith("DONE "):
            outcome, _, rest = text[5:].partition(" ")
            mark = _GREEN if outcome == "VERIFIED" else _YELLOW
            if "NOT SCORED" in rest:
                mark = _RED
            text = _sgr(_BOLD, "DONE") + " " + _sgr(mark, outcome) + (" " + rest if rest else "")
        return f"{_sgr(_DIM, prefix.rstrip())} {painted_tag} {text}"

    def _write(self, line: str, roles: Any) -> None:
        line = _strip_escapes(line)
        with (self.path / "run.log").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        for role in roles:
            with (self.path / "agents" / f"{role}.log").open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        if self._stream is not None:
            print(self._paint(line) if self._color else line, file=self._stream, flush=True)
