"""Pure routing rules (LLD §6.2, §6.3). No I/O, no LLM, no state changes."""

from actor_factory.schemas import (
    CheckerVerdict, HoldoutResult, ResourceUsage, Route, RunOutcome, TestRunResult, VerdictTarget,
)
from actor_factory.supervisor.guards import GuardrailPolicy

__all__ = ["classify_outcome", "decide_next", "repair_or_stop", "tests_passed"]


def tests_passed(run: TestRunResult) -> bool:
    """Exit code 0 is not enough: an all-skipped suite, or code that calls
    `os._exit(0)`, is green with nothing passed."""
    return run.green and run.passed >= 1


def decide_next(run: TestRunResult, verdict: CheckerVerdict, next_round: int,
                usage: ResourceUsage, policy: GuardrailPolicy) -> Route:
    """The routing table; the first matching rule wins."""
    if verdict.target is VerdictTarget.TESTS:
        return Route.ESCALATE_TESTS
    if tests_passed(run) and verdict.target is None:       # target None <=> PASS
        return Route.TO_GRADER
    return repair_or_stop(next_round, usage, policy)


def repair_or_stop(next_round: int, usage: ResourceUsage, policy: GuardrailPolicy) -> Route:
    """After a failed round: another repair, if the limits allow one."""
    if not policy.within_budget(usage):
        return Route.HALT_BUDGET
    if not policy.within_round_limit(next_round):
        return Route.GRADE_AT_CAP
    return Route.REPAIR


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
