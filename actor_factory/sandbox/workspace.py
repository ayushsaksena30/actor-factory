"""Workspace staging (docs/lld.md §2, §5 "Isolation of inputs").

A staged workspace is a throwaway copy of a task's context in a fresh temp
directory. The loop only ever writes inside such copies, so the user's files
on disk are never modified:

    with temporary_workspace(task) as ws:          # copy of the loaded context
        ...                                        # sandbox runs clone `ws` again

Rules:

* Context files are written from the content the agents saw. Files the loader
  listed without content (binary, not UTF-8) or truncated are copied byte for
  byte from `context.root` instead, which is only ever read.
* Patch and test paths must be relative and stay inside the workspace;
  anything else raises `WorkspaceError` and nothing is left behind.
* `cleanup_workspace` deletes only directories created by this module (they
  carry a marker file), so a bad `StagedWorkspace` can't delete user data.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path, PurePosixPath

from actor_factory.schemas import (
    FileChange,
    PatchArtifact,
    StagedWorkspace,
    TaskInput,
    TestSuiteArtifact,
)

__all__ = [
    "WORKSPACE_MARKER",
    "WorkspaceError",
    "stage_workspace",
    "clone_workspace",
    "apply_patch",
    "write_file",
    "cleanup_workspace",
    "temporary_workspace",
]

WORKSPACE_MARKER = ".actor_factory_workspace"
"""Empty file at the root of every staged workspace; not listed in `files`."""

_PREFIX = "af-ws-"


class WorkspaceError(ValueError):
    """An unsafe path, a failed write, or cleanup of a non-workspace dir."""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def stage_workspace(
    task: TaskInput,
    *,
    patch: PatchArtifact | None = None,
    tests: TestSuiteArtifact | None = None,
    parent_dir: str | os.PathLike[str] | None = None,
) -> StagedWorkspace:
    """Copy `task.context` into a fresh temp dir, then apply `patch` and write
    `tests` if given.

    The interface and holdout texts are never staged: the runner writes the
    interface stub itself, and holdout tests must not reach the agents' copy.
    """
    root = _new_root(task.task_id, parent_dir)
    try:
        source_root = task.context.root
        for item in task.context.files:
            dest = _safe_join(root, item.rel_path)
            if item.content is not None and not item.truncated:
                _write_text(dest, item.content)
            elif source_root is not None:
                _copy_original(source_root, item.rel_path, dest)
            # else: nothing on disk to copy from; the file is not staged.
        if patch is not None:
            _apply_changes(root, patch.changes)
        if tests is not None:
            _write_text(_safe_join(root, tests.test_path), tests.test_code)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return StagedWorkspace(root=root, source_root=source_root, files=_list_files(root))


def clone_workspace(
    staged: StagedWorkspace,
    *,
    parent_dir: str | os.PathLike[str] | None = None,
) -> StagedWorkspace:
    """Copy `staged` into another fresh temp dir (one per sandbox run)."""
    src = _require_workspace(staged.root)
    root = _new_root(src.name.removeprefix(_PREFIX), parent_dir)
    try:
        shutil.copytree(src, root, symlinks=True, dirs_exist_ok=True)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return replace(staged, root=root, files=_list_files(root))


def apply_patch(staged: StagedWorkspace, patch: PatchArtifact) -> StagedWorkspace:
    """Apply `patch` in place inside `staged.root` and return the updated record.

    `new_content=None` deletes the file (a no-op if it doesn't exist). All
    paths are checked before anything is written.
    """
    root = _require_workspace(staged.root)
    _apply_changes(root, patch.changes)
    return replace(staged, files=_list_files(root))


def write_file(staged: StagedWorkspace, rel_path: str, content: str) -> StagedWorkspace:
    """Write one text file inside `staged.root` and return the updated record."""
    root = _require_workspace(staged.root)
    _write_text(_safe_join(root, rel_path), content)
    return replace(staged, files=_list_files(root))


def cleanup_workspace(staged: StagedWorkspace | str | os.PathLike[str]) -> None:
    """Delete a staged workspace. Idempotent: a missing dir is fine.

    Raises `WorkspaceError` for an existing dir without the marker file.
    """
    root = Path(staged.root if isinstance(staged, StagedWorkspace) else staged)
    if not root.exists():
        return
    _require_workspace(root)
    shutil.rmtree(root)


@contextmanager
def temporary_workspace(
    task: TaskInput,
    *,
    patch: PatchArtifact | None = None,
    tests: TestSuiteArtifact | None = None,
    parent_dir: str | os.PathLike[str] | None = None,
) -> Iterator[StagedWorkspace]:
    """`stage_workspace` as a context manager; the dir is deleted on exit."""
    staged = stage_workspace(task, patch=patch, tests=tests, parent_dir=parent_dir)
    try:
        yield staged
    finally:
        cleanup_workspace(staged)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _new_root(label: str, parent_dir: str | os.PathLike[str] | None) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", label)[:40] or "task"
    root = Path(tempfile.mkdtemp(prefix=f"{_PREFIX}{safe}-", dir=parent_dir)).resolve()
    (root / WORKSPACE_MARKER).touch()
    return root


def _require_workspace(root: Path) -> Path:
    root = Path(root)
    if not (root / WORKSPACE_MARKER).is_file():
        raise WorkspaceError(f"not a staged workspace (no {WORKSPACE_MARKER}): {root}")
    return root


def _safe_join(root: Path, rel_path: str) -> Path:
    """Resolve a workspace-relative POSIX path, refusing escapes."""
    pure = PurePosixPath(rel_path)
    if (
        not rel_path
        or "\\" in rel_path
        or pure.is_absolute()
        or ".." in pure.parts
        or pure.parts in ((), (".",))
        or pure.parts[0] == WORKSPACE_MARKER
    ):
        raise WorkspaceError(f"unsafe workspace path: {rel_path!r}")
    dest = root.joinpath(*pure.parts)
    # Guard against a symlinked parent dir pointing outside the workspace.
    if not dest.parent.resolve().is_relative_to(root.resolve()):
        raise WorkspaceError(f"path escapes the workspace: {rel_path!r}")
    return dest


def _write_text(dest: Path, content: str) -> None:
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8", newline="")
    except OSError as exc:
        raise WorkspaceError(f"cannot write {dest}: {exc.strerror or exc}") from None


def _copy_original(source_root: Path, rel_path: str, dest: Path) -> None:
    src = _safe_join(Path(source_root), rel_path)
    if not src.is_file():
        return  # vanished since loading; staged files list reflects reality
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)  # reads the original, never writes it


def _apply_changes(root: Path, changes: tuple[FileChange, ...]) -> None:
    targets = [(_safe_join(root, c.path), c) for c in changes]  # validate all first
    for dest, change in targets:
        if change.new_content is None:
            if dest.is_file() or dest.is_symlink():
                dest.unlink()
        else:
            _write_text(dest, change.new_content)


def _list_files(root: Path) -> tuple[str, ...]:
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in filenames:
            path = Path(dirpath, name)
            rel = path.relative_to(root).as_posix()
            if rel != WORKSPACE_MARKER:
                found.append(rel)
    return tuple(sorted(found))
