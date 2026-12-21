"""Planner: raw spec + existing code -> StructuredSpec with an InterfaceContract."""

import ast

from actor_factory.actors.base import (
    STRING, STRINGS, RoleActor, RoleOutputError, RoleReply, object_schema, render_context,
)
from actor_factory.schemas import StructuredSpec, TaskInput

__all__ = ["PlannerActor", "signatures_only"]


class PlannerActor(RoleActor):
    role = "planner"
    system = """\
You are the Planner in a code repair and feature pipeline. Turn the raw spec into a structured spec.

- mode: "repair" if existing code must be fixed, "feature" if new functionality must be added.
- requirements: numbered "R1: ...", "R2: ...". Each must be traceable to the raw spec.
- acceptance_criteria and edge_cases: concrete and testable, taken from the raw spec. Never invent behaviour.
- assumptions: anything the spec leaves open and what you assumed. Empty if nothing.
- interface.module_path: workspace-relative path of the one Python module under test, e.g. "solution/merge.py". Use the existing file if there is one.
- interface.source: valid Python with imports, signatures, type hints and docstrings only. No implementations. If an interface is given, copy it.

A separate Tester sees only your output, so it must be complete without the raw spec or the existing code."""
    schema = object_schema(
        mode={"type": "string", "enum": ["repair", "feature"]},
        summary=STRING, requirements=STRINGS, acceptance_criteria=STRINGS,
        edge_cases=STRINGS, assumptions=STRINGS,
        interface=object_schema(module_path=STRING, source=STRING),
    )

    def plan(self, task: TaskInput) -> RoleReply[StructuredSpec]:
        parts = [f"<spec>\n{task.spec_text}\n</spec>",
                 f"<existing_files>\n{render_context(task.context)}\n</existing_files>"]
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
        })
        if not spec.interface.module_path.endswith(".py"):
            raise RoleOutputError(
                f"planner: module_path is not a .py file: {spec.interface.module_path!r}")
        return RoleReply(spec, usage)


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
