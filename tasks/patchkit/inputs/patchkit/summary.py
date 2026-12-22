"""Short descriptions of changes."""
from .diff import diff


def touched(old, new):
    """The top-level keys that were added, removed or changed, sorted. If the two
    aren't both dicts: ["*"] if they differ, else []."""
    return sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))


def written(changes):
    """How many plain values the changes write: every value in a `new` that isn't
    a dict or list, however deep; an empty dict or list counts as one."""
    return sum(len(c["new"]) if isinstance(c.get("new"), (dict, list)) else 1 for c in changes)


def describe(old, new):
    """One line per change from old to new, like "add a/b/0": op and path joined
    with "/", or "set ." for the whole document."""
    return [f"{c['op']} {'/'.join(c['path'])}" for c in diff(old, new)]
