"""What a run leaves on disk so a person can resume it (LLD §7.3).

    runs/<run_id>/state.json   RunState: everything the loop needs to continue
    runs/<run_id>/spec.md      editable, read by UPDATE_SPEC
    runs/<run_id>/note.md      optional, written by a person, read by PATCH_CODE
    runs/<run_id>/workspace/   editable input files + last patch, read by WRITE_MANUAL_FIX

The holdout tests are never written here, only their hash and, if known, the
path they came from. Secret environment values and token-shaped strings are
masked in state.json and in workspace/ text files, so a resumed run sees
`[redacted]` where a live secret was.
"""

import hashlib
import os
import shutil
from dataclasses import replace
from pathlib import Path

from actor_factory.sandbox import (
    WORKSPACE_MARKER, WorkspaceError, apply_patch, temporary_workspace,
)
from actor_factory.schemas import (
    FileChange, JsonRecord, PatchArtifact, ResourceUsage, RoundRecord, RunOutcome,
    StagedWorkspace, StructuredSpec, TaskInput, TestSuiteArtifact, record,
)
from actor_factory.supervisor.guards import GuardrailPolicy
from actor_factory.supervisor.log import Redactor, redacted_json

__all__ = ["ResumeError", "RunState", "allowed_changes", "load_state", "manual_changes",
           "save_state", "save_workspace", "sha256_text", "workspace_hashes"]

STATE_FILE = "state.json"
WORKSPACE_DIR = "workspace"
_IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".git", ".venv",
                 ".idea", ".vscode"}
_IGNORED_NAMES = {".DS_Store", WORKSPACE_MARKER}
_IGNORED_SUFFIXES = (".pyc", ".swp", "~")


class ResumeError(ValueError):
    """The run can't be resumed this way. Nothing was changed."""


@record
class RunState(JsonRecord):
    run_id: str
    task: TaskInput                        # holdout_tests is always None here
    holdout_sha256: str | None             # set iff the run had a holdout
    holdout_path: str | None               # where to read it again, if known
    round_num: int
    spec: StructuredSpec | None
    tests: TestSuiteArtifact | None
    patch: PatchArtifact | None
    rounds: tuple[RoundRecord, ...]
    seen_hashes: tuple[str, ...]
    usage: ResourceUsage                   # all attempts together
    outcome: RunOutcome | None = None      # None while the first attempt is running
    halt_reason: str | None = None
    error: str | None = None
    resumes: int = 0
    workspace_files: tuple[tuple[str, str], ...] = ()    # (path, sha256) as saved in workspace/


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def save_state(run_dir: Path, state: RunState) -> None:
    """Replace state.json in one step, so a crash never leaves half a file."""
    tmp = run_dir / f"{STATE_FILE}.tmp"
    tmp.write_text(redacted_json(state), encoding="utf-8")
    os.replace(tmp, run_dir / STATE_FILE)


def load_state(run_dir: Path) -> RunState:
    path = run_dir / STATE_FILE
    try:
        return RunState.from_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ResumeError(f"no saved run at {run_dir}") from None
    except (OSError, ValueError, TypeError) as exc:
        raise ResumeError(f"cannot read {path}: {exc}") from None


# ---------------------------------------------------------------------------
# Editable workspace
# ---------------------------------------------------------------------------


def allowed_changes(patch: PatchArtifact, policy: GuardrailPolicy,
                    base: StagedWorkspace) -> tuple[FileChange, ...]:
    """The patch without the files the guardrails reject."""
    bad = policy.patch_violations(patch.changes, base)
    return tuple(c for c in patch.changes if c.path not in bad)


def save_workspace(run_dir: Path, task: TaskInput, patch: PatchArtifact | None,
                   policy: GuardrailPolicy, state: RunState | None) -> tuple[tuple[str, str], ...]:
    """Write the input files plus the last patch to workspace/ and return its file hashes.

    If a person edited the previous workspace without using it, that copy is
    kept as workspace.attempt<N>/. Returns () if the files can't be staged.
    """
    dest = run_dir / WORKSPACE_DIR
    if state is not None and dest.is_dir() and _edited(dest, state):
        dest.rename(run_dir / f"{WORKSPACE_DIR}.attempt{state.resumes + 1}")
    shutil.rmtree(dest, ignore_errors=True)
    try:
        with temporary_workspace(task) as ws:
            if patch is not None:
                apply_patch(ws, replace(patch, changes=allowed_changes(patch, policy, ws)))
            shutil.copytree(ws.root, dest, ignore=shutil.ignore_patterns(WORKSPACE_MARKER))
        _redact_tree(dest)
        return tuple(sorted(_hashes(dest).items()))
    except (OSError, WorkspaceError, shutil.Error):
        shutil.rmtree(dest, ignore_errors=True)
        return ()


def workspace_hashes(run_dir: Path) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(_hashes(run_dir / WORKSPACE_DIR).items()))


def manual_changes(run_dir: Path, state: RunState) -> tuple[FileChange, ...]:
    """What a person edited, added or deleted in workspace/ since it was saved."""
    root = run_dir / WORKSPACE_DIR
    if not root.is_dir():
        raise ResumeError(f"{root} is missing, so there is no manual fix to run")
    saved, now = dict(state.workspace_files), _hashes(root)
    changes = [FileChange(path=rel, new_content=None) for rel in saved if rel not in now]
    for rel, digest in now.items():
        if saved.get(rel) == digest:
            continue
        try:
            changes.append(FileChange(path=rel, new_content=(root / rel).read_bytes().decode("utf-8")))
        except UnicodeDecodeError:
            raise ResumeError(f"{root / rel} is not UTF-8 text") from None
    if not changes:
        raise ResumeError(f"nothing was edited in {root}")
    return tuple(changes)


def _redact_tree(root: Path) -> None:
    """Mask secrets in the UTF-8 text files of a freshly saved workspace."""
    redact = Redactor()
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue
        clean = redact(text)
        if clean != text:
            path.write_bytes(clean.encode("utf-8"))


def _edited(root: Path, state: RunState) -> bool:
    try:
        return _hashes(root) != dict(state.workspace_files)
    except ResumeError:                    # a symlink: a person added it, so keep the copy
        return True


def _hashes(root: Path) -> dict[str, str]:
    found = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIRS]
        for path in [Path(dirpath, n) for n in (*dirnames, *filenames)]:
            if path.is_symlink():          # could pull in files from outside the workspace
                raise ResumeError(f"{path} is a symlink; use a real file")
        for name in filenames:
            if name in _IGNORED_NAMES or name.endswith(_IGNORED_SUFFIXES):
                continue
            path = Path(dirpath, name)
            found[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found
