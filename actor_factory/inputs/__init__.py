"""Input loading: spec sources, file/directory ingestion, ignore rules and caps (LLD §5)."""

from actor_factory.inputs.ignore import (
    IGNORED_DIRS, IGNORED_FILE_NAMES, IGNORED_FILE_SUFFIXES, SECRET_FILE_GLOBS, parse_gitignore,
)
from actor_factory.inputs.loader import (
    BINARY_SNIFF_BYTES, STDIN_PROMPT, ContextLoader, DefaultContextLoader, InputError,
    load_context, load_task, read_spec,
)

__all__ = [
    "ContextLoader", "DefaultContextLoader", "InputError",
    "read_spec", "load_context", "load_task",
    "parse_gitignore",
    "IGNORED_DIRS", "IGNORED_FILE_NAMES", "IGNORED_FILE_SUFFIXES", "SECRET_FILE_GLOBS",
    "BINARY_SNIFF_BYTES", "STDIN_PROMPT",
]
