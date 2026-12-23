"""Best-effort pytest sandbox (docs/lld.md §4.2 `SandboxRunner`).

Every call works on a fresh copy of the staged workspace and runs pytest in a
subprocess with:

* cwd = the copy, `PYTHONPATH` = the copy, stdin closed;
* a minimal environment: `PATH` plus a few fixed Python settings, `HOME` and
  `TMPDIR` pointing into the scratch dir. Nothing else is inherited, so API
  keys and `PYTEST_ADDOPTS` never reach the tests;
* third-party pytest plugin autoloading disabled, so both systems run the
  same pytest regardless of what is installed;
* a hard timeout; on expiry the whole process group is killed.

This is not a security boundary (no network or filesystem isolation). It
keeps runs reproducible and the user's files untouched.

Infrastructure problems (pytest not installed) raise `SandboxError` instead
of returning a red result, so they are reported as run errors, not scored.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from actor_factory.schemas import (
    InterfaceContract,
    PatchArtifact,
    RunConfig,
    StagedWorkspace,
    TestRunResult,
)
from actor_factory.sandbox.workspace import (
    WORKSPACE_MARKER,
    _safe_join,
    _write_text,
    apply_patch,
    clone_workspace,
)

__all__ = [
    "DEFAULT_TEST_PATH",
    "SandboxError",
    "check_pytest",
    "SandboxRunner",
    "PytestSandboxRunner",
    "CollectionResult",
    "minimal_env",
    "trim_output",
]

DEFAULT_TEST_PATH = "tests/test_generated.py"

_LOG_READ_LIMIT = 1_000_000          # bytes of pytest output read back at most
_PYTEST_ARGS = (
    "-p", "no:cacheprovider",        # no .pytest_cache in the workspace
    "--color=no",
    "-q",
)
_SECTION_RE = re.compile(r"^=+ (FAILURES|ERRORS) =+$")
_COLLECTED_RE = re.compile(r"(\d+) tests? collected")


class SandboxError(RuntimeError):
    """The sandbox itself can't run (not a red test result)."""


@dataclass(frozen=True, slots=True)
class CollectionResult:
    """Outcome of `pytest --collect-only` (not persisted, so not a schema)."""

    ok: bool                 # exit code 0 and >= 1 test collected
    collected: int
    exit_code: int
    timed_out: bool
    output: str              # trimmed to traceback_max_lines


class SandboxRunner(ABC):
    """Best-effort single-machine isolation: temp dir, timeout, stripped env.

    Not a security boundary. Original input files are never touched.
    """

    @abstractmethod
    def validate_collection(self, test_code: str) -> bool:
        """True iff `pytest --collect-only` on `test_code` succeeds with >= 1 test."""
        ...

    @abstractmethod
    def execute(
        self,
        staged_files: StagedWorkspace,
        patch: PatchArtifact,
        test_code: str,
        timeout_s: float,
    ) -> TestRunResult:
        """Copy `staged_files`, apply `patch`, write `test_code`, run pytest."""
        ...


