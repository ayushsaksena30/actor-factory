from calendar import monthrange
from datetime import date

MAX = date.max.toordinal()

def _from(rule, low):
    """Dates of the rule as ordinals, ascending; may leave out dates below `low` if there is no count."""
    s = date.fromisoformat(rule["start"])
    every, unit, o = rule.get("every", 1), rule["unit"], s.toordinal()
    jump = rule.get("count") is None
    if unit == "day":
        k = max(0, (low - o) // every) if jump else 0
        while o + k * every <= MAX:
            yield o + k * every
            k += 1
    elif unit == "week":
        days = sorted(set(rule["weekdays"])) if rule.get("weekdays") is not None else [s.weekday()]
        if not days:
            return
        monday = o - s.weekday()
        k = max(0, (low - monday) // (7 * every)) if jump else 0
        while monday + 7 * every * k <= MAX:
            for d in days:
                x = monday + 7 * every * k + d
                if o <= x <= MAX:
                    yield x
            k += 1
    else:
        step = every * (12 if unit == "year" else 1)
        base = s.year * 12 + s.month - 1
        k = 0
        if jump and low > o:
            l = date.fromordinal(min(low, MAX))
            k = max(0, (l.year * 12 + l.month - 1 - base) // step)
        while (base + k * step) // 12 <= 9999:
            y, m = divmod(base + k * step, 12)
            last = monthrange(y, m + 1)[1]
            if s.day <= last or rule.get("month_end", "clamp") == "clamp":
                yield date(y, m + 1, min(s.day, last)).toordinal()
            k += 1

def _rule(rule, low=1):
    until = date.fromisoformat(rule["until"]).toordinal() if rule.get("until") else MAX
    n = rule.get("count")
    for x in _from(rule, low):
        if x > until or n == 0:
            return
        if n is not None:
            n -= 1
        yield x

def _iso(o):
    return date.fromordinal(o).isoformat()

def _has(rule, day):
    o = date.fromisoformat(day).toordinal()
    for x in _rule(rule, o):
        if x >= o:
            return x == o
    return False

def _special(event):
    skip, move = set(event.get("skip", [])), event.get("move", {})
    out = set(event.get("extra", []))
    for a, b in move.items():
        if a not in skip and _has(event["rule"], a):
            out.add(b)
    return out, skip | set(move)

def _iter(event, first):
    """Dates >= first, ascending, once each."""
    special, gone = _special(event)
    special = sorted(d for d in special if d >= first)
    i = 0
    for o in _rule(event["rule"], date.fromisoformat(first).toordinal()):
        d = _iso(o)
        if d < first or d in gone:
            continue
        while i < len(special) and special[i] < d:
            yield special[i]
            i += 1
        if i < len(special) and special[i] == d:
            i += 1
        yield d
    yield from special[i:]

def between(event, first, end):
    out = []
    for d in _iter(event, first):
        if d >= end:
            break
        out.append(d)
    return out

def next_after(event, day):
    return next((d for d in _iter(event, day) if d > day), None)

def generate(rule):
    return (date.fromordinal(o) for o in _rule(rule))

def dates(event):
    return between(event, "0001-01-01", "9999-12-32")

def agenda(events, first, end):
    return [(d, events[i]["name"]) for d, i in sorted((d, i) for i, e in enumerate(events) for d in between(e, first, end))]

def clashes(events, first, end):
    out = {}
    for d, n in agenda(events, first, end):
        out.setdefault(d, []).append(n)
    return {d: n for d, n in out.items() if len(n) > 1}

def upcoming(events, day, n):
    pairs = []
    for i, e in enumerate(events):
        got = 0
        for d in _iter(e, day):
            if got == n:
                break
            if d > day:
                pairs.append((d, i))
                got += 1
    return [(d, events[i]["name"]) for d, i in sorted(pairs)[:n]]
