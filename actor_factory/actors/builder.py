"""Builder: StructuredSpec + existing code (+ repair feedback) -> PatchArtifact."""

from actor_factory.actors.base import (
    STRING, STRINGS, RoleActor, RoleOutputError, RoleReply, object_schema, render_context,
)
from actor_factory.actors.llm import LLMClient
from actor_factory.schemas import (
    ContextBundle, FileChange, PatchArtifact, RepairFeedback, StructuredSpec,
)

__all__ = ["BuilderActor"]


class BuilderActor(RoleActor):
    """Remembers its own cumulative changes, because feedback carries only failures.

    Every returned patch is relative to the original files: new changes are
    laid over earlier ones, so a repair may return just the files it touches.
    """

    role = "builder"
    system = """\
You are the Builder in a code repair and feature pipeline. Write the code that satisfies the spec and its interface contract.

- In "repair" mode, fix the existing files with the smallest sensible change. In "feature" mode, add the functionality.
- Put the interface at interface.module_path with exactly the given names and signatures.
- changes: every file you create or edit, with its full new content and a workspace-relative path.
- deleted_paths: files to delete. Usually empty.
- Use only the standard library and modules in the existing files.
- Do not write tests; a separate Tester owns them. Do not touch pytest configuration (conftest.py, pytest.ini, ...) unless the spec requires it.
- If there is feedback, fix its root cause in your previous changes. Never special-case test inputs. If a review finding quotes the original spec or a docstring, the quote overrules the structured spec.
- rationale: at most two sentences."""
    schema = object_schema(
        changes={"type": "array", "items": object_schema(path=STRING, new_content=STRING)},
        deleted_paths=STRINGS,
        rationale=STRING,
    )

    def __init__(self, llm: LLMClient) -> None:
        super().__init__(llm)
        self._changes: dict[str, str | None] = {}

    def build(self, spec: StructuredSpec, context_bundle: ContextBundle,
              feedback: RepairFeedback | None) -> RoleReply[PatchArtifact]:
        parts = [f"<spec>\n{spec.to_json()}\n</spec>",
                 f"<existing_files>\n{render_context(context_bundle)}\n</existing_files>"]
        if feedback is not None:
            parts.append(f"<your_previous_changes>\n{self._render_changes()}\n</your_previous_changes>")
            if feedback.trimmed_traceback is not None:
                parts.append(f"<test_failure>\n{feedback.trimmed_traceback}\n</test_failure>")
            if feedback.checker_reason is not None:
                parts.append(f"<review_finding>\n{feedback.checker_reason}\n</review_finding>")
        data, usage = self._ask("\n\n".join(parts))

        try:
            new = {c["path"]: c["new_content"] for c in data["changes"]}
            new |= dict.fromkeys(data["deleted_paths"])
        except (KeyError, TypeError) as exc:
            raise RoleOutputError(f"builder: malformed changes: {exc!r}") from None
        merged = self._changes | new
        patch = self._decode(PatchArtifact, {
            "round_num": feedback.next_round if feedback is not None else 1,
            "changes": [{"path": p, "new_content": c} for p, c in merged.items()],
            "rationale": data["rationale"],
            "ast_sha256": "",              # filled in by the Supervisor
        })
        self._changes = merged
        return RoleReply(patch, usage)

    def restore(self, changes: tuple[FileChange, ...]) -> None:
        """Take over the changes of an earlier run, so a resumed repair builds on them."""
        self._changes = {c.path: c.new_content for c in changes}

    def discard(self, paths: tuple[str, ...]) -> None:
        """Forget rejected changes, so later cumulative patches leave them out."""
        for path in paths:
            self._changes.pop(path, None)

    def _render_changes(self) -> str:
        return "\n".join(
            f'<deleted path="{path}"/>' if content is None
            else f'<file path="{path}">\n{content}\n</file>'
            for path, content in self._changes.items())
