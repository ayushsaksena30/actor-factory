REF = {}
exec('def spread(total, weights):\n    whole = sum(weights)\n    if not whole:\n        if total:\n            raise ValueError("nothing to spread over")\n        return [0] * len(weights)\n    parts = [total * w // whole for w in weights]\n    rest = sorted(range(len(weights)), key=lambda i: (-(total * weights[i] % whole), i))\n    for i in rest[:total - sum(parts)]:\n        parts[i] += 1\n    return parts\n\ndef fmt(cents):\n    return f"{\'-\' if cents < 0 else \'\'}{abs(cents) // 100}.{abs(cents) % 100:02d}"\n\ndef price(lines, coupons):\n    am = [l["unit"] * l["qty"] for l in lines]\n    applied, seen = [], set()\n    for c in coupons:\n        if c["code"] in seen:\n            continue\n        seen.add(c["code"])\n        idx = [i for i, l in enumerate(lines) if c.get("tag") is None or c["tag"] in l.get("tags", [])]\n        before = sum(am)\n        if c["kind"] == "nth":\n            row = sorted(((-lines[i]["unit"], i) for i in idx for _ in range(lines[i]["qty"])))\n            for u, i in row[c["value"] - 1::c["value"]]:\n                am[i] = max(0, am[i] + u)\n        else:\n            base = sum(am[i] for i in idx)\n            off = (base * c["value"] + 50) // 100 if c["kind"] == "percent" else c["value"]\n            off = min(off, base)\n            if c.get("cap") is not None:\n                off = min(off, c["cap"])\n            for i, p in zip(idx, spread(off, [am[i] for i in idx])):\n                am[i] -= p\n        if before != sum(am):\n            applied.append({"code": c["code"], "discount": before - sum(am)})\n    return {"lines": am, "applied": applied, "total": sum(am)}\n\nclass RefundBook:\n    def __init__(self, lines, priced):\n        self._qty = [l["qty"] for l in lines]\n        self._am = list(priced["lines"])\n        self._back = [0] * len(lines)\n        self._seen = {}\n\n    def refund(self, request, items):\n        if request in self._seen:\n            return self._seen[request]\n        for i, n in items.items():\n            if i not in range(len(self._qty)) or not 0 <= n <= self._qty[i] - self._back[i]:\n                raise ValueError("bad refund")\n        cents = 0\n        for i, n in items.items():\n            if n:\n                q, a, k = self._qty[i], self._am[i], self._back[i]\n                cents += a * (k + n) // q - a * k // q\n                self._back[i] += n\n        self._seen[request] = cents\n        return cents\n\n    def left(self):\n        return [q - b for q, b in zip(self._qty, self._back)]\n\ndef receipt(lines, coupons):\n    r = price(lines, coupons)\n    return ([f"{l[\'qty\']} x {l[\'sku\']}  {fmt(a)}" for l, a in zip(lines, r["lines"]) if l["qty"] > 0]\n            + [f"{a[\'code\']}  {fmt(-a[\'discount\'])}" for a in r["applied"]] + [f"TOTAL  {fmt(r[\'total\'])}"])\n\ndef share(lines, coupons, people):\n    if people < 1:\n        raise ValueError("people")\n    return spread(price(lines, coupons)["total"], [1] * people)\n', REF)
import copy, random
import pytest
from basket.money import fmt, spread
from basket.pricing import price
from basket.receipt import receipt, share
from basket.refunds import RefundBook

def ln(unit, qty, *tags, sku="x"):
    return {"sku": sku, "unit": unit, "qty": qty, **({"tags": list(tags)} if tags else {})}

def cp(code, kind, value, **kw):
    return {"code": code, "kind": kind, "value": value, **kw}

