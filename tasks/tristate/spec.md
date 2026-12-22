Create `rules.py` with `decide(layers, path)` and `visible(layers, paths, default=False)`. They decide access to paths like `docs/2024/plan`.

`layers` is a list of layers, the most important one first. A layer is a list of rules. A rule is a dict with `path` (a pattern), optionally `allow` (True, False or None) and optionally `final` (True or False; missing means False).

Patterns:
- Paths and patterns are split at `/` into segments. The empty string has no segments. Matching is case-sensitive and covers the whole path.
- `*` as a segment matches exactly one segment of any name. `**` is only valid as the last segment and matches zero or more segments. Any other segment matches only itself, so `a*` is a literal name.
- A `**` anywhere but at the end raises ValueError. That holds for every rule in every layer, even if the rule doesn't matter for the result.

One layer's winner, for a path:
- A rule without the key `allow` is switched off, as if it weren't there. `allow: None` is not the same: that rule is active.
- Of the active rules that match, the most specific one wins. Compare two patterns segment by segment from the left; the first difference decides: a literal beats `*`, `*` beats `**`, and a pattern that has ended beats one that goes on with `**`.
- If the same pattern appears more than once, `False` wins over `True`, and `True` wins over `None`. If the winning value appears both with and without `final`, it counts as final.

`decide` combines the layers and returns True, False or None:
- If any layer's winner is final, the winner of the least important such layer is the result, even if it is None.
- Otherwise the result is the first True or False among the winners, from the most important layer down. A winner with None has no opinion: the next layer is asked. Other rules of its own layer are not asked instead.
- If there is no such winner, the result is None.

`visible` returns the paths from `paths`, in the same order and with duplicates kept, that can be seen. A path can be seen if both hold:
- `decide` gives True for it, or gives None and `default` is True.
- `decide` doesn't give False for any of its ancestors. The ancestors of `a/b/c` are the empty path, `a` and `a/b`, whether or not they are in `paths`. An ancestor with None hides nothing, even if `default` is False.
