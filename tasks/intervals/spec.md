Create `intervals.py` with `merge_intervals(intervals)`.

It merges closed integer ranges. Each item is a `(start, end)` pair (tuple or list) and covers every integer from start to end, both included.

- Return a list of `(start, end)` tuples, sorted from lowest to highest, with no two ranges that could still be merged.
- Ranges merge if they overlap or if no integer lies between them: `(1, 2)` and `(3, 4)` become `(1, 4)`, but `(1, 2)` and `(4, 5)` stay separate.
- `None` as start means unbounded below. `None` as end means unbounded above. Unbounded ends are returned as `None`.
- If both ends are integers and start > end, the pair was written backwards: swap it.
- An item that is `None` is skipped. If `intervals` itself is `None` or empty, return `[]`.
- Never modify the input. `intervals` may be any iterable, including a generator.