class PytestSandboxRunner(SandboxRunner):
    """Concrete `SandboxRunner`, built once per run.

    Args:
        config: supplies `sandbox_timeout_s` and `traceback_max_lines`.
        workspace: the run's staged workspace. Collection runs against a copy
            of it, so tests importing existing repo code resolve.
        interface: written as a stub module for collection when the workspace
            doesn't already contain `interface.module_path`.
        test_path: where the generated suite is written.
        python: interpreter that runs pytest (default: the current one).
        scratch_dir: parent for per-call temp dirs (default: system temp).
    """

    def __init__(
        self,
        config: RunConfig | None = None,
        *,
        workspace: StagedWorkspace | None = None,
        interface: InterfaceContract | None = None,
        test_path: str = DEFAULT_TEST_PATH,
        python: str = sys.executable,
        scratch_dir: str | os.PathLike[str] | None = None,
    ) -> None:
        self.config = config or RunConfig()
        self.workspace = workspace
        self.interface = interface
        self.test_path = test_path
        self.python = python
        self.scratch_dir = scratch_dir

    # -- collection ---------------------------------------------------------

    def validate_collection(self, test_code: str) -> bool:
        return self.collect(test_code).ok

    def collect(self, test_code: str, *, test_path: str | None = None) -> CollectionResult:
        """Run `pytest --collect-only` on `test_code` in a scratch copy."""
        test_path = test_path or self.test_path
        with _Scratch(self.scratch_dir) as scratch:
            work = scratch.populate(self.workspace)
            if self.interface is not None:
                stub = _safe_join(work, self.interface.module_path)
                if not stub.exists():
                    _write_text(stub, self.interface.source)
            _write_text(_safe_join(work, test_path), test_code)
            proc = self._run(scratch, ["--collect-only", test_path], self.config.sandbox_timeout_s)

        match = _COLLECTED_RE.search(proc.output)
        collected = int(match.group(1)) if match else sum("::" in ln for ln in proc.output.splitlines())
        return CollectionResult(
            ok=proc.exit_code == 0 and not proc.timed_out and collected >= 1,
            collected=collected,
            exit_code=proc.exit_code,
            timed_out=proc.timed_out,
            output=_with_timeout_note(proc, self.config.traceback_max_lines),
        )

    # -- execution ----------------------------------------------------------

    def execute(
        self,
        staged_files: StagedWorkspace,
        patch: PatchArtifact,
        test_code: str,
        timeout_s: float | None = None,
        *,
        test_path: str | None = None,
    ) -> TestRunResult:
        """Run `test_code` against `staged_files` + `patch` in a fresh copy.

        The tests are written after the patch, so a patch can't replace the
        frozen suite at `test_path`. `staged_files` itself is not modified.
        """
        test_path = test_path or self.test_path
        timeout = self.config.sandbox_timeout_s if timeout_s is None else timeout_s
        with _Scratch(self.scratch_dir) as scratch:
            work = scratch.populate(staged_files)
            tests_file = _safe_join(work, test_path)  # reject a bad path before patching
            apply_patch(StagedWorkspace(root=work, source_root=None, files=()), patch)
            _write_text(tests_file, test_code)  # after the patch: the suite wins
            junit = scratch.meta / "junit.xml"
            proc = self._run(
                scratch,
                ["--tb=short", "-rfE", f"--junitxml={junit}", test_path],
                timeout,
            )
            passed, failed, errors = _junit_counts(junit)

        return TestRunResult(
            green=proc.exit_code == 0,
            exit_code=proc.exit_code,
            passed=passed,
            failed=failed,
            errors=errors,
            timed_out=proc.timed_out,
            duration_s=round(proc.duration_s, 3),
            trimmed_traceback=_with_timeout_note(proc, self.config.traceback_max_lines),
        )

    # -- subprocess ---------------------------------------------------------

    def _run(self, scratch: _Scratch, args: list[str], timeout_s: float) -> _Proc:
        _ensure_pytest(self.python)
        cmd = [self.python, "-m", "pytest", *_PYTEST_ARGS, f"--rootdir={scratch.work}", *args]
        log = scratch.meta / "pytest.log"
        start = time.monotonic()
        timed_out = False
        with log.open("wb") as out:
            proc = subprocess.Popen(
                cmd,
                cwd=scratch.work,
                env=minimal_env(scratch.work, home=scratch.home, tmpdir=scratch.tmp),
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=(os.name == "posix"),
            )
            try:
                proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:
                _kill_tree(proc)  # also reaps stray background children
        duration = time.monotonic() - start
        exit_code = proc.returncode
        if timed_out and exit_code == 0:
            exit_code = 124  # killed right as it finished; still not green
        return _Proc(exit_code, timed_out, duration, _read_log(log), timeout_s)


# ---------------------------------------------------------------------------
# Pure helpers (public ones are tested directly)
# ---------------------------------------------------------------------------


def minimal_env(work: Path, *, home: Path, tmpdir: Path) -> dict[str, str]:
    """The only environment a sandboxed pytest sees."""
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "PYTHONPATH": str(work),
        "HOME": str(home),
        "TMPDIR": str(tmpdir),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "NO_COLOR": "1",
    }
    if os.name == "nt":  # Windows needs these to start Python at all
        for key in ("SYSTEMROOT", "TEMP", "TMP"):
            if key in os.environ:
                env[key] = os.environ[key]
    return env


