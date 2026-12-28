# Actor Factory

Actor Factory is a single-machine Python prototype for code repair and feature implementation. It is compared against a matched single-agent baseline.

- **Actors:** Claude runs as isolated role actors, each a Pykka `ThreadingActor`. Calls go through the Claude Code CLI (`claude -p`), with `ANTHROPIC_API_KEY` removed from the child environment so the logged-in subscription is used.
  - **Planner:** turns the raw spec into a structured spec and an interface contract.
  - **Builder:** writes the patch.
  - **Tester:** writes tests from the spec only, without seeing the Builder's code.
  - **Logic Checker:** gives a PASS/FAIL verdict against the original spec, the docstrings and the pytest result.
- **Supervisor:** a deterministic controller that routes every message between actors and logs it. Actors never reference each other. Repair loops are bounded:
  - at most 4 rounds
  - a per-task token budget (200,000) and wall-clock budget (900 s), and 300 s per LLM call
  - an AST-normalised SHA-256 hash of each patch, which stops a loop that repeats a patch.
- **Hidden grader:** each result is graded with human-written holdout tests that the agents never see. These tests catch "wrong but green" results.
- **Baseline:** one model writes the code and its own tests, under the same default model, effort, limits, sandbox and grader. By default it makes a single pass; the LLD repair loop can be switched on for ablations.

## Status

| Phase | State |
|---|---|
| 1. Skeleton, schemas, input loading, sandbox | done |
| 2. Actors, Supervisor, guardrails, routing | done |
| 3. Holdout grader, HTML report, `run` / `resume`, always-on logging | done |
| 4. Matched baseline and benchmark | done: baseline, `bench` runner, 19 tasks; matched, stress and Fable-baseline runs completed (results stay local in git-ignored `reports/bench/`) |

The test suite uses a fake LLM only: `uv run --extra dev pytest`.

## Usage

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/), and a logged-in Claude Code CLI for real runs. pytest is a runtime dependency, and `run`, `resume` and `bench` check that it imports before making any LLM call.

```bash
uv run python -m actor_factory                       # print the pinned run defaults
uv run python -m actor_factory run --task-dir tasks/ledger --effort medium
uv run python -m actor_factory run --spec-file spec.md --input src/ --holdout test_holdout.py
uv run python -m actor_factory resume <run_id> --choice 1   # 1 patch code, 2 update spec, 3 inspect, 4 manual fix
```

### Models and effort per role

`--model` and `--effort` set the default for every role. Without them, the pinned defaults in `actor_factory/config.py` apply: `claude-haiku-5-5` at `medium` effort. Each role can be set on its own, and falls back to the default when it isn't:

```bash
uv run python -m actor_factory run --task-dir tasks/ledger --model claude-haiku-5-5 --effort medium \
    --planner-model claude-opus-5-5 --checker-effort high
```

The flags are `--planner-model`, `--builder-model`, `--tester-model`, `--checker-model` and the matching `--planner-effort`, `--builder-effort`, `--tester-effort` and `--checker-effort`. In code, set `RunConfig(planner_model=..., checker_effort=...)`; `RunConfig.for_role(role)` returns the resolved pair. The baseline always uses the defaults. The resolved settings are recorded in `report.json` (`role_settings`), `summary.json` (`models`), the `run.log` header, and on each role's events in `events.jsonl`.

A run writes `runs/<run_id>/` (`report.json`, `report.html`, `state.json`, the message log and payloads, and an editable `spec.md` and `workspace/` for `resume`). It always writes readable logs to `logs/<timestamp>/`: `run.log`, `events.jsonl`, `summary.json` and one log per role. Secrets and holdout text are redacted. `--log-stream` also prints the messages live.

Only scored runs count in metrics (`RunReport.is_scored`): errored runs, timeouts included, and resumed runs are left out.

**Reading `VERIFIED`.** It means the Logic Checker passed the code against the frozen tests and, when a holdout was given, the holdout passed too. Two cases weaken it, and both are flagged wherever the outcome is shown (a "Read with care" box in `report.html`, `caveat:` lines after `run`, `tests_set_aside` in bench results):

