REF = {}
exec('class Ledger:\n    def __init__(self):\n        self.floors, self._b, self._closed = {}, {}, None     # id -> (requested, booked, sums, n)\n\n    def open(self, account, floor=0):\n        if account in self.floors:\n            raise ValueError("exists")\n        self.floors[account] = floor\n\n    def _sums(self, entries):\n        s = {}\n        for a, c in entries:\n            s[a] = s.get(a, 0) + c\n        return s\n\n    def post(self, id, day, entries):\n        if id.endswith("!"):\n            raise ValueError("reserved")\n        return self._post(id, day, self._sums(entries))\n\n    def _post(self, id, day, sums):\n        core = {a: c for a, c in sums.items() if c}\n        if id in self._b:\n            if self._b[id][0] == day and self._b[id][2] == core:\n                return False\n            raise ValueError("different content")\n        if any(a not in self.floors for a in sums) or sum(sums.values()):\n            raise ValueError("bad entries")\n        booked = day if self._closed is None else max(day, self._closed + 1)\n        for a, c in core.items():\n            days = {booked} | {d for d, _, _ in self.lines(a) if d > booked}\n            if any(self.balance(a, d) + c < self.floors[a] for d in days):\n                raise ValueError("floor")\n        self._b[id] = (day, booked, core, len(self._b))\n        return True\n\n    def close(self, day):\n        self._closed = day if self._closed is None else max(day, self._closed)\n\n    def reverse(self, id, day):\n        if id not in self._b or id.endswith("!"):\n            raise ValueError("can\'t reverse")\n        if id + "!" in self._b:\n            return False\n        if day < self._b[id][1]:\n            raise ValueError("too early")\n        return self._post(id + "!", day, {a: -c for a, c in self._b[id][2].items()})\n\n    def balance(self, account, day):\n        if account not in self.floors:\n            raise ValueError("unknown")\n        return sum(b[2].get(account, 0) for b in self._b.values() if b[1] <= day)\n\n    def lines(self, account):\n        rows = sorted((b[1], b[3], i, b[2][account]) for i, b in self._b.items() if account in b[2])\n        return [(d, i, c) for d, _, i, c in rows]\n\ndef statement(ledger, account, first, last):\n    bal = opening = ledger.balance(account, first - 1)\n    rows = []\n    for d, i, c in ledger.lines(account):\n        if first <= d <= last:\n            bal += c\n            rows.append((d, i, c, bal))\n    return {"opening": opening, "rows": rows, "closing": bal}\n\ndef lowest(ledger, account, first, last):\n    days = {first} | {d for d, _, _ in ledger.lines(account) if first <= d <= last}\n    b, d = min((ledger.balance(account, d), d) for d in days)\n    return d, b\n\ndef headroom(ledger, account, day):\n    days = {day} | {d for d, _, _ in ledger.lines(account) if d > day}\n    return min(ledger.balance(account, d) for d in days) - ledger.floors[account]\n', REF)
import copy, random
import pytest
from ledger.book import Ledger
from ledger.statement import headroom, lowest, statement

def L(cls=Ledger):
    l = cls()
    l.open("w", -10**9); l.open("a"); l.open("b", -50)
    return l

def bad(f, *a):
    with pytest.raises(ValueError):
        f(*a)

def test_backdated_booking_must_not_break_later_days():
    l = L()
    l.post("1", 1, [("w", -100), ("a", 100)]); l.post("2", 5, [("a", -80), ("w", 80)])
    bad(l.post, "3", 2, [("a", -30), ("w", 30)])
    assert l.balance("a", 9) == 20 and l.post("3", 2, [("a", -20), ("w", 20)]) is True

def test_later_money_does_not_help_earlier_days():
    l = L()
    l.post("1", 10, [("w", -100), ("a", 100)])
    bad(l.post, "2", 9, [("a", -1), ("w", 1)])
    assert l.post("2", 10, [("a", -100), ("w", 100)])

def test_order_within_batch_and_day_does_not_matter():
    l = L()
    assert l.post("1", 1, [("a", -50), ("w", -10), ("a", 60)]) and l.lines("a") == [(1, "1", 10)]

def test_idempotency():
    l = L()
    e = [("w", -5), ("a", 2), ("a", 3)]
    assert l.post("1", 1, e) and l.post("1", 1, [("a", 5), ("w", -5)]) is False and l.post("1", 1, [("a", 5), ("w", -5), ("b", 0)]) is False
    bad(l.post, "1", 2, e); bad(l.post, "1", 1, [("a", 4), ("w", -4)])
    e.append(("b", 9)); l.lines("a").append(1)
    assert l.post("1", 1, [("a", 5), ("w", -5)]) is False and l.lines("a") == [(1, "1", 5)]

