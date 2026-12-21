"""The four ways a person can continue a run that wasn't verified (LLD §7.3)."""

from actor_factory.schemas import DriftChoice, PatchArtifact, StructuredSpec, TestSuiteArtifact

__all__ = ["CHOICES", "blocked_reason"]

CHOICES: dict[DriftChoice, tuple[str, str, str]] = {
    DriftChoice.PATCH_CODE: (
        "Patch the code",
        "Optional: write advice for the Builder in note.md, next to this report.",
        "The Builder gets one more round against the same frozen tests."),
    DriftChoice.UPDATE_SPEC: (
        "Update the spec",
        "Edit spec.md, next to this report.",
        "The run starts again from planning, with new tests."),
    DriftChoice.INSPECT_TRACE: (
        "Inspect the trace",
        "Nothing to prepare.",
        "This report is rebuilt with every message payload included. The run doesn't change."),
    DriftChoice.WRITE_MANUAL_FIX: (
        "Write the fix by hand",
        "Edit the files in workspace/, next to this report.",
        "Your version is tested, checked and graded once. The Builder isn't called."),
}
"""choice -> (label, what the person does first, what the resume does)."""


def blocked_reason(choice: DriftChoice, *, spec: StructuredSpec | None,
                   tests: TestSuiteArtifact | None, patch: PatchArtifact | None) -> str | None:
    """Why this choice can't continue the run, or None if it can."""
    if choice in (DriftChoice.UPDATE_SPEC, DriftChoice.INSPECT_TRACE):
        return None
    if spec is None or patch is None or tests is None or not tests.frozen:
        return ("The run stopped before it had both a patch and a frozen test suite. "
                "Use choice 2 instead.")
    return None
