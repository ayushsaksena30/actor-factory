"""Holdout grading and final outcome classification (LLD §6.3)."""

from actor_factory.grading.holdout import HOLDOUT_TEST_PATH, HoldoutGrader
from actor_factory.grading.outcome import (
    classify_outcome,
    failed_tests,
    result_caveats,
    tests_passed,
    tests_set_aside,
)

__all__ = ["HOLDOUT_TEST_PATH", "HoldoutGrader", "classify_outcome", "failed_tests", "result_caveats",
           "tests_passed", "tests_set_aside"]
