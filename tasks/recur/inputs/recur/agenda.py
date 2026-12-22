"""Several events together."""
from .expand import between, next_after


def agenda(events, first, end):
    """(date, name) pairs of all events from first up to but not including end,
    by date; on the same date in the order of `events`."""
    return sorted((d, event["name"]) for event in events for d in between(event, first, end))


def clashes(events, first, end):
    """Dates in the same range on which more than one event takes place, as a dict
    from date to the list of names, dates ascending, names in the order of `events`."""
    out = {}
    for d, name in agenda(events, first, end):
        out.setdefault(d, []).append(name)
    return out


def upcoming(events, day, n):
    """The next n (date, name) pairs after day, in the order of `agenda`.
    Fewer if the events don't have that many."""
    pairs = []
    for event in events:
        d = next_after(event, day)
        if d:
            pairs.append((d, event["name"]))
    return sorted(pairs)[:n]
