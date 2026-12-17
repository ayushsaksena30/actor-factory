"""Input loading: spec sources, context files, ignore rules and caps (docs/lld.md §5).

Public entry points:

* `read_spec`    - exactly one spec source (task dir, spec file, inline text) or stdin.
* `load_context` - files and/or directories -> ContextBundle, under RunConfig caps.
* `load_task`    - both of the above plus optional interface/holdout -> TaskInput.

Normal problems with individual files (ignored, binary, not UTF-8, unreadable,
over a cap) never raise: they are recorded in `ContextBundle.skipped` as
(rel_path, reason). Only caller errors raise `InputError`: a missing input
path, no spec or more than one spec source, an empty spec, or an unreadable
spec/interface/holdout file.

Determinism: inputs are processed in the order given and directories are walked
in sorted order, so the same inputs always give the same bundle.
"""

import hashlib
import os
import sys
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import IO, Protocol, runtime_checkable

from actor_factory.inputs.ignore import (
    GitignoreMatcher, dir_ignore_reason, file_ignore_reason, load_gitignore,
)
from actor_factory.schemas import (
    ContextBundle, InputFile, RunConfig, SpecSource, TaskInput, TaskMode,
)

__all__ = [
    "InputError", "ContextLoader", "DefaultContextLoader",
    "read_spec", "load_context", "load_task",
    "BINARY_SNIFF_BYTES", "STDIN_PROMPT",
]

BINARY_SNIFF_BYTES = 8192
"""A NUL byte in this many leading bytes marks a file as binary (same rule as git)."""

STDIN_PROMPT = "Enter spec, finish with Ctrl+D"

# Task directory layout (docs/lld.md §2).
TASK_SPEC = "spec.md"
TASK_INTERFACE = "interface.py"
TASK_INPUTS = "inputs"
TASK_HOLDOUT = Path("holdout") / "test_holdout.py"
TASK_HIDDEN_DIRS = ("holdout", "reference")  # never shown to agents

PathLike = str | os.PathLike[str]


class InputError(ValueError):
    """The caller's inputs are unusable (missing path, bad or ambiguous spec source)."""


@runtime_checkable
class ContextLoader(Protocol):
    def read_spec(self, spec_file: Path | None, spec_inline: str | None,
                  task_dir: Path | None) -> tuple[str, SpecSource]:
        """Exactly one source. Fallback: multi-line stdin until EOF (Ctrl+D). Empty spec is an error."""
        ...

    def load_context(self, paths: Sequence[Path], config: RunConfig) -> ContextBundle:
        """Load files and/or directories under the ignore rules and caps in §5."""
        ...


class DefaultContextLoader:
    """File-system implementation of `ContextLoader`."""

    def __init__(self, stdin: IO[str] | None = None) -> None:
        self._stdin = stdin

    def read_spec(self, spec_file: Path | None, spec_inline: str | None,
                  task_dir: Path | None) -> tuple[str, SpecSource]:
        return read_spec(spec_file=spec_file, spec_inline=spec_inline, task_dir=task_dir, stdin=self._stdin)

    def load_context(self, paths: Sequence[Path], config: RunConfig) -> ContextBundle:
        return load_context(paths, config)


# ---------------------------------------------------------------------------
# Spec
# ---------------------------------------------------------------------------


