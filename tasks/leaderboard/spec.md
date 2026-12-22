Create `leaderboard.py` with `leaderboard(entries, top=None, lower_is_better=False)`.

The docstring in the interface is older than this spec. Keep the signature, but where the two disagree, this spec is right.

`entries` is an iterable of `(name, score)` pairs. A score is a number, or None if the player didn't finish that attempt. Return a list of `(rank, name, score)` tuples.

- A player may have several entries. Only the best score counts: the highest, or the lowest if `lower_is_better`. None never beats a number. Names are the same player only if they are identical, including case.
- Players with equal scores share a rank, and the ranks after them are skipped: 1, 2, 2, 4.
- Players sharing a rank are listed alphabetically ignoring case. If two names differ only in case, the one that sorts first in plain Python string order comes first.
- `top` limits by rank, not by row count: return every player whose rank is `top` or better. With ranks 1, 2, 2, 4, `top=2` returns three rows. `top=0` returns `[]`. A negative `top` raises ValueError, even if there are no entries.
- Players with only None scores have rank None and score None. They come after all ranked players, in the same alphabetical order. They are included only if `top` is None.
- A score of 0 is an ordinary score.