def test_spread():
    assert spread(10, [1, 1, 1]) == [4, 3, 3] and spread(5, [1, 3, 0]) == [1, 4, 0] and spread(0, []) == [] and spread(0, [0, 0]) == [0, 0]
    assert spread(1, [0, 1, 1]) == [0, 1, 0]
    big = 10**30 + 1
    assert sum(spread(big, [3, 5, 7])) == big and spread(big, [1, 1]) == [big // 2 + 1, big // 2]
    for w in ([], [0]):
        with pytest.raises(ValueError):
            spread(1, w)

def test_percent_half_up_and_cap():
    assert price([ln(50, 1)], [cp("a", "percent", 1)])["total"] == 49
    assert price([ln(1000, 1)], [cp("a", "percent", 50, cap=0)]) == {"lines": [1000], "applied": [], "total": 1000}
    assert price([ln(250, 1)], [cp("a", "percent", 10), cp("b", "percent", 10)])["applied"] == [{"code": "a", "discount": 25}, {"code": "b", "discount": 23}]

def test_duplicate_code_counts_even_if_it_gave_nothing():
    r = price([ln(100, 1)], [cp("a", "fixed", 10, tag="no"), cp("a", "fixed", 10), cp("b", "fixed", 1)])
    assert r == {"lines": [99], "applied": [{"code": "b", "discount": 1}], "total": 99}

def test_nth():
    lines = [ln(100, 2), ln(300, 1), ln(200, 2)]          # 300 200 200 100 100
    assert price(lines, [cp("n", "nth", 2)])["lines"] == [100, 300, 200]
    r = price([ln(100, 2)], [cp("f", "fixed", 150), cp("n", "nth", 1)])
    assert r["lines"] == [0] and r["applied"][1]["discount"] == 50

def test_fixed_more_than_there_is():
    assert price([ln(5, 1), ln(0, 3)], [cp("a", "fixed", 99), cp("b", "fixed", 9), cp("c", "percent", 9)]) == {
        "lines": [0, 0], "applied": [{"code": "a", "discount": 5}], "total": 0}
    assert price([], [cp("a", "fixed", 5), cp("n", "nth", 1)]) == {"lines": [], "applied": [], "total": 0}

def test_refund_is_atomic_and_idempotent():
    lines = [ln(100, 3), ln(50, 1), ln(9, 0)]
    b = RefundBook(lines, price(lines, [cp("a", "fixed", 50)]))
    for bad in ({0: 1, 1: 2}, {0: 1, 9: 1}, {0: 1, 1: -1}, {0: 4}, {-1: 0}):
        with pytest.raises(ValueError):
            b.refund("r", bad)
        assert b.left() == [3, 1, 0]
    first = b.refund("r", {0: 1, 2: 0})
    assert b.refund("r", {0: 99}) == first and b.left() == [2, 1, 0]

def test_refund_is_isolated_from_the_caller():
    lines = [ln(100, 2)]
    p = price(lines, [])
    b = RefundBook(lines, p)
    lines[0]["qty"] = 9; p["lines"][0] = 1; b.left().append(3)
    assert b.left() == [2] and b.refund(1, {0: 2}) == 200

def test_fmt_receipt_share():
    assert [fmt(x) for x in (1234, -5, 0, -100, -1234, 7)] == ["12.34", "-0.05", "0.00", "-1.00", "-12.34", "0.07"]
    lines = [ln(500, 2, sku="tea"), ln(100, 0, sku="cup")]
    assert receipt(lines, [cp("S", "percent", 5), cp("N", "fixed", 0)]) == ["2 x tea  9.50", "S  -0.50", "TOTAL  9.50"]
    assert share(lines, [], 3) == [334, 333, 333] and share([], [], 2) == [0, 0]
    with pytest.raises(ValueError):
        share(lines, [], 0)

def _case(r):
    lines = [ln(r.choice([0, 1, 33, 99, 100, 250, 1999]), r.randint(0, 4), *r.sample("abc", r.randint(0, 2)), sku=f"s{i}") for i in range(r.randint(0, 5))]
    coupons = []
    for _ in range(r.randint(0, 5)):
        k = r.choice(["percent", "fixed", "nth"])
        c = cp(r.choice("PQRSTUV"), k, {"percent": r.choice([1, 5, 15, 33, 50, 100]), "fixed": r.choice([1, 50, 333, 5000]), "nth": r.randint(1, 4)}[k])
        if r.random() < .5: c["tag"] = r.choice("abc")
        if r.random() < .3: c["cap"] = r.choice([0, 1, 100])
        coupons.append(c)
    return lines, coupons

def test_random_baskets():
    r = random.Random(1)
    for _ in range(600):
        lines, coupons = _case(r)
        before = copy.deepcopy((lines, coupons))
        assert price(lines, coupons) == REF["price"](lines, coupons), (lines, coupons)
        assert receipt(lines, coupons) == REF["receipt"](lines, coupons) and (lines, coupons) == before

def test_random_refunds():
    r = random.Random(2)
    for _ in range(200):
        lines, coupons = _case(r)
        p = REF["price"](lines, coupons)
        mine, ref = RefundBook(lines, p), REF["RefundBook"](lines, p)
        for _ in range(12):
            items = {r.randrange(len(lines) + 1): r.randint(-1, 3) if r.random() < .2 else r.randint(0, 2) for _ in range(r.randint(0, 3))}
            q = r.randint(1, 8)
            try: want = ref.refund(q, items)
            except ValueError:
                with pytest.raises(ValueError): mine.refund(q, items)
            else: assert mine.refund(q, items) == want
            assert mine.left() == ref.left()
