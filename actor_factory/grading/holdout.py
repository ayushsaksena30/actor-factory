"""HoldoutGrader: runs the hidden, human-written tests on the final patch."""

from dataclasses import replace

from actor_factory.grading.outcome import tests_passed
from actor_factory.sandbox import PytestSandboxRunner
from actor_factory.schemas import HoldoutResult, PatchArtifact, RunConfig, StagedWorkspace

__all__ = ["HOLDOUT_TEST_PATH", "HoldoutGrader"]

HOLDOUT_TEST_PATH = "tests/test_holdout.py"


class HoldoutGrader:
    """Uses the same sandbox as the loop. The result holds only counts, because
    pytest's failure output quotes the hidden tests."""

    def __init__(self, config: RunConfig) -> None:
        self._runner = PytestSandboxRunner(config, test_path=HOLDOUT_TEST_PATH)

    def grade(self, staged_files: StagedWorkspace, patch: PatchArtifact,
              holdout_tests: str) -> HoldoutResult:
        run = self._runner.execute(staged_files, patch, holdout_tests)
        run = replace(run, trimmed_traceback="(holdout output withheld)")
        return HoldoutResult(ran=True, passed=tests_passed(run), run=run)
