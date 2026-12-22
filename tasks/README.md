# Benchmark tasks

Each directory follows the LLD layout: `spec.md`, optional `interface.py` and `inputs/`,
`holdout/test_holdout.py` (hidden from both systems) and `reference/` (a solution that
passes the holdout). Check them with `python -m actor_factory bench --check`.

| Set | Tasks | How they were chosen |
|---|---|---|
| Base | dedupe, docpatch, intervals, limiter_repair | First benchmark tasks: features and one repair. |
| Traps | billing_multi, breaker, leaderboard, orders_fsm, store_alias | Spec traps: ordering, rounding, state machines, aliasing. |
| Hard | framing, lease_queue, tristate | Multi-file or subtle rules, written to be hard for both systems. |
| High-variance | basket, ledger, patchkit, recur | **Kept because a single Haiku 5.5 (low effort) call failed them in screening.** |
| Stress | inventory_race, log_compact, cow_tree | Concurrency (barrier races, TTL, idempotency keys), a three-module log with crash-safe compaction, and copy-on-write overlays with aliasing, tombstones and rollback. Not yet run against either system. |

The high-variance set was picked because the baseline failed it, so it is biased against
the baseline and is not a typical sample. Report it separately, and score it only on
fresh runs, never on the screening runs. Opus 5.5 (high effort) solved each of these in one call,
so the specs are solvable. `patchkit` also led to the Tester and Checker aliasing
rules, so results on it are not independent evidence for those rules.
