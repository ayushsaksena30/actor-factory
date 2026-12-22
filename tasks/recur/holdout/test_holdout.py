REF = {}
exec('from calendar import monthrange\nfrom datetime import date\n\nMAX = date.max.toordinal()\n\ndef _from(rule, low):\n    """Dates of the rule as ordinals, ascending; may leave out dates below `low` if there is no count."""\n    s = date.fromisoformat(rule["start"])\n    every, unit, o = rule.get("every", 1), rule["unit"], s.toordinal()\n    jump = rule.get("count") is None\n    if unit == "day":\n        k = max(0, (low - o) // every) if jump else 0\n        while o + k * every <= MAX:\n            yield o + k * every\n            k += 1\n    elif unit == "week":\n        days = sorted(set(rule["weekdays"])) if rule.get("weekdays") is not None else [s.weekday()]\n        if not days:\n            return\n        monday = o - s.weekday()\n        k = max(0, (low - monday) // (7 * every)) if jump else 0\n        while monday + 7 * every * k <= MAX:\n            for d in days:\n                x = monday + 7 * every * k + d\n                if o <= x <= MAX:\n                    yield x\n            k += 1\n    else:\n        step = every * (12 if unit == "year" else 1)\n        base = s.year * 12 + s.month - 1\n        k = 0\n        if jump and low > o:\n            l = date.fromordinal(min(low, MAX))\n            k = max(0, (l.year * 12 + l.month - 1 - base) // step)\n        while (base + k * step) // 12 <= 9999:\n            y, m = divmod(base + k * step, 12)\n            last = monthrange(y, m + 1)[1]\n            if s.day <= last or rule.get("month_end", "clamp") == "clamp":\n                yield date(y, m + 1, min(s.day, last)).toordinal()\n            k += 1\n\ndef _rule(rule, low=1):\n    until = date.fromisoformat(rule["until"]).toordinal() if rule.get("until") else MAX\n    n = rule.get("count")\n    for x in _from(rule, low):\n        if x > until or n == 0:\n            return\n        if n is not None:\n            n -= 1\n        yield x\n\ndef _iso(o):\n    return date.fromordinal(o).isoformat()\n\ndef _has(rule, day):\n    o = date.fromisoformat(day).toordinal()\n    for x in _rule(rule, o):\n        if x >= o:\n            return x == o\n    return False\n\ndef _special(event):\n    skip, move = set(event.get("skip", [])), event.get("move", {})\n    out = set(event.get("extra", []))\n    for a, b in move.items():\n        if a not in skip and _has(event["rule"], a):\n            out.add(b)\n    return out, skip | set(move)\n\ndef _iter(event, first):\n    """Dates >= first, ascending, once each."""\n    special, gone = _special(event)\n    special = sorted(d for d in special if d >= first)\n    i = 0\n    for o in _rule(event["rule"], date.fromisoformat(first).toordinal()):\n        d = _iso(o)\n        if d < first or d in gone:\n            continue\n        while i < len(special) and special[i] < d:\n            yield special[i]\n            i += 1\n        if i < len(special) and special[i] == d:\n            i += 1\n        yield d\n    yield from special[i:]\n\ndef between(event, first, end):\n    out = []\n    for d in _iter(event, first):\n        if d >= end:\n            break\n        out.append(d)\n    return out\n\ndef next_after(event, day):\n    return next((d for d in _iter(event, day) if d > day), None)\n\ndef generate(rule):\n    return (date.fromordinal(o) for o in _rule(rule))\n\ndef dates(event):\n    return between(event, "0001-01-01", "9999-12-32")\n\ndef agenda(events, first, end):\n    return [(d, events[i]["name"]) for d, i in sorted((d, i) for i, e in enumerate(events) for d in between(e, first, end))]\n\ndef clashes(events, first, end):\n    out = {}\n    for d, n in agenda(events, first, end):\n        out.setdefault(d, []).append(n)\n    return {d: n for d, n in out.items() if len(n) > 1}\n\ndef upcoming(events, day, n):\n    pairs = []\n    for i, e in enumerate(events):\n        got = 0\n        for d in _iter(e, day):\n            if got == n:\n                break\n            if d > day:\n                pairs.append((d, i))\n                got += 1\n    return [(d, events[i]["name"]) for d, i in sorted(pairs)[:n]]\n', REF)
import copy, random, time
from datetime import date, timedelta
import pytest
from recur.agenda import agenda, clashes, upcoming
from recur.expand import between, next_after

def ev(start, unit, name="e", skip=None, move=None, extra=None, **rule):
    e = {"name": name, "rule": {"start": start, "unit": unit, **rule}}
    for k, v in (("skip", skip), ("move", move), ("extra", extra)):
        if v is not None: e[k] = v
    return e

def b(e, first="2000-01-01", end="2030-01-01"):
    return between(e, first, end)

def test_month_end():
    assert b(ev("2023-01-31", "month", count=4)) == ["2023-01-31", "2023-02-28", "2023-03-31", "2023-04-30"]
    assert b(ev("2023-01-31", "month", count=3, month_end="skip")) == ["2023-01-31", "2023-03-31", "2023-05-31"]
    assert b(ev("2024-02-29", "year", count=3)) == ["2024-02-29", "2025-02-28", "2026-02-28"]
    assert between(ev("2024-02-29", "year", count=3, month_end="skip"), "2000-01-01", "2100-01-01") == ["2024-02-29", "2028-02-29", "2032-02-29"]

