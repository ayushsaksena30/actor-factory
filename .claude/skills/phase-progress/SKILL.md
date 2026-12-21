---
name: phase-progress
description: Generate an evidence-based phase-progress report for the Actor Factory repo (Phase 1 skeleton/schemas/inputs/sandbox, Phase 2 actors/supervisor/tests, Phase 3 holdout grader/HTML report/CLI resume, Phase 4 matched baseline/benchmark) as a self-contained HTML page plus an SVG chart. Use when the user asks how far along the project is, for a progress/status report, % complete per phase, or what deliverables remain.
---

# Phase-progress report

Percentages come from a script that measures the repo. They are never estimated by hand. The script reads the code, git status, the docs and a fresh pytest run. It writes only to its output folder.

## Steps

1. **Run the script** from the repo root (it takes about 15 s, because it runs the full test suite):

   ```bash
   uv run python .claude/skills/phase-progress/scripts/progress_report.py
   ```

   Options:
   - `--out DIR` sets the output folder (default `reports/progress/`).
   - `--no-tests` skips pytest. Every test credit is then 0, so say so in the report.
   - `--lld PATH` points at the LLD (default `../docs/lld.md`).
   - `--runs-dir DIR` points at the run reports (default `runs/`).

2. **Check the output.** The script writes three files to the output folder:
   - `progress_report.html`: a self-contained page with no external assets, which also works in dark mode.
   - `progress.svg`: the phase bars on their own.
   - `progress.json`: all the raw numbers.

   Render the page before reporting it, for example:

   ```bash
   "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless --screenshot=<out>/page.png --window-size=1200,2600 file://<out>/progress_report.html
   ```

   Look at the screenshot for overlapping or clipped text.

3. **Report back in chat:**
   - the overall % and each phase's % complete and remaining;
   - the remaining deliverables;
   - stub packages and modules that are in the LLD but not in the repo;
   - test-collection errors or failing tests;
   - that timings come from the synthetic test suite unless `runs/` holds real reports;
   - the path of the HTML file.

   Optionally, publish it as an artifact.

## Scoring rules (keep them; don't inflate)

- **Code deliverables** add up three parts:
  - **60%** for being built: the required symbols and files exist in non-stub code, credited in proportion.
  - **30%** for the share of mapped tests that pass.
  - **10%** if every file involved is committed and unmodified.

  Test and commit credit count only once something is built.
- **Evidence deliverables** (live run, benchmark tasks, full run) score only from what is on disk: `runs/*/report.json` and `tasks/*/{spec.md,holdout/test_holdout.py,reference/}`. A manual smoke run outside `runs/`, or a run mentioned only in chat, scores **0**. You may mention it in chat as unverified.
- **Stubs score 0.** A docstring-only module defines nothing.
- **Partial credit** goes only to the alternatives listed in `PHASES`. For example, holdout grading that runs inline in `controller._grade` earns half of the "built" share, because the `grading/` module the LLD calls for is a stub.
- **A file that fails collection** counts as a failed test for every deliverable mapped to it.
- **Phases are weighted equally, and so are the deliverables within a phase.**

## Maintaining it

Deliverables, their required symbols and their test mappings live in the `PHASES` list at the top of `scripts/progress_report.py`. When a module is added or renamed (for example `cli.py`, `report/exporter.py`, `baseline/single_agent.py`, or a benchmark script), update the matching entry instead of overriding a percentage. If a new test file isn't picked up, add its `file::name-glob` to that deliverable's `tests`.

## Rules

- **Never modify application source, tests or docs** while making the report. Output goes only to `--out`.
- **Don't commit the output** unless the user asks. `reports/` is not git-ignored, so suggest a scratch `--out` path or a `.gitignore` entry instead.
- **Always label timings honestly.** The pytest time and anything measured through `FakeLLMClient` are *synthetic*. Only `runs/*/report.json` produced by the real CLI counts as *live*.
