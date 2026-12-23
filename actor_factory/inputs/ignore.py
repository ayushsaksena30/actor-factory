"""Ignore rules for directory ingestion (docs/lld.md §5).

Rules apply while walking a directory input. A file named explicitly as an
input is not filtered by name: the caller asked for it.
"""

import fnmatch
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Final

IGNORED_DIRS: Final = frozenset({
    ".git", ".hg", ".svn", ".venv", "venv", "env", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".idea", ".vscode",
    "dist", "build",
})
IGNORED_DIR_GLOBS: Final = ("*.egg-info",)

IGNORED_FILE_NAMES: Final = frozenset({".DS_Store", "Thumbs.db"})
IGNORED_FILE_SUFFIXES: Final = frozenset({
    # compiled / native
    ".pyc", ".pyo", ".pyd", ".so", ".dylib", ".dll", ".exe", ".o", ".a", ".class", ".jar", ".whl", ".egg",
    # archives
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar",
    # images
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".tif", ".tiff", ".psd",
})

# Context is sent to Claude (via `claude -p`), so likely secret files are never loaded
# from a directory walk. (Not in the LLD list; added as a safety default.)
SECRET_FILE_GLOBS: Final = (
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", ".netrc", ".npmrc", ".pypirc",
    "id_rsa*", "id_ed25519*", "id_ecdsa*", "id_dsa*",
    "credentials.json", "*credentials*.json", "service-account*.json", "*service_account*.json",
    "secrets.yaml", "secrets.yml", "*secrets*.yaml", "*secrets*.yml", "secrets.json",
)


def dir_ignore_reason(name: str) -> str | None:
    """Reason to skip a directory found during a walk, or None to descend."""
    if name in IGNORED_DIRS or any(fnmatch.fnmatchcase(name, g) for g in IGNORED_DIR_GLOBS):
        return "ignored dir"
    return None


def file_ignore_reason(name: str) -> str | None:
    """Reason to skip a file found during a walk, or None to load it."""
    if any(fnmatch.fnmatchcase(name.lower(), g) for g in SECRET_FILE_GLOBS):   # globs are lower case
        return "possible secret file"
    if name in IGNORED_FILE_NAMES or Path(name).suffix.lower() in IGNORED_FILE_SUFFIXES:
        return "ignored file type"
    return None


GitignoreMatcher = Callable[[str, bool], bool]


def parse_gitignore(lines: Iterable[str]) -> GitignoreMatcher:
    """Build a best-effort matcher for top-level `.gitignore` patterns.

    Supported: comments, blank lines, `dir/` (directories only), anchored
    patterns (`/build`, `docs/*.md`, matched against the path from the root)
    and unanchored patterns (`*.log`, matched against the base name at any
    depth). Not supported: negation (`!keep.log` lines are ignored) and the
    exact `**` semantics (fnmatch's `*` also crosses `/`).

    The matcher takes (relative POSIX path, is_dir) and returns True if ignored.
    """
    rules: list[tuple[str, bool, bool]] = []  # (pattern, anchored, dir_only)
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        dir_only = line.endswith("/")
        line = line.rstrip("/")
        anchored = "/" in line
        line = line.lstrip("/")
        if line:
            rules.append((line, anchored, dir_only))

    def matches(rel_path: str, is_dir: bool) -> bool:
        name = rel_path.rsplit("/", 1)[-1]
        for pattern, anchored, dir_only in rules:
            if dir_only and not is_dir:
                continue
            target = rel_path if anchored else name
            if fnmatch.fnmatchcase(target, pattern):
                return True
        return False

    return matches


def load_gitignore(root: Path) -> GitignoreMatcher | None:
    """Matcher for `root/.gitignore`, or None if there is no readable one."""
    try:
        text = (root / ".gitignore").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return parse_gitignore(text.splitlines())