def read_spec(spec_file: PathLike | None = None, spec_inline: str | None = None,
              task_dir: PathLike | None = None, *, stdin: IO[str] | None = None) -> tuple[str, SpecSource]:
    """Return (spec_text, source) from exactly one source, else from stdin.

    stdin is read to EOF. If it is a terminal, a prompt is printed to stderr first.
    """
    given = [name for name, value in
             (("--task", task_dir), ("--spec-file", spec_file), ("--spec", spec_inline))
             if value is not None]
    if len(given) > 1:
        raise InputError(f"give exactly one spec source, got {', '.join(given)}")

    if task_dir is not None:
        text, source = _read_required_text(Path(task_dir) / TASK_SPEC, "task spec"), SpecSource.TASK_DIR
    elif spec_file is not None:
        text, source = _read_required_text(Path(spec_file), "spec file"), SpecSource.FILE
    elif spec_inline is not None:
        text, source = spec_inline, SpecSource.INLINE
    else:
        stream = sys.stdin if stdin is None else stdin
        if stream.isatty():
            print(STDIN_PROMPT, file=sys.stderr)
        text, source = stream.read(), SpecSource.STDIN

    text = text.strip()
    if not text:
        raise InputError(f"the spec from {source.value} is empty")
    return text, source


def _read_required_text(path: Path, what: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise InputError(f"{what} not found: {path}") from None
    except UnicodeDecodeError:
        raise InputError(f"{what} is not UTF-8 text: {path}") from None
    except OSError as exc:
        raise InputError(f"cannot read {what} {path}: {exc.strerror or exc}") from None


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------


def load_context(paths: Sequence[PathLike], config: RunConfig, *,
                 exclude: Collection[PathLike] = ()) -> ContextBundle:
    """Load files and/or directories into a ContextBundle under `config`'s caps.

    * No paths -> the empty `ContextBundle()`.
    * `root` is the deepest directory containing every input (a file input
      counts as its parent directory); every `rel_path` is relative to it.
    * Directories are walked with the ignore rules in `ignore.py` plus their
      own top-level `.gitignore`. Symlinks are not followed. Files named
      directly are loaded even if a walk would ignore them.
    * Binary (NUL in the first 8 KB) or non-UTF-8 files are listed with
      `content=None` and also recorded in `skipped`.
    * A text file over `max_file_bytes` keeps its head and tail lines around a
      marker (`truncated=True`); the stored content stays within the cap.
    * A file whose content would push `total_bytes` over `max_total_bytes` is
      skipped; later, smaller files may still fit.
    * When `max_files` is reached, loading stops and one `skipped` entry names
      the first file that was left out.
    * Anything inside `exclude` (e.g. holdout tests) is skipped as hidden.
    """
    if not paths:
        return ContextBundle()

    inputs = []
    for p in paths:
        path = Path(p)
        if not path.exists():
            raise InputError(f"input path not found: {path}")
        resolved = path.resolve()
        if resolved not in inputs:
            inputs.append(resolved)

    root = Path(os.path.commonpath([p if p.is_dir() else p.parent for p in inputs]))
    state = _LoadState(root, config, tuple(Path(e).resolve() for e in exclude))

    for path in inputs:
        if state.stopped:
            break
        if path.is_dir():
            state.walk_dir(path)
        else:
            state.add_file(path, explicit=True)

    return ContextBundle(root=root, files=tuple(state.files), skipped=tuple(state.skipped),
                         total_bytes=state.total_bytes)


class _LoadState:
    def __init__(self, root: Path, config: RunConfig, exclude: tuple[Path, ...]) -> None:
        self.root = root
        self.config = config
        self.exclude = exclude
        self.files: list[InputFile] = []
        self.skipped: list[tuple[str, str]] = []
        self.total_bytes = 0
        self.seen: set[Path] = set()
        self.stopped = False

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def skip(self, path: Path, reason: str, *, is_dir: bool = False) -> None:
        self.skipped.append((self.rel(path) + ("/" if is_dir else ""), reason))

    def is_excluded(self, path: Path) -> bool:
        return any(path == e or path.is_relative_to(e) for e in self.exclude)

    def walk_dir(self, top: Path) -> None:
        if self.is_excluded(top):
            self.skip(top, "hidden from agents", is_dir=True)
            return
        gitignore = load_gitignore(top)
        def on_error(exc: OSError) -> None:
            if exc.filename:
                self.skip(Path(exc.filename), f"unreadable: {exc.strerror or exc}", is_dir=True)

        for current, dirnames, filenames in os.walk(top, onerror=on_error, followlinks=False):
            here = Path(current)
            dirnames.sort()
            kept = []
            for name in dirnames:
                child = here / name
                reason = self._dir_reason(child, top, gitignore)
                if reason:
                    self.skip(child, reason, is_dir=True)
                else:
                    kept.append(name)
            dirnames[:] = kept
            for name in sorted(filenames):
                child = here / name
                reason = self._file_reason(child, top, gitignore)
                if reason:
                    self.skip(child, reason)
                    continue
                self.add_file(child, explicit=False)
                if self.stopped:
                    return

    def _dir_reason(self, path: Path, top: Path, gitignore: GitignoreMatcher | None) -> str | None:
        if path.is_symlink():
            return "symlink not followed"
        if self.is_excluded(path):
            return "hidden from agents"
        if reason := dir_ignore_reason(path.name):
            return reason
        if gitignore and gitignore(path.relative_to(top).as_posix(), True):
            return "gitignored"
        return None

    def _file_reason(self, path: Path, top: Path, gitignore: GitignoreMatcher | None) -> str | None:
        if path.is_symlink():
            return "symlink not followed"
        if self.is_excluded(path):
            return "hidden from agents"
        if reason := file_ignore_reason(path.name):
            return reason
        if gitignore and gitignore(path.relative_to(top).as_posix(), False):
            return "gitignored"
        return None

    def add_file(self, path: Path, *, explicit: bool) -> None:
        if path in self.seen:
            return
        self.seen.add(path)
        if explicit and self.is_excluded(path):
            self.skip(path, "hidden from agents")
            return
        cfg = self.config
        if len(self.files) >= cfg.max_files:
            self.skip(path, f"cap: max_files={cfg.max_files} reached; this and any remaining inputs not loaded")
            self.stopped = True
            return
        try:
            size = path.stat().st_size
            content, truncated, problem = _read_text(path, size, cfg.max_file_bytes)
        except OSError as exc:
            self.skip(path, f"unreadable: {exc.strerror or exc}")
            return

        rel = self.rel(path)
        kind = path.suffix[1:].lower()
        if problem == "too large":
            self.skip(path, f"cap: max_file_bytes={cfg.max_file_bytes} leaves no room for content")
            return
        if problem is not None:  # binary / not UTF-8: listed without content
            self.files.append(InputFile(rel, kind, size, None))
            self.skip(path, f"{problem}: content not loaded")
            return

        n_bytes = len(content.encode("utf-8"))
        if self.total_bytes + n_bytes > cfg.max_total_bytes:
            self.skip(path, f"cap: max_total_bytes={cfg.max_total_bytes} "
                            f"({n_bytes} bytes would exceed the {cfg.max_total_bytes - self.total_bytes} left)")
            return
        self.total_bytes += n_bytes
        self.files.append(InputFile(rel, kind, size, content, truncated=truncated))


# ---------------------------------------------------------------------------
# Reading one file
# ---------------------------------------------------------------------------

_MARKER = "\n... [truncated {n} bytes] ...\n"


def _read_text(path: Path, size: int, max_bytes: int) -> tuple[str | None, bool, str | None]:
    """Return (content, truncated, problem). `problem` is None, "binary", "not UTF-8" or "too large"."""
    with path.open("rb") as fh:
        head = fh.read(BINARY_SNIFF_BYTES)
        if b"\0" in head:
            return None, False, "binary"
        if size <= max_bytes:
            data = head + fh.read()
            try:
                return data.decode("utf-8"), False, None
            except UnicodeDecodeError:
                return None, False, "not UTF-8"

        budget = max_bytes - len(_MARKER.format(n=size).encode("utf-8"))
        if budget < 2:
            return None, False, "too large"
        head_budget = budget // 2
        tail_budget = budget - head_budget
        fh.seek(0)
        head_bytes = fh.read(head_budget)
        fh.seek(max(size - tail_budget, 0))
        tail_bytes = fh.read(tail_budget)

    # Keep whole lines where the cut allows it.
    if (i := head_bytes.rfind(b"\n")) >= 0:
        head_bytes = head_bytes[: i + 1]
    if (i := tail_bytes.find(b"\n")) >= 0:
        tail_bytes = tail_bytes[i + 1:]
    head_text = _decode_cut(head_bytes, cut_at_end=True)
    tail_text = _decode_cut(tail_bytes, cut_at_end=False)
    if head_text is None or tail_text is None:
        return None, False, "not UTF-8"
    omitted = size - len(head_text.encode("utf-8")) - len(tail_text.encode("utf-8"))
    return head_text + _MARKER.format(n=omitted) + tail_text, True, None


def _decode_cut(data: bytes, *, cut_at_end: bool) -> str | None:
    """Decode a slice cut out of a UTF-8 file, dropping up to 3 bytes of a split character at the cut."""
    for k in range(4):
        chunk = data[: len(data) - k] if cut_at_end else data[k:]
        try:
            return chunk.decode("utf-8")
        except UnicodeDecodeError:
            continue
    return None


# ---------------------------------------------------------------------------
# Whole task
# ---------------------------------------------------------------------------


def load_task(*, spec_inline: str | None = None, spec_file: PathLike | None = None,
              task_dir: PathLike | None = None, inputs: Sequence[PathLike] = (),
              interface_file: PathLike | None = None, holdout_file: PathLike | None = None,
              mode: TaskMode | None = None, task_id: str | None = None,
              config: RunConfig | None = None, stdin: IO[str] | None = None) -> TaskInput:
    """Build a TaskInput from CLI-style arguments.

    With `task_dir`, also picks up `interface.py`, `inputs/` and
    `holdout/test_holdout.py` if present. Giving `interface_file` or
    `holdout_file` as well as the task dir's own file is an error.
    `holdout/` and `reference/` of the task dir, and the holdout file itself,
    are never loaded into the context, whatever `inputs` contains.

    Default `task_id`: the task dir name, the spec file stem, or
    "<source>-<first 8 hex of the spec's SHA-256>" for inline/stdin specs.
    """
    config = config or RunConfig()
    spec_text, source = read_spec(spec_file=spec_file, spec_inline=spec_inline, task_dir=task_dir, stdin=stdin)

    input_paths = [Path(p) for p in inputs]
    exclude: list[Path] = []
    if task_dir is not None:
        tdir = Path(task_dir)
        interface_file = _task_file(tdir / TASK_INTERFACE, interface_file, "--interface")
        holdout_file = _task_file(tdir / TASK_HOLDOUT, holdout_file, "--holdout")
        if (tdir / TASK_INPUTS).is_dir():
            input_paths.insert(0, tdir / TASK_INPUTS)
        exclude += [tdir / d for d in TASK_HIDDEN_DIRS]
    if holdout_file is not None:
        exclude.append(Path(holdout_file))

    interface_code = _read_required_text(Path(interface_file), "interface file") if interface_file else None
    holdout_tests = _read_required_text(Path(holdout_file), "holdout file") if holdout_file else None
    context = load_context(input_paths, config, exclude=exclude)

    if task_id is None:
        if task_dir is not None:
            task_id = Path(task_dir).resolve().name
        elif spec_file is not None:
            task_id = Path(spec_file).stem
        else:
            task_id = f"{source.value}-{hashlib.sha256(spec_text.encode('utf-8')).hexdigest()[:8]}"

    return TaskInput(task_id=task_id, spec_text=spec_text, spec_source=source, context=context,
                     config=config, interface_code=interface_code, holdout_tests=holdout_tests, mode=mode)


def _task_file(default: Path, explicit: PathLike | None, flag: str) -> PathLike | None:
    if default.is_file():
        if explicit is not None:
            raise InputError(f"{flag} conflicts with {default} in the task directory; give only one")
        return default
    return explicit
