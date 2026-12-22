"""Run defaults for Actor Factory and the single-agent baseline (docs/lld.md §2, §3).

`schemas.RunConfig` takes every default from this module. Both systems build
their config with `RunConfig()`, so they share the same pinned model, effort
setting, round cap and budgets unless a run overrides them explicitly.

This module imports nothing from the package, so `schemas` can depend on it
without an import cycle.
"""

from typing import Final

# --- Model (identical for Actor Factory and the baseline) -------------------

MODEL_ID: Final = "claude-opus-5-5"
"""Pinned model ID. Never a moving alias: results must be reproducible."""

EFFORT: Final = "high"
"""Explicit effort level (`output_config.effort`). Opus 5.5 defaults to
"medium", so it is always sent explicitly; "high" suits coding work."""

EFFORT_LEVELS: Final = ("low", "medium", "high", "xhigh", "max")

AGENT_ROLES: Final = ("planner", "builder", "tester", "checker")
"""Roles whose model and effort can be set on their own (`RunConfig.for_role`)."""

ROLE_MODELS: Final[dict[str, str | None]] = dict.fromkeys(AGENT_ROLES)
"""Per-role model overrides. None = use MODEL_ID."""

ROLE_EFFORTS: Final[dict[str, str | None]] = dict.fromkeys(AGENT_ROLES)
"""Per-role effort overrides. None = use EFFORT."""

# --- Loop control ------------------------------------------------------------

MAX_ROUNDS: Final = 4
"""1 build + up to 3 repairs."""

# --- Budgets and timeouts (per task) -----------------------------------------

TOKEN_BUDGET: Final = 200_000
"""Input + output tokens across all roles, Logic Checker included.
Estimate; check it against real per-role usage in the dry run."""

WALL_CLOCK_BUDGET_S: Final = 900.0
"""15 min per task: 10 tasks x 2 systems x 15 min."""

LLM_TIMEOUT_S: Final = 300.0
"""Per actor call (`future.get(timeout=...)`). 120 s cut off Planner calls that
would have finished: the longest call measured (Haiku 5.5, medium) took 144 s."""

SANDBOX_TIMEOUT_S: Final = 60.0
"""Per pytest run. PoC suites take seconds; this only catches hangs."""

TRACEBACK_MAX_LINES: Final = 40
"""Keeps RepairFeedback compact (assertion + last frames)."""

# --- Guardrails ---------------------------------------------------------------

ALLOW_PYTEST_CONFIG_PATCHES: Final = False
"""If False, a patch touching pytest configuration (conftest.py, pytest.ini, ...)
is rejected: it could change what the frozen tests mean."""

# --- Run logging -----------------------------------------------------------------
# Every run always writes ./logs/<YYYY-MM-DD_HH-MM-SS>/ (run.log, events.jsonl,
# summary.json, agents/<role>.log). These only control the terminal.

STREAM_LOGS: Final = False
"""If True, print each actor message to stdout as it happens (`--log-stream`)."""

LOG_PREVIEWS: Final = False
"""If True, add a one-line prompt/response preview under each message
(`--log-previews`), in the stream and in run.log."""

# --- Input ingestion caps (LLD §5) --------------------------------------------
# These guard against accidentally ingesting a huge repo or log. They are not
# yet sized against TOKEN_BUDGET: 2 MB of code is far more than 200k tokens.
# Proposed budget-derived values: 50 files / 40 KB per file / 100 KB total.

MAX_FILES: Final = 200
MAX_FILE_BYTES: Final = 200_000
MAX_TOTAL_BYTES: Final = 2_000_000