def test_failed_post_changes_nothing_and_frees_the_id():
    l = L()
    for e in ([("w", -5), ("a", 6)], [("w", -5), ("zz", 5)], [("w", 60), ("a", 1), ("b", -61)], [("zz", 0)]):
        bad(l.post, "1", 1, e)
        assert l.lines("w") == [] and l.balance("a", 9) == 0
    assert l.post("1", 1, [("w", 50), ("b", -50)])

def test_close():
    l = L()
    l.close(0)
    assert l.post("z", 0, [("w", -1), ("a", 1)]) and l.lines("a") == [(1, "z", 1)]
    l.close(5); l.close(3)
    assert l.post("1", 2, [("w", -9), ("a", 9)]) and l.lines("a")[1] == (6, "1", 9)
    assert l.post("1", 2, [("w", -9), ("a", 9)]) is False
    bad(l.post, "1", 6, [("w", -9), ("a", 9)])

def test_reverse():
    l = L()
    l.close(3); l.post("1", 1, [("w", -9), ("a", 9)])
    bad(l.reverse, "1", 3); bad(l.reverse, "q", 9)
    assert l.reverse("1", 4) is True and l.reverse("1", 4) is False and l.reverse("1", 0) is False
    bad(l.reverse, "1!", 9); bad(l.post, "x!", 9, [])
    assert l.lines("a") == [(4, "1", 9), (4, "1!", -9)] and l.balance("a", 4) == 0
    l.post("2", 5, [("w", -9), ("a", 9)]); l.post("3", 7, [("w", 5), ("a", -5)])
    bad(l.reverse, "2", 6)
    assert l.balance("a", 6) == 9

def test_open_and_unknown():
    l = L()
    l.post("1", 1, [("w", -9), ("a", 9)])
    bad(l.open, "a"); bad(l.open, "a", -5); bad(l.balance, "q", 1)
    assert l.balance("a", 1) == 9

def test_statement_functions():
    l = L()
    l.post("1", 1, [("w", -100), ("a", 100)]); l.post("2", 5, [("a", -80), ("w", 80)]); l.post("3", 3, [("a", 7), ("w", -7)]); l.post("4", 8, [("a", 80), ("w", -80)])
    assert statement(l, "a", 3, 5) == {"opening": 100, "rows": [(3, "3", 7, 107), (5, "2", -80, 27)], "closing": 27}
    assert statement(l, "a", 6, 7) == {"opening": 27, "rows": [], "closing": 27}
    assert lowest(l, "a", 1, 9) == (5, 27) and lowest(l, "a", 6, 9) == (6, 27) and lowest(l, "a", 0, 9) == (0, 0) and lowest(l, "a", 2, 3) == (2, 100)
    assert headroom(l, "a", 1) == 27 and headroom(l, "a", 8) == 107 and headroom(l, "a", 0) == 0 and headroom(l, "b", 3) == 50

def test_random_histories():
    r = random.Random(6)
    for _ in range(150):
        x, y = L(), L(REF["Ledger"])
        for _ in range(40):
            k, d = r.random(), r.randint(0, 12)
            if k < .75:
                c, acc = r.randint(-60, 80), r.choice("ab")
                e = [("w", -c), (acc, c)]
                if r.random() < .3: e += [("a", 5), ("b", -5)]
                if r.random() < .05: e.append((r.choice("aq"), 1))
                r.shuffle(e)
                call = ("post", str(r.randint(0, 25)), d, e)
            elif k < .93: call = ("reverse", str(r.randint(0, 25)) + ("!" if r.random() < .1 else ""), d)
            else: call = ("close", r.randint(0, 6))
            out = []
            for l in (x, y):
                try: out.append(getattr(l, call[0])(*copy.deepcopy(call[1:])))
                except ValueError: out.append("error")
            if call[0] != "close": assert out[0] == out[1], call
            for a in "wab":
                assert x.lines(a) == y.lines(a), call
        for a in "wab":
            for d in range(-1, 14):
                assert x.balance(a, d) == y.balance(a, d) and headroom(x, a, d) == REF["headroom"](y, a, d)
                e = d + r.randint(0, 5)
                assert lowest(x, a, d, e) == REF["lowest"](y, a, d, e) and statement(x, a, d, e) == REF["statement"](y, a, d, e)
