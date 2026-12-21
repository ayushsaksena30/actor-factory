"""Planner: raw spec + existing code -> StructuredSpec with an InterfaceContract."""

import ast

from actor_factory.actors.base import (
    STRING, STRINGS, RoleActor, RoleOutputError, RoleReply, object_schema, render_context,
)
from actor_factory.schemas import ContextBundle, StructuredSpec, TaskInput

__all__ = ["PlannerActor", "documented_api", "is_test_file", "module_signatures", "signatures_only"]

_MAX_MODULES = 40


class PlannerActor(RoleActor):
    role = "planner"
    system = """\
You are the Planner in a code repair and feature pipeline. Turn the raw spec into a structured spec.

- mode: "repair" if existing code must be fixed, "feature" if new functionality must be added.
- requirements: numbered "R1: ...", "R2: ...". Each must be traceable to the raw spec. Whenever callers pass or receive dicts, records or formatted text, give the exact keys, value types and format, copied from the spec or the existing code.
- acceptance_criteria: one concrete, testable example per requirement, taken from the raw spec. Never invent behaviour. An example must obey every requirement at once, not only the one it illustrates: check rules that apply everywhere (clocks, ordering, limits) before writing its result.
- edge_cases: only cases that no requirement or acceptance criterion already covers. Never state the same thing twice.
- assumptions: anything the spec leaves open and what you assumed. Empty if nothing. Never put an assumption in another field.
- interface.module_path: workspace-relative path of the one Python module under test, e.g. "solution/merge.py". Use the existing file if there is one.
- interface.source: valid Python with imports, signatures, type hints and one-line docstrings only. No implementations. If an interface is given, it is used as is: return "".

A separate Tester sees only your output, so it must be complete without the raw spec or the existing code."""
    schema = object_schema(
        mode={"type": "string", "enum": ["repair", "feature"]},
        summary=STRING, requirements=STRINGS, acceptance_criteria=STRINGS,
        edge_cases=STRINGS, assumptions=STRINGS,
        interface=object_schema(module_path=STRING, source=STRING),
    )

    def plan(self, task: TaskInput) -> RoleReply[StructuredSpec]:
        parts = [f"<spec>\n{task.spec_text}\n</spec>"]
        if not task.context.is_empty:
            parts.append(f"<existing_files>\n{render_context(task.context)}\n</existing_files>")
        if task.interface_code is not None:
            parts.append(f"<given_interface>\n{task.interface_code}\n</given_interface>")
        if task.mode is not None:
            parts.append(f"The mode is fixed: {task.mode.value}.")
        data, usage = self._ask("\n\n".join(parts))

        interface = data["interface"]
        if not isinstance(interface, dict) or not isinstance(interface.get("source"), str):
            raise RoleOutputError("planner: interface must have a module_path and a source")
        provided = task.interface_code is not None
        source = task.interface_code if provided else signatures_only(interface["source"])
        spec = self._decode(StructuredSpec, {
            **data,
            "task_id": task.task_id,
            "mode": task.mode.value if task.mode is not None else data["mode"],
            "interface": {**interface, "source": source, "provided": provided},
            "modules": module_signatures(task.context, skip=interface.get("module_path")),
        })
        if not spec.interface.module_path.endswith(".py"):
            raise RoleOutputError(
                f"planner: module_path is not a .py file: {spec.interface.module_path!r}")
        return RoleReply(spec, usage)


def module_signatures(context: ContextBundle, skip: str | None = None) -> list[str]:
    """One line per existing module: its path and public names with their
    arguments. Tells the Tester where to import from. Bodies, docstrings,
    comments, default values and constants' values are left out."""
    lines = []
    for f in context.files:
        if (not f.rel_path.endswith(".py") or f.content is None or f.rel_path == skip
                or is_test_file(f.rel_path)):
            continue
        try:
            names = [n for node in ast.parse(f.content).body for n in _public(node)]
        except (SyntaxError, ValueError):
            continue
        if names:
            lines.append(f"{f.rel_path}: {'; '.join(names)}")
    return lines[:_MAX_MODULES]


def is_test_file(rel_path: str) -> bool:
    *folders, name = rel_path.split("/")
    return name.startswith("test_") or name == "conftest.py" or "tests" in folders


def documented_api(source: str) -> str:
    """The public functions, classes and methods of a module that have a
    docstring, with their arguments and the docstring. No bodies or comments."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return ""
    lines = [doc] if (doc := ast.get_docstring(tree)) else []

    def visit(body: list[ast.stmt], prefix: str) -> None:
        for node in body:
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                continue
            if node.name.startswith("_") and node.name != "__init__":
                continue
            is_class = isinstance(node, ast.ClassDef)
            if doc := ast.get_docstring(node):
                args = "" if is_class else f"({_arguments(node.args)})"
                lines.append(f"{prefix}{node.name}{args}: {' '.join(doc.split())}")
            if is_class:
                visit(node.body, f"{prefix}{node.name}.")

    visit(tree.body, "")
    return "\n".join(lines)


def _public(node: ast.stmt) -> list[str]:
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef() if not node.name.startswith("_"):
            return [f"{node.name}({_arguments(node.args)})"]
        case ast.ClassDef() if not node.name.startswith("_"):
            methods = [f"{m.name}({_arguments(m.args)})" for m in node.body
                       if isinstance(m, ast.FunctionDef | ast.AsyncFunctionDef)
                       and (m.name == "__init__" or not m.name.startswith("_"))]
            return [f"class {node.name}[{', '.join(methods)}]"]
        case ast.Assign(targets=targets):
            return [t.id for t in targets if isinstance(t, ast.Name) and not t.id.startswith("_")]
        case ast.AnnAssign(target=ast.Name(id=name)) if not name.startswith("_"):
            return [name]
    return []


def _arguments(args: ast.arguments) -> str:
    """Names only; `=...` marks an optional one."""
    plain = [*args.posonlyargs, *args.args]
    first_default = len(plain) - len(args.defaults)
    out = [a.arg + ("=..." if i >= first_default else "") for i, a in enumerate(plain)]
    if args.vararg or args.kwonlyargs:
        out.append(f"*{args.vararg.arg if args.vararg else ''}")
    out += [a.arg + ("=..." if d else "") for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True)]
    if args.kwarg:
        out.append(f"**{args.kwarg.arg}")
    return ", ".join(out)


def signatures_only(source: str) -> str:
    """Replace every function body with its docstring and `...`.

    The contract is shown to the Tester, so this is enforced in code rather
    than trusted to the prompt: no implementation can leak through it.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as exc:
        raise RoleOutputError(f"planner: interface is not valid Python: {exc}") from None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            has_doc = ast.get_docstring(node, clean=False) is not None
            node.body = [*node.body[:has_doc], ast.Expr(ast.Constant(...))]
    return ast.unparse(tree) + "\n"
