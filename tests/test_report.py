"""ReportExporter: content, escaping, redaction and the drift choices."""

import re
from html.parser import HTMLParser

import pytest

from actor_factory.report import ReportExporter
from actor_factory.schemas import (
    CheckerVerdict, FileChange, HoldoutResult, InterfaceContract, MessageRecord, PatchArtifact,
    ResourceUsage, RoundRecord, Route, RunOutcome, RunReport, StructuredSpec, TaskMode,
    TestRunResult, TestSuiteArtifact, Verdict, VerdictTarget,
)
from actor_factory.supervisor.log import Redactor

CMD = "python -m actor_factory resume r1"
EVIL = "<script>alert('x')</script>"
RED = TestRunResult(green=False, exit_code=1, passed=1, failed=2, errors=0, timed_out=False,
                    duration_s=0.5, trimmed_traceback=f"E  assert 1 == 2 {EVIL}")
GREEN = TestRunResult(green=True, exit_code=0, passed=3, failed=0, errors=0, timed_out=False,
                      duration_s=0.5, trimmed_traceback="3 passed")


def report(**overrides) -> RunReport:
    base = dict(
        run_id="r1", task_id="merge", system="actor_factory", outcome=RunOutcome.GENUINE_FAILURE,
        spec=StructuredSpec(task_id="merge", mode=TaskMode.FEATURE, summary=f"Merge {EVIL}",
                            requirements=("R1: merge lists",), acceptance_criteria=(), edge_cases=(),
                            interface=InterfaceContract("m.py", "def merge(xs): ...", False)),
        rounds=(
            RoundRecord(1, "a" * 64, RED, CheckerVerdict(Verdict.FAIL, VerdictTarget.CODE, "R1 is violated."),
                        Route.REPAIR),
            RoundRecord(2, "b" * 64, GREEN, CheckerVerdict(Verdict.PASS, None, "R1 holds."), Route.TO_GRADER),
            RoundRecord(3, "c" * 64, None, None, None)),
        final_patch=PatchArtifact(3, (FileChange("m.py", "def merge(xs): return xs\n"),
                                      FileChange("old.py", None)), "Because.", "c" * 64),
        tests=TestSuiteArtifact("tests/test_generated.py", "def test_m(): ...\n", "r", frozen=True),
        holdout=None, usage=ResourceUsage(input_tokens=1000, output_tokens=234, llm_calls=5, wall_clock_s=9),
        message_log=(MessageRecord(1, 0.0, "builder", "supervisor", "build", 1, "patch: m.py",
                                   "payloads/0001_build.json"),),
        halt_reason="round 3 repeated an earlier patch")
    return RunReport(**{**base, **overrides})


def render(r: RunReport, cmd: str | None = CMD, **kwargs) -> str:
    return ReportExporter(Redactor(environ={})).render_html(r, cmd, **kwargs)


