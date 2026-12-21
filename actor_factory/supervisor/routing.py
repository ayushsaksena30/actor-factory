"""Pure routing rules (LLD §6.2, §6.3). No I/O, no LLM, no state changes."""

import re

from actor_factory.grading import classify_outcome, failed_tests, tests_passed
from actor_factory.schemas import CheckerVerdict, ResourceUsage, Route, TestRunResult, VerdictTarget
from actor_factory.supervisor.guards import GuardrailPolicy

__all__ = ["classify_outcome", "decide_next", "repair_or_stop", "set_aside_tests", "tests_passed"]

MAX_SET_ASIDE_SHARE = 0.1
"""At most this share of the suite may be set aside. Above it, the suite as a
whole is in doubt and a person should look."""


def decide_next(run: TestRunResult, verdict: CheckerVerdict, next_round: int,
                usage: ResourceUsage, policy: GuardrailPolicy) -> Route:
    """The routing table; the first matching rule wins."""
    if verdict.target is VerdictTarget.TESTS:
        return Route.TO_GRADER if set_aside_tests(run, verdict) else Route.ESCALATE_TESTS
    if tests_passed(run) and verdict.target is None:       # target None <=> PASS
        return Route.TO_GRADER
    return repair_or_stop(next_round, usage, policy)


def set_aside_tests(run: TestRunResult, verdict: CheckerVerdict) -> tuple[str, ...]:
    """The failing tests that don't count because the Logic Checker showed they
    contradict the spec (`gate_verdict` has checked that it cites a rule).

    All or nothing: empty unless the reason names every failing test, nothing
    else went wrong, and they are only a small share of the suite. The frozen
    suite isn't changed.
    """
    if (verdict.target is not VerdictTarget.TESTS or run.exit_code != 1 or run.timed_out
            or run.errors or not 0 < run.failed <= MAX_SET_ASIDE_SHARE * (run.passed + run.failed)):
        return ()
    names = failed_tests(run)
    return names if set(names) <= set(re.findall(r"\w+", verdict.reason)) else ()


def repair_or_stop(next_round: int, usage: ResourceUsage, policy: GuardrailPolicy) -> Route:
    """After a failed round: another repair, if the limits allow one."""
    if not policy.within_budget(usage):
        return Route.HALT_BUDGET
    if not policy.within_round_limit(next_round):
        return Route.GRADE_AT_CAP
    return Route.REPAIR
