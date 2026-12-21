"""Shared plumbing for role actors: one LLM call in, one checked record out."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import pykka

from actor_factory.actors.llm import LLMClient
from actor_factory.schemas import ContextBundle, ResourceUsage

__all__ = ["RoleActor", "RoleOutputError", "RoleReply", "object_schema",
           "render_context", "STRING", "STRINGS"]


class RoleOutputError(ValueError):
    """The model answered, but not with a valid result for this role."""


@dataclass(frozen=True, slots=True)
class RoleReply[T]:
    """What every role method resolves to: the record plus what it cost."""

    value: T
    usage: ResourceUsage


class RoleActor(pykka.ThreadingActor):
    """Base role. Holds an LLM client and its own memory, never another actor."""

    use_daemon_thread = True               # a stuck LLM call can't block process exit
    role: ClassVar[str]
    system: ClassVar[str]
    schema: ClassVar[Mapping[str, Any]]

    def __init__(self, llm: LLMClient) -> None:
        super().__init__()
        self._llm = llm

    def _ask(self, user: str) -> tuple[dict[str, Any], ResourceUsage]:
        resp = self._llm.complete(self.system, user, role=self.role, schema=self.schema)
        try:
            data = json.loads(resp.text)
        except json.JSONDecodeError as exc:
            raise RoleOutputError(f"{self.role}: reply is not JSON: {exc}") from None
        if not isinstance(data, dict):
            raise RoleOutputError(f"{self.role}: reply is not a JSON object")
        missing = [k for k in self.schema["required"] if k not in data]
        if missing:
            raise RoleOutputError(f"{self.role}: reply is missing {missing}")
        # Unreported tokens count as 0; the wall-clock budget still applies.
        usage = ResourceUsage(input_tokens=resp.input_tokens or 0,
                              output_tokens=resp.output_tokens or 0,
                              llm_calls=1, wall_clock_s=resp.duration_s)
        return data, usage

    def _decode[R](self, record: type[R], data: Mapping[str, Any]) -> R:
        """Type-check model output by decoding it as a schema record."""
        try:
            return record.from_dict(data)  # type: ignore[attr-defined]
        except (ValueError, TypeError) as exc:
            raise RoleOutputError(f"{self.role}: invalid {record.__name__}: {exc}") from None


STRING: Mapping[str, Any] = {"type": "string"}
STRINGS: Mapping[str, Any] = {"type": "array", "items": STRING}


def object_schema(**properties: Mapping[str, Any]) -> dict[str, Any]:
    """JSON Schema for an object whose properties are all required."""
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


def render_context(bundle: ContextBundle) -> str:
    """Input files as prompt text; files without text content are only named."""
    if bundle.is_empty:
        return "(no existing files)"
    parts = []
    for f in bundle.files:
        if f.content is None:
            parts.append(f'<file path="{f.rel_path}" note="binary, content not shown"/>')
        else:
            note = ' note="truncated: do not rewrite this file"' if f.truncated else ""
            parts.append(f'<file path="{f.rel_path}"{note}>\n{f.content}\n</file>')
    return "\n".join(parts)