def trim_output(text: str, max_lines: int) -> str:
    """Trim pytest output to at most `max_lines` lines.

    Progress lines before the FAILURES/ERRORS section are dropped. If still
    too long, the head (first failure) and tail (short summary) are kept
    around one `... [N lines trimmed] ...` line.
    """
    lines = [ln.rstrip() for ln in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    for i, line in enumerate(lines):
        if _SECTION_RE.match(line):
            lines = lines[i:]
            break
    if max_lines <= 0:
        return ""
    if len(lines) <= max_lines:
        return "\n".join(lines)
    if max_lines < 3:
        return "\n".join(lines[-max_lines:])
    keep = max_lines - 1
    head, tail = keep // 2, keep - keep // 2
    omitted = len(lines) - keep
    return "\n".join([*lines[:head], f"... [{omitted} lines trimmed] ...", *lines[-tail:]])


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Proc:
    exit_code: int
    timed_out: bool
    duration_s: float
    output: str
    timeout_s: float


class _Scratch:
    """One temp dir per call: work/ (cwd) and meta/ (log, junit, HOME, TMPDIR)."""

    def __init__(self, parent: str | os.PathLike[str] | None) -> None:
        self.parent = parent

    def __enter__(self) -> _Scratch:
        self.base = Path(tempfile.mkdtemp(prefix="af-sandbox-", dir=self.parent)).resolve()
        self.meta = self.base / "meta"
        self.home = self.meta / "home"
        self.tmp = self.meta / "tmp"
        for d in (self.home, self.tmp):
            d.mkdir(parents=True)
        self.work = self.base / "work"
        return self

    def populate(self, staged: StagedWorkspace | None) -> Path:
        """Fill work/ with a copy of `staged` (or leave it empty)."""
        if staged is None:
            self.work.mkdir()
            (self.work / WORKSPACE_MARKER).touch()
        else:
            clone = clone_workspace(staged, parent_dir=self.base)
            clone.root.rename(self.work)
        return self.work

    def __exit__(self, *exc: object) -> None:
        shutil.rmtree(self.base, ignore_errors=True)


def check_pytest(python: str = sys.executable) -> None:
    """Raise `SandboxError` if `python` can't import pytest. Call it before any
    LLM call, so a missing pytest costs nothing instead of a whole run."""
    _ensure_pytest(python)


@cache
def _ensure_pytest(python: str) -> None:
    probe = subprocess.run(
        [python, "-c", "import pytest"],
        env={"PATH": os.environ.get("PATH", os.defpath), "PYTHONDONTWRITEBYTECODE": "1"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=60,
    )
    if probe.returncode != 0:
        raise SandboxError(
            f"pytest is not importable by {python}; install it (e.g. `uv sync --extra dev`)"
        )


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    elif proc.poll() is None:
        proc.kill()
    proc.wait()


def _read_log(path: Path) -> str:
    size = path.stat().st_size
    with path.open("rb") as fh:
        if size <= _LOG_READ_LIMIT:
            data = fh.read()
        else:
            half = _LOG_READ_LIMIT // 2
            head = fh.read(half)
            fh.seek(-half, os.SEEK_END)
            data = head + f"\n... [{size - 2 * half} bytes of output skipped] ...\n".encode() + fh.read()
    return data.decode("utf-8", errors="replace")


def _junit_counts(path: Path) -> tuple[int, int, int]:
    """(passed, failed, errors) from pytest's JUnit XML; zeros if absent."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return 0, 0, 0
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    total = failed = errors = skipped = 0
    for suite in suites:
        total += int(suite.get("tests", 0))
        failed += int(suite.get("failures", 0))
        errors += int(suite.get("errors", 0))
        skipped += int(suite.get("skipped", 0))
    return max(total - failed - errors - skipped, 0), failed, errors


def _with_timeout_note(proc: _Proc, max_lines: int) -> str:
    if not proc.timed_out:
        return trim_output(proc.output, max_lines)
    note = f"TIMEOUT: pytest exceeded {proc.timeout_s:g}s and was killed"
    if max_lines <= 1:
        return note
    rest = trim_output(proc.output, max_lines - 1)
    return f"{note}\n{rest}" if rest else note
