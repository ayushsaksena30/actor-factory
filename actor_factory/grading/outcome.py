"""What counts as passing, and how a finished run is classified (LLD §6.3).

Pure functions, shared by the Supervisor and the single-agent baseline.
"""

import re

from actor_factory.schemas import (
    HoldoutResult,
    RoundRecord,
    Route,
    RunOutcome,
    RunReport,
    TestRunResult,
)

__all__ = ["classify_outcome", "failed_tests", "result_caveats", "tests_passed", "tests_set_aside"]

_FAILED = re.compile(r"^FAILED \S+?\.py::(?:\w+::)*(\w+)", re.MULTILINE)


def tests_passed(run: TestRunResult) -> bool:
    """Exit code 0 is not enough: an all-skipped suite, or code that calls
    `os._exit(0)`, is green with nothing passed."""
    return run.green and run.passed >= 1


def failed_tests(run: TestRunResult) -> tuple[str, ...]:
    """Function names of the failing tests, once each. Empty if they aren't all
    known, e.g. because the output was trimmed or tests errored or timed out."""
    names = _FAILED.findall(run.trimmed_traceback)
    if run.errors or run.timed_out or not names or len(names) != run.failed:
        return ()
    return tuple(dict.fromkeys(names))


def classify_outcome(route: Route | None, holdout: HoldoutResult | None) -> RunOutcome:
    """Map how the loop ended to an outcome. `route=None` means a repeated patch
    stopped the run before routing."""
    holdout_passed = holdout.passed if holdout is not None else None
    match route:
        case None:
            return RunOutcome.HALTED_CYCLE
        case Route.HALT_BUDGET:
            return RunOutcome.HALTED_BUDGET
        case Route.ESCALATE_TESTS:
            return RunOutcome.DRIFT_ESCALATED
        case Route.TO_GRADER:
            return RunOutcome.WRONG_BUT_GREEN if holdout_passed is False else RunOutcome.VERIFIED
        case Route.GRADE_AT_CAP:
            return RunOutcome.DRIFT_ESCALATED if holdout_passed else RunOutcome.GENUINE_FAILURE
        case _:
            raise ValueError(f"{route} does not end a run")


def tests_set_aside(round_: RoundRecord) -> bool:
    """The round went on to grading although some of its own tests failed,
    because the Logic Checker set them aside as contradicting the spec."""
    return round_.route is Route.TO_GRADER and round_.run is not None and not tests_passed(round_.run)


def result_caveats(report: RunReport) -> tuple[str, ...]:
    """Plain-language limits on what the outcome proves, so a VERIFIED (or any
    other outcome) isn't read as more than it is. Empty when there are none."""
    caveats = []
    last = report.rounds[-1] if report.rounds else None
    if last is not None and tests_set_aside(last):
        caveats.append(f"{last.run.failed} failing test(s) of the run's own suite were set aside as "
                       "contradicting the spec before grading, so not every generated test passed.")
    if report.holdout is None or not report.holdout.ran:
        caveats.append("No holdout tests were run, so this result rests on the run's own tests "
                       "and the Logic Checker only.")
    return tuple(caveats)
