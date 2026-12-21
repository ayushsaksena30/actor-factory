"""LLM role actors (Planner, Builder, Tester, Logic Checker) and the LLM client (LLD §4.1)."""

from actor_factory.actors.base import RoleActor, RoleOutputError, RoleReply
from actor_factory.actors.builder import BuilderActor
from actor_factory.actors.checker import LogicCheckerActor, gate_verdict
from actor_factory.actors.llm import (
    ClaudeCodeCLIClient, FakeCall, FakeLLMClient, LLMClient, LLMError, LLMResponse, LLMTimeout,
)
from actor_factory.actors.planner import PlannerActor, signatures_only
from actor_factory.actors.tester import TesterActor

__all__ = [
    "RoleActor", "RoleOutputError", "RoleReply",
    "PlannerActor", "BuilderActor", "TesterActor", "LogicCheckerActor", "gate_verdict", "signatures_only",
    "LLMClient", "LLMResponse", "LLMError", "LLMTimeout",
    "ClaudeCodeCLIClient", "FakeLLMClient", "FakeCall",
]