- **Tests set aside.** The Logic Checker may set aside up to 10% of the generated tests as contradicting the spec, and the run then goes to grading with those tests still failing.
- **No holdout.** Without `--holdout` (or a task's `holdout/`), nothing hidden checks the result, so it rests on the run's own tests and the Logic Checker only.

## Benchmark

```bash
uv run python -m actor_factory bench --check                     # each reference passes its holdout, each starter fails it (no LLM)
uv run python -m actor_factory bench --model claude-haiku-5-5 --effort medium --reps 5 --jobs 4
uv run python -m actor_factory bench --task ledger --task recur --reps 3
uv run python -m actor_factory bench --baseline-max-rounds 4      # the baseline repairs too (LLD mode)
uv run python -m actor_factory bench --model claude-haiku-5-5 --checker-model claude-opus-5-5
```

The baseline makes a strict single pass by default (`--baseline-single-pass`): one call, then its own tests and the holdout run once. `--baseline-max-rounds N` gives it a repair loop of up to N rounds. Actor Factory always uses `--max-rounds` (default 4). The `bench` model and effort flags are the same as for `run`, and the per-role ones apply to Actor Factory only.

`bench` loads each task once and gives the same `TaskInput` to both systems. Results go to `reports/bench/<timestamp>/`:

- `results.json`: one row per run, with `holdout_passed`, `wrong_but_green`, `tests_set_aside`, `rounds`, `tokens`, `wall_clock_s`, `timeout` and `error`.
- `summary.json` and `summary.md`: per-task and total figures, and paired AF wins and losses by repetition.

Each task in `tasks/<task_id>/` has a `spec.md`, optional `interface.py` and `inputs/`, `holdout/test_holdout.py` and a `reference/` solution. `holdout/` and `reference/` are never loaded into an agent's context. See `tasks/README.md` for where the tasks came from.

## Safety and isolation

**The pytest sandbox is not a security boundary.** Generated code and generated tests run as your user, on your machine, with your network and filesystem access. The sandbox only gives each run a scratch copy of the workspace, a minimal environment (no API keys or `PYTEST_ADDOPTS`), plugin autoloading off and a hard timeout that kills the process group. Run it only on code and specs you trust, ideally in a throwaway VM or container. Container isolation is planned but not built.

- Directory inputs skip likely secret files (`.env`, `*.env`, `*.pem`, `*.key`, `id_rsa*`, `id_ecdsa*`, `.npmrc`, `.pypirc`, `credentials.json`, `secrets.yaml`, `service-account*.json` and similar; see `actor_factory/inputs/ignore.py`). A file named explicitly with `--input` is always loaded.
- Role calls run `claude -p` with no tools, no MCP servers and no saved session, so the models cannot touch your files directly; only the sandbox runs their code.
- `runs/`, `logs/` and `reports/` are git-ignored. `logs/` and `report.html` redact secrets and holdout text. `runs/<run_id>/` keeps full code because `resume` needs it, but secret environment values and token-shaped strings (`sk-ant-…`, `ghp_…`) are masked as `[redacted]` in `state.json`, `report.json`, `messages.jsonl`, `payloads/` and `workspace/`, and holdout text is never written there. A secret in some other shape is not caught, so still read a `runs/` folder before sharing it.

## Repository layout

```text
actor_factory/
├── __main__.py      # `python -m actor_factory` → cli.main
├── cli.py           # run, resume and bench subcommands
├── config.py        # pinned model, effort, round cap, budgets, timeouts, input caps
├── schemas.py       # frozen, JSON-serialisable records and enums
├── inputs/          # spec sources, file/directory ingestion, ignore rules, caps
├── actors/          # Planner, Builder, Tester, Logic Checker + Claude CLI and fake clients
├── supervisor/      # controller, guardrails, routing, message log, resume state
├── sandbox/         # workspace staging + pytest runner
├── grading/         # holdout grader + outcome classification
├── report/          # self-contained HTML run report with the drift UI
├── baseline/        # SingleAgentBaseline
└── benchmark/       # runner, summary and task checks behind `bench`
tasks/               # 19 benchmark tasks
tests/               # pytest suite (fake LLM only)
```

## Design docs and license

The HLD and LLD live outside this repository; `docs/lld.md` references in docstrings (and "LLD §…") point to that document. There is no `LICENSE` file yet, so no reuse terms are granted; add one before sharing the code outside INDX.
