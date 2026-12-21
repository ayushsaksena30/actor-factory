"""Workspace used to check that the Tester's suite can be collected.

The sandbox writes the interface stub only when the module doesn't exist yet.
If the task adds a function to an existing module, a fair test importing the
new name would fail collection and be blamed on the Tester. So names that the
contract declares but the module lacks are appended to a throwaway copy.
"""

import ast
from collections.abc import Iterator
from contextlib import contextmanager

from actor_factory.sandbox import cleanup_workspace, clone_workspace, write_file
from actor_factory.schemas import InterfaceContract, StagedWorkspace

__all__ = ["add_missing_names", "collection_workspace"]


@contextmanager
def collection_workspace(staged: StagedWorkspace,
                         interface: InterfaceContract) -> Iterator[StagedWorkspace]:
    copy = clone_workspace(staged)
    try:
        if interface.module_path in copy.files:
            existing = (copy.root / interface.module_path).read_text(encoding="utf-8")
            copy = write_file(copy, interface.module_path,
                              add_missing_names(existing, interface.source))
        yield copy
    finally:
        cleanup_workspace(copy)


def add_missing_names(existing: str, interface: str) -> str:
    """`existing` plus the interface's imports and the top-level names it lacks."""
    contract = ast.parse(interface)
    try:
        have = {name for node in ast.parse(existing).body for name in _defined(node)}
    except (SyntaxError, ValueError):
        return interface                   # the module under repair doesn't even parse
    missing = [n for n in contract.body if (names := _defined(n)) and not names <= have]
    if not missing:
        return existing
    imports = [n for n in contract.body if isinstance(n, ast.Import | ast.ImportFrom)
               and getattr(n, "module", None) != "__future__"]
    extra = ast.unparse(ast.Module(body=[*imports, *missing], type_ignores=[]))
    return f"{existing}\n\n{extra}\n"


def _defined(node: ast.stmt) -> set[str]:
    match node:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return {name}
        case ast.Assign(targets=targets):
            return {t.id for t in targets if isinstance(t, ast.Name)}
        case ast.AnnAssign(target=ast.Name(id=name)) | ast.TypeAlias(name=ast.Name(id=name)):
            return {name}
    return set()