class Page(HTMLParser):
    """Collects tags, checks nesting and gathers the copy commands."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.stack, self.tags, self.commands, self.urls = [], [], [], []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs) -> None:
        self.tags.append(tag)
        attrs = dict(attrs)
        self.urls += [attrs[k] for k in ("src", "href") if k in attrs]
        if "data-cmd" in attrs:
            self.commands.append(attrs["data-cmd"])
        if tag not in ("meta", "br"):
            self.stack.append(tag)

    def handle_endtag(self, tag) -> None:
        assert self.stack.pop() == tag


def test_page_is_self_contained_and_well_formed() -> None:
    html = render(report())
    page = Page(html)
    assert html.startswith("<!DOCTYPE html>") and page.stack == []
    assert page.urls == [] and "link" not in page.tags and "@import" not in html
    assert not re.search(r"https?://", html)
    assert "default-src 'none'" in html


def test_timeline_shows_verdicts_tracebacks_and_routes() -> None:
    html = render(report())
    for text in ("Round 1", "failed: 1 passed, 2 failed", "FAIL (code): R1 is violated.",
                 "E  assert 1 == 2", "PASS: R1 holds.", "to_grader", "stopped: repeated patch",
                 "aaaaaaaaaaaa", "round 3 repeated an earlier patch", "1,234 tokens",
                 "R1: merge lists", "def merge(xs): return xs", "Deleted <code>old.py", "frozen"):
        assert text in html, text


def test_run_content_is_escaped() -> None:
    html = render(report())
    assert EVIL not in html and "&lt;script&gt;" in html
    assert Page(html).tags.count("script") == 1                  # only the page's own


def test_four_choices_each_copy_their_command() -> None:
    page = Page(render(report(), CMD + " --runs-dir 'my \"runs\"'"))
    assert page.commands == [f"{CMD} --runs-dir 'my \"runs\"' --choice {n}" for n in (1, 2, 3, 4)]


def test_no_drift_ui_without_a_resume_command() -> None:
    html = render(report(outcome=RunOutcome.VERIFIED, halt_reason=None), None)
    assert "id='drift'" not in html and Page(html).commands == []
    assert "rests on the run&#x27;s own tests only" in html


def test_choices_that_need_frozen_tests_are_unavailable_without_them() -> None:
    r = report(tests=TestSuiteArtifact("t.py", "def (", "r"), rounds=())
    html = render(r)
    assert Page(html).commands == [f"{CMD} --choice 2", f"{CMD} --choice 3"]
    assert html.count("Not available.") == 2 and "No round was completed." in html


def test_payloads_are_included_only_when_given() -> None:
    assert "PAYLOAD_MARK" not in render(report())
    html = render(report(), payloads={"payloads/0001_build.json": {"x": "PAYLOAD_MARK"}})
    assert "PAYLOAD_MARK" in html


def test_secrets_and_holdout_lines_are_redacted_line_by_line(monkeypatch) -> None:
    holdout = "def test_h():\n    assert merge([9, 8]) == [8, 9]\n"
    code = "x = 1\nassert merge([9, 8]) == [8, 9]\nkey = 'hunter2hunter2'\n"
    r = report(final_patch=PatchArtifact(1, (FileChange("m.py", code),), "r", ""),
               holdout=HoldoutResult(ran=True, passed=False, run=RED))
    html = ReportExporter(Redactor(holdout, environ={"MY_TOKEN": "hunter2hunter2"})).render_html(r, None)
    assert "merge([9, 8])" not in html and "hunter2" not in html
    assert "x = 1" in html and "[redacted: holdout]" in html and "failed (1 passed, 2 failed" in html

    monkeypatch.setenv("SOME_API_KEY", "default-redacts-this")
    r = report(halt_reason="saw default-redacts-this")
    assert "default-redacts-this" not in ReportExporter().render_html(r, None)


def test_errored_run_is_not_presented_as_a_result() -> None:
    html = render(report(error="LLMError: login expired"))
    assert ">ERROR</span>" in html and "login expired" in html and ">GENUINE_FAILURE</span>" not in html


@pytest.mark.parametrize("outcome", list(RunOutcome))
def test_every_outcome_renders(outcome) -> None:
    assert f">{outcome.value}</span>" in render(report(outcome=outcome))


SET_ASIDE = TestRunResult(green=False, exit_code=1, passed=19, failed=1, errors=0, timed_out=False,
                          duration_s=0.5, trimmed_traceback="FAILED tests/test_generated.py::test_wrong")
HOLDOUT_OK = HoldoutResult(ran=True, passed=True, run=GREEN)


def verified(*, last_run: TestRunResult, holdout: HoldoutResult | None) -> RunReport:
    rnd = RoundRecord(1, "a" * 64, last_run, CheckerVerdict(Verdict.PASS, None, "R1 holds."), Route.TO_GRADER)
    return report(outcome=RunOutcome.VERIFIED, rounds=(rnd,), holdout=holdout, halt_reason=None)


@pytest.mark.parametrize("last_run, holdout, expected", [
    (GREEN, HOLDOUT_OK, ()),
    (SET_ASIDE, HOLDOUT_OK, ("were set aside",)),
    (GREEN, None, ("No holdout tests were run",)),
    (SET_ASIDE, None, ("were set aside", "No holdout tests were run")),
])
def test_a_caveated_verified_is_flagged_and_never_shown_as_plain_good(last_run, holdout, expected) -> None:
    from actor_factory.grading import result_caveats

    r = verified(last_run=last_run, holdout=holdout)
    caveats = result_caveats(r)
    assert len(caveats) == len(expected)
    assert all(e in c for e, c in zip(expected, caveats, strict=True))
    html = render(r)
    badge = re.search(r"<span class='badge (\w+)'>VERIFIED</span>", html).group(1)
    assert badge == ("warn" if expected else "good")
    assert ("Read with care" in html) is bool(expected)
    for e in expected:
        assert e in html
