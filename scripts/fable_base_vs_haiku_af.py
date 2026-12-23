"""High-tier single-agent baseline vs. Actor Factory on Haiku.

Does a much stronger model working alone beat four Haiku roles with a repair
loop, and at what token cost? One `bench` call runs both systems on the same
tasks:

* baseline: `--model` / `--effort` (default claude-fable-5-2 / high);
* Actor Factory: every role pinned with the per-role flags
  (default claude-haiku-5-5 / medium), which apply to Actor Factory only.

Results go to their own folder (default reports/bench/fable_base_vs_haiku_af/)
and never replace an existing suite: the script stops if results.json is
already there. Nothing runs until you drop --dry-run.

    uv run python scripts/fable_base_vs_haiku_af.py --dry-run
    uv run python scripts/fable_base_vs_haiku_af.py --reps 3 --jobs 4
    uv run python scripts/fable_base_vs_haiku_af.py --task framing --task orders_fsm --reps 1

Compare `summary.md` with reports/bench/matched_haiku_med/: same tasks, same
Actor Factory settings, a stronger baseline. Token counts are not cost: a
Fable token is priced far above a Haiku token, so weigh them separately.
"""

import argparse
import shlex
import subprocess
import sys
import time
from pathlib import Path

ROLES = ("planner", "builder", "tester", "checker")


def command(args: argparse.Namespace, out: Path) -> list[str]:
    cmd = [sys.executable, "-m", "actor_factory", "bench",
           "--model", args.base_model, "--effort", args.base_effort,
           "--reps", str(args.reps), "--jobs", str(args.jobs), "--out", str(out)]
    for role in ROLES:
        cmd += [f"--{role}-model", args.af_model, f"--{role}-effort", args.af_effort]
    if args.baseline_max_rounds:
        cmd += ["--baseline-max-rounds", str(args.baseline_max_rounds)]
    for task in args.task:
        cmd += ["--task", task]
    return cmd


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", default="reports/bench/fable_base_vs_haiku_af", type=Path)
    p.add_argument("--base-model", default="claude-fable-5-2")
    p.add_argument("--base-effort", default="high")
    p.add_argument("--af-model", default="claude-haiku-5-5")
    p.add_argument("--af-effort", default="medium")
    p.add_argument("--task", action="append", default=[], help="only this task (repeatable; default: all)")
    p.add_argument("--reps", type=int, default=3)
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--baseline-max-rounds", type=int, default=0,
                   help="give the baseline a repair loop too (default: single pass, as in matched_haiku_med)")
    p.add_argument("--dry-run", action="store_true", help="print the command and write nothing")
    args = p.parse_args(argv)

    if (args.out / "results.json").exists():
        print(f"error: {args.out}/results.json exists; pick a new --out instead of overwriting it",
              file=sys.stderr)
        return 2
    cmd = command(args, args.out)
    print(shlex.join(cmd))
    if args.dry_run:
        return 0

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "command.txt").write_text(
        f"# {time.strftime('%Y-%m-%dT%H:%M:%S')}\n{shlex.join(cmd)}\n", encoding="utf-8")
    return subprocess.run(cmd, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
