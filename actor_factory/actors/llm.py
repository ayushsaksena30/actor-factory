"""LLM access for the role actors: one protocol, a real client and a fake.

`ClaudeCodeCLIClient` runs headless Claude Code (`claude -p`) on the logged-in
subscription. Each call is one stateless subprocess, so roles share no history:

* cwd is a fresh empty dir and every tool is disabled, so a role sees only its
  prompt. The Tester can't go and read the Builder's code from disk.
* `--safe-mode` keeps the user's CLAUDE.md, hooks, skills and plugins out, so
  runs don't depend on personal settings.
* API credentials are removed from the child env; otherwise the CLI would
  bill the API key instead of using the subscription.
"""

import json
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from actor_factory.schemas import RunConfig

__all__ = ["LLMError", "LLMTimeout", "LLMResponse", "LLMClient",
           "ClaudeCodeCLIClient", "FakeCall", "FakeLLMClient", "STRIPPED_ENV"]

STRIPPED_ENV = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",   # would replace the subscription login
    "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_EFFORT",   # could conflict with --effort
    "CLAUDECODE",                                  # set when launched from inside Claude Code
)


class LLMError(RuntimeError):
    """The LLM call failed or returned something unusable (an infra error)."""


class LLMTimeout(LLMError):
    """The LLM call exceeded its timeout."""


@dataclass(frozen=True, slots=True)
class LLMResponse:
    text: str
    duration_s: float
    input_tokens: int | None = None        # all input, cached or not; None = not reported
    output_tokens: int | None = None
    raw_meta: Mapping[str, Any] = field(default_factory=dict)


@runtime_checkable
class LLMClient(Protocol):
    """Must be safe to call from several actor threads at once."""

    def complete(self, system: str, user: str, *, role: str,
                 schema: Mapping[str, Any] | None = None) -> LLMResponse:
        """One stateless call. With `schema`, `text` is JSON matching it."""
        ...


class ClaudeCodeCLIClient:
    def __init__(self, config: RunConfig | None = None, *, executable: str = "claude") -> None:
        self._config = config or RunConfig()
        self._executable = executable

    def complete(self, system: str, user: str, *, role: str,
                 schema: Mapping[str, Any] | None = None) -> LLMResponse:
        cfg = self._config
        model, effort = cfg.for_role(role)     # per-role override, else the run's default
        cmd = [self._executable, "-p", "--output-format", "json",
               "--model", model, "--effort", effort,
               "--tools", "", "--strict-mcp-config", "--safe-mode",
               "--no-session-persistence", "--system-prompt", system]
        if schema is not None:
            cmd += ["--json-schema", json.dumps(schema)]
        env = {k: v for k, v in os.environ.items() if k not in STRIPPED_ENV}

        start = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="af-llm-") as empty_dir:
            try:
                # The prompt goes through stdin: it can exceed the argv size limit.
                proc = subprocess.run(cmd, input=user, capture_output=True, encoding="utf-8",
                                      cwd=empty_dir, env=env, timeout=cfg.llm_timeout_s)
            except subprocess.TimeoutExpired:
                raise LLMTimeout(f"{role}: claude exceeded {cfg.llm_timeout_s:g}s") from None
            except OSError as exc:
                raise LLMError(f"{role}: cannot run {self._executable!r}: {exc}") from None
        return _parse_cli_output(proc, role, time.monotonic() - start)


def _parse_cli_output(proc: subprocess.CompletedProcess[str], role: str,
                      duration_s: float) -> LLMResponse:
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        detail = (proc.stderr or proc.stdout).strip()[:500]
        raise LLMError(f"{role}: claude exit {proc.returncode}, no JSON result: {detail}")
    text = data.get("result")
    if (proc.returncode != 0 or data.get("is_error") or data.get("subtype") != "success"
            or data.get("stop_reason") == "refusal" or not isinstance(text, str)):
        raise LLMError(f"{role}: claude exit {proc.returncode}, subtype={data.get('subtype')}, "
                       f"stop_reason={data.get('stop_reason')}: {str(text)[:500]}")

    usage = data.get("usage") or {}
    # `input_tokens` alone excludes cached input, which is nearly all of it.
    inputs = [usage[k] for k in ("input_tokens", "cache_creation_input_tokens",
                                 "cache_read_input_tokens") if usage.get(k) is not None]
    return LLMResponse(
        text=text,
        duration_s=duration_s,
        input_tokens=sum(inputs) if inputs else None,
        output_tokens=usage.get("output_tokens"),
        raw_meta={k: data[k] for k in ("session_id", "stop_reason", "num_turns",
                                       "total_cost_usd", "modelUsage") if k in data},
    )


# ---------------------------------------------------------------------------
# Fake, for tests and offline demos
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FakeCall:
    role: str
    system: str
    user: str


type FakeReply = str | Mapping[str, Any] | LLMResponse | Exception | Callable[[FakeCall], Any]


class FakeLLMClient:
    """Scripted replies per role, used in order. Every call is recorded.

    A reply may be text, a mapping (sent as JSON), an LLMResponse, an exception
    to raise, or a function of the call returning any of these.
    """

    def __init__(self, script: Mapping[str, Sequence[FakeReply]], *,
                 input_tokens: int = 100, output_tokens: int = 50) -> None:
        self._script = {role: list(replies) for role, replies in script.items()}
        self._tokens = (input_tokens, output_tokens)
        self._lock = threading.Lock()
        self.calls: list[FakeCall] = []

    def calls_for(self, role: str) -> list[FakeCall]:
        return [c for c in self.calls if c.role == role]

    def complete(self, system: str, user: str, *, role: str,
                 schema: Mapping[str, Any] | None = None) -> LLMResponse:
        call = FakeCall(role, system, user)
        with self._lock:
            self.calls.append(call)
            if not self._script.get(role):
                raise LLMError(f"FakeLLMClient has no reply left for {role!r}")
            reply: Any = self._script[role].pop(0)
        if callable(reply):
            reply = reply(call)            # outside the lock: it may block
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, LLMResponse):
            return reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return LLMResponse(text, 0.0, *self._tokens)