def test_weeks():
    assert b(ev("2024-01-03", "week", every=2, weekdays=[0, 4, 2], count=5)) == ["2024-01-03", "2024-01-05", "2024-01-15", "2024-01-17", "2024-01-19"]
    assert b(ev("2024-01-03", "week", weekdays=[1], count=2)) == ["2024-01-09", "2024-01-16"]
    assert b(ev("2024-01-03", "week", weekdays=[])) == [] and next_after(ev("2024-01-03", "week", weekdays=[]), "2024-01-01") is None
    assert b(ev("2024-01-07", "week", every=2, weekdays=[0, 6], count=3)) == ["2024-01-07", "2024-01-15", "2024-01-21"]

def test_until_count_and_range_ends():
    assert b(ev("2024-01-01", "day", until="2024-01-03")) == ["2024-01-01", "2024-01-02", "2024-01-03"]
    assert b(ev("2024-01-01", "day", until="2024-01-03", count=2)) == ["2024-01-01", "2024-01-02"] and b(ev("2024-01-01", "day", count=0)) == []
    assert between(ev("2024-01-01", "day"), "2024-01-02", "2024-01-04") == ["2024-01-02", "2024-01-03"]
    assert between(ev("2024-01-01", "day"), "2024-01-02", "2024-01-02") == []

def test_exceptions():
    e = ev("2024-01-01", "day", count=4, skip=["2024-01-02", "2024-01-03"], move={"2024-01-01": "2024-01-02", "2024-01-03": "2024-02-01", "2024-05-05": "2024-06-01"}, extra=["2024-01-03", "2024-01-04"])
    assert b(e) == ["2024-01-02", "2024-01-03", "2024-01-04"]
    e = ev("2024-01-01", "day", count=2, move={"2024-01-01": "2024-01-02", "2024-01-02": "2024-01-05"})
    assert b(e) == ["2024-01-02", "2024-01-05"]

def test_moved_in_and_out_of_range():
    e = ev("2024-01-01", "month", move={"2024-06-01": "2024-01-20", "2024-02-01": "2025-03-03"})
    assert between(e, "2024-01-15", "2024-03-01") == ["2024-01-20"]
    assert next_after(e, "2024-01-01") == "2024-01-20" and next_after(e, "2024-01-20") == "2024-03-01"
    assert "2025-03-03" in between(e, "2025-03-01", "2025-04-01")

def test_far_away_is_quick():
    t = time.time()
    e = ev("0001-01-01", "day", move={"9000-01-01": "9000-01-03", "9000-01-02": "0500-01-01"})
    assert between(e, "9000-01-01", "9000-01-05") == ["9000-01-03", "9000-01-04"]
    for u in ("day", "week", "month", "year"):
        assert next_after(ev("0001-01-01", u), "9990-05-05") is not None
        for d in range(1, 20):
            between(ev("0001-01-01", u, move={f"98{d:02}-01-01": "9000-01-01"}), "9000-01-01", "9000-02-01")
    assert next_after(ev("2024-01-01", "day"), "9999-12-31") is None and next_after(ev("2024-01-31", "month", every=7), "9999-12-30") in (None, "9999-12-31")
    assert time.time() - t < 5

def test_agenda_clashes_upcoming():
    evs = [ev("2024-01-01", "day", "z", count=3), ev("2024-01-02", "week", "a"), ev("2024-01-03", "month", "m")]
    assert agenda(evs, "2024-01-01", "2024-01-04") == [("2024-01-01", "z"), ("2024-01-02", "z"), ("2024-01-02", "a"), ("2024-01-03", "z"), ("2024-01-03", "m")]
    assert list(clashes(evs, "2024-01-01", "2024-01-20").items()) == [("2024-01-02", ["z", "a"]), ("2024-01-03", ["z", "m"])]
    assert upcoming(evs, "2024-01-01", 5) == [("2024-01-02", "z"), ("2024-01-02", "a"), ("2024-01-03", "z"), ("2024-01-03", "m"), ("2024-01-09", "a")]
    assert upcoming([evs[0]], "2024-01-02", 9) == [("2024-01-03", "z")] and upcoming(evs, "2024-01-01", 0) == []

def test_random_events():
    r = random.Random(4)
    day = lambda lo=0, hi=800: (date(2023, 12, 1) + timedelta(days=r.randint(lo, hi))).isoformat()
    evs = []
    for n in range(500):
        rule = {"unit": r.choice(["day", "week", "month", "year"]), "every": r.randint(1, 4)}
        if rule["unit"] == "week" and r.random() < .7: rule["weekdays"] = r.sample(range(7), r.randint(1, 4))
        if r.random() < .4: rule["month_end"] = r.choice(["skip", "clamp"])
        if r.random() < .4: rule["count"] = r.randint(0, 12)
        if r.random() < .3: rule["until"] = day(100, 800)
        e = ev(r.choice([day(0, 200), "2024-01-31", "2024-02-29", "2024-03-30", "2024-01-01"]), name=f"n{r.randint(0, 9)}", **rule)
        real = REF["between"](e, "2020-01-01", "2027-01-01") or [day()]
        pick = lambda: r.choice(real) if r.random() < .8 else day()
        if r.random() < .5: e["skip"] = [pick() for _ in range(r.randint(0, 3))]
        if r.random() < .5: e["move"] = {pick(): pick() if r.random() < .4 else day() for _ in range(r.randint(0, 3))}
        if r.random() < .3: e["extra"] = [pick() for _ in range(r.randint(0, 2))]
        before = copy.deepcopy(e)
        a, z, d = day(0, 400), day(300, 800), day()
        assert between(e, a, z) == REF["between"](e, a, z), (e, a, z)
        assert next_after(e, d) == REF["next_after"](e, d), (e, d)
        assert e == before
        evs.append(e)
        some = evs[-3:]
        assert agenda(some, a, z) == REF["agenda"](some, a, z) and clashes(some, a, z) == REF["clashes"](some, a, z)
        k = r.randint(0, 6)
        assert upcoming(some, d, k) == REF["upcoming"](some, d, k), (some, d, k)
