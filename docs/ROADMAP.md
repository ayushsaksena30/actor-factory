# Roadmap after the PoC

The PoC froze on 2026-12-22. These are the next milestones, in suggested order. None is started.

## 1. Container isolation for the sandbox

**Why:** the pytest sandbox is not a security boundary. Generated code runs as the user, with network and filesystem access (`actor_factory/sandbox/runner.py`).

**Plan:**
- Run each pytest call in a short-lived container (Docker or Podman, falling back to `bwrap` on Linux). Use a read-only image with Python and pytest, no network (`--network none`), a tmpfs workspace, CPU, memory and PID limits, and a non-root user.
- Keep the `SandboxRunner` interface, so the Supervisor, the baseline and the grader don't change. Select the backend with a config flag, keeping the current local runner for tests.
- Copy only the staged workspace in and the pytest report out.

**Done when:** a test that opens a socket, writes outside the workspace or forks without limit fails inside the container, and the matched suite's results don't move.

## 2. Out-of-process verdict signing

**Why:** the outcome (`VERIFIED`, `WRONG_BUT_GREEN`, …) and the holdout result are written by the same process that runs generated code, so in principle that code can tamper with what gets recorded.

**Plan:**
- Move holdout grading and outcome classification into a separate grader process, or container, that alone holds the holdout and a signing key.
- It signs a small record: the run id, the patch's AST hash, the frozen test hash, the holdout result, the outcome and any caveats (tests set aside, no holdout).
- `report.json`, `bench` and the HTML report show "signed" or "unsigned". `bench` scores only signed runs.

**Done when:** editing `report.json` or `results.json` by hand is detected, and the agents' code never shares a process with the key.

## 3. Redaction of `runs/`

**Why:** `logs/` and `report.html` are redacted, but `runs/<run_id>/payloads/`, `state.json` and `workspace/` keep full content because `resume` needs it.

**Plan:**
- Pass payloads and state through the existing `Redactor` (environment secrets and secret-shaped strings) before writing. Keep resume-critical raw content in one opt-in file, mode `0600`, outside any folder meant for sharing.
- Add an `export <run_id>` command that writes a share-safe copy (redacted, holdout-free), and make that the documented way to share a run.
- Add a test that plants a fake secret in the environment and input, then searches every file under `runs/` for it.

**Done when:** that test passes and `resume` still works on every choice.

## 4. StackBench evaluation

**Why:** every task in `tasks/` was written with Claude for this project, and some were kept because the baseline failed them. Results on an external benchmark would remove that bias.

**Plan:**
- Scope [StackBench](https://stackbench.org/): its task format, licence, grading method, and whether it has hidden tests that can serve as the holdout.
- Write an adapter that turns its tasks into the `tasks/<id>/` layout (`spec.md`, `inputs/`, `holdout/`), and confirm with `bench --check`.
- Run the matched comparison, including a baseline with the same repair budget (`--baseline-max-rounds 4`), so the role split is measured separately from the retry loop.
- Report pass rate, `WRONG_BUT_GREEN`, set-aside counts, tokens and time, with confidence intervals.

**Done when:** a results folder exists for a fixed StackBench subset, with the adapter and the exact commands committed.
