"""Deterministic limits for one run: rounds, repeated patches, budget, patch paths (LLD §4.2)."""

import ast
import hashlib
import time
import tomllib
import warnings
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from pathlib import PurePosixPath
from typing import Any

from actor_factory.sandbox.workspace import WorkspaceError, _safe_join
from actor_factory.schemas import FileChange, ResourceUsage, RunConfig, StagedWorkspace

__all__ = ["PYTEST_CONFIG_FILES", "GuardrailPolicy", "ast_sha256"]

PYTEST_CONFIG_FILES = frozenset({"conftest.py", "pytest.ini", ".pytest.ini", "pytest.toml",
                                 ".pytest.toml", "tox.ini", "setup.cfg"})
"""Files pytest reads its configuration from. `pyproject.toml` is handled
separately: only its pytest section is protected."""


class GuardrailPolicy:
    """One instance per run: it holds the seen hashes, the usage and the clock."""

    def __init__(self, config: RunConfig, *, clock: Callable[[], float] = time.monotonic,
                 seen: Iterable[str] = ()) -> None:
        self._config = config
        self._clock = clock
        self._start = clock()
        self._spent = ResourceUsage()
        self._seen: set[str] = set(seen)       # a resumed run passes its earlier hashes

    def add_usage(self, call: ResourceUsage, *, checker: bool = False) -> None:
        s = self._spent
        self._spent = replace(
            s,
            input_tokens=s.input_tokens + call.input_tokens,
            output_tokens=s.output_tokens + call.output_tokens,
            llm_calls=s.llm_calls + call.llm_calls,
            checker_tokens=s.checker_tokens + (call.total_tokens if checker else 0),
        )

    @property
    def usage(self) -> ResourceUsage:
        """Spend so far. `wall_clock_s` is elapsed run time, not summed call
        time, so concurrent calls aren't counted twice."""
        return replace(self._spent, wall_clock_s=self._clock() - self._start)

    @property
    def seen_hashes(self) -> tuple[str, ...]:
        return tuple(sorted(self._seen))

    def within_round_limit(self, round_num: int) -> bool:
        return round_num <= self._config.max_rounds

    def within_budget(self, usage: ResourceUsage) -> bool:
        """True while some token and wall-clock budget is left."""
        return (usage.total_tokens < self._config.token_budget
                and usage.wall_clock_s < self._config.wall_clock_budget_s)

    def is_ast_cycle(self, ast_sha256: str) -> bool:
        """True iff this hash was already seen in this run. Records new hashes."""
        if ast_sha256 in self._seen:
            return True
        self._seen.add(ast_sha256)
        return False

    def patch_violations(self, changes: Sequence[FileChange],
                         base: StagedWorkspace) -> dict[str, str]:
        """Path -> reason for every change that may not be applied to `base`."""
        found = {}
        for change in changes:
            try:
                _safe_join(base.root, change.path)
            except WorkspaceError:
                found[change.path] = "path is outside the workspace or not allowed"
                continue
            if (not self._config.allow_pytest_config_patches
                    and _touches_pytest_config(change, base)):
                found[change.path] = "changes pytest configuration"
        return found


def _touches_pytest_config(change: FileChange, base: StagedWorkspace) -> bool:
    """Checks the file name in any directory: pytest reads nested files too.
    Case is ignored because macOS and Windows file systems ignore it."""
    path = PurePosixPath(change.path)
    name = path.name.lower()
    if name in PYTEST_CONFIG_FILES:
        return True
    if name != "pyproject.toml":
        return False
    original = base.root / path
    before = original.read_text("utf-8", errors="replace") if original.is_file() else ""
    try:
        after = _pytest_section(change.new_content or "")
    except tomllib.TOMLDecodeError:
        return True                                        # can't show that it's harmless
    try:
        return after != _pytest_section(before)
    except tomllib.TOMLDecodeError:
        return after is not None                           # repairing a broken file is fine


def _pytest_section(text: str) -> Any:
    tool = tomllib.loads(text).get("tool")
    return tool.get("pytest") if isinstance(tool, dict) else None


def ast_sha256(changes: Sequence[FileChange], base: StagedWorkspace) -> str:
    """Hash the workspace as it would look after `changes`; writes nothing.

    Python files are hashed by their AST, so edits to whitespace or comments
    don't count as a new patch. Anything else is hashed by its bytes.
    """
    files = {rel: (base.root / rel).read_bytes() for rel in base.files}
    for change in changes:
        rel = PurePosixPath(change.path).as_posix()
        if change.new_content is None:
            files.pop(rel, None)
        else:
            files[rel] = change.new_content.encode("utf-8")

    digest = hashlib.sha256()
    for rel, data in sorted(files.items()):
        for part in (rel.encode("utf-8"), _normalise(rel, data)):
            digest.update(len(part).to_bytes(8, "big"))    # unambiguous boundaries
            digest.update(part)
    return digest.hexdigest()


def _normalise(rel: str, data: bytes) -> bytes:
    if not rel.endswith(".py"):
        return data
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")                # e.g. invalid escapes in user code
            return ast.dump(ast.parse(data)).encode("utf-8", "surrogatepass")
    except (SyntaxError, ValueError, RecursionError):
        return data                                        # broken Python: compare exactly
