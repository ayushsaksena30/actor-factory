# Actor Factory

> **Work in progress.** This is a PoC scaffold. This README will be updated as implementation and benchmarking progress.

## Overview

Actor Factory is a single-machine Python prototype for code repair and feature implementation:
- **Actors:** Claude runs (via the Anthropic API) as isolated role actors, each a Pykka `ThreadingActor`:
  - **Planner:** turns the raw spec into a structured spec.
  - **Builder:** writes the patch.
  - **Tester:** writes tests from the spec first, without seeing the Builder's code.
  - **Logic Checker:** gives a PASS/FAIL verdict.
- **Supervisor:** a deterministic controller that routes every message between actors and logs it. Repair loops are bounded:
  - at most 4 rounds
  - a per-task token and time budget
  - an AST-normalised SHA-256 hash of each patch, which stops a loop that repeats a patch.
- **Hidden Grader:** each result is graded with human-authored holdout tests that the agents never see. These tests catch "wrong but green" results.
- **Baseline:** results are compared against a matched single-agent baseline.

## Repository layout

```text
actor_factory/
├── __main__.py      # `python -m actor_factory` entry point (stub for now)
├── config.py        # run defaults: pinned model, effort, round cap, budgets, input caps
├── schemas.py       # frozen dataclasses + enums, JSON-serialisable
├── inputs/          # spec sources, file/directory ingestion (planned)
├── actors/          # Planner, Builder, Tester, Logic Checker + API client (planned)
├── supervisor/      # controller, guardrails, routing, message log (planned)
├── sandbox/         # workspace staging + pytest runner (planned)
├── grading/         # holdout grader + outcome classification (planned)
├── report/          # HTML run report (planned)
└── baseline/        # single-agent baseline (planned)
tests/               # pytest suite (schema stage)
```

## Quick checks (schema stage)

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv run --extra dev pytest          # run the test suite
uv run python -m actor_factory     # print the pinned run defaults
```

## Status

- **Current stage:** schema stage. The package skeleton, `config.py` and `schemas.py` are in place. Actors, the Supervisor loop, the sandbox, grading, reporting and the baseline are not implemented yet.
- **Later:** full documentation, usage instructions and benchmark results will come as those stages land.
