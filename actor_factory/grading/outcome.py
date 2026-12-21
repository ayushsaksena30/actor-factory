"""What counts as passing, and how a finished run is classified (LLD §6.3).

Pure functions, shared by the Supervisor and the single-agent baseline.
"""

import re

from actor_factory.schemas import HoldoutResult, Route, RunOutcome, TestRunResult

__all__ = ["classify_outcome", "failed_tests", "tests_passed"]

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
