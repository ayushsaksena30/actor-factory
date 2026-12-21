"""Pure routing rules (LLD §6.2, §6.3). No I/O, no LLM, no state changes."""

from actor_factory.grading import classify_outcome, tests_passed
from actor_factory.schemas import CheckerVerdict, ResourceUsage, Route, TestRunResult, VerdictTarget
from actor_factory.supervisor.guards import GuardrailPolicy

__all__ = ["classify_outcome", "decide_next", "repair_or_stop", "tests_passed"]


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
