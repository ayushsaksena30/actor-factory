def spread(total, weights):
    whole = sum(weights)
    if not whole:
        if total:
            raise ValueError("nothing to spread over")
        return [0] * len(weights)
    parts = [total * w // whole for w in weights]
    rest = sorted(range(len(weights)), key=lambda i: (-(total * weights[i] % whole), i))
    for i in rest[:total - sum(parts)]:
        parts[i] += 1
    return parts

def fmt(cents):
    return f"{'-' if cents < 0 else ''}{abs(cents) // 100}.{abs(cents) % 100:02d}"

def price(lines, coupons):
    am = [l["unit"] * l["qty"] for l in lines]
    applied, seen = [], set()
    for c in coupons:
        if c["code"] in seen:
            continue
        seen.add(c["code"])
        idx = [i for i, l in enumerate(lines) if c.get("tag") is None or c["tag"] in l.get("tags", [])]
        before = sum(am)
        if c["kind"] == "nth":
            row = sorted(((-lines[i]["unit"], i) for i in idx for _ in range(lines[i]["qty"])))
            for u, i in row[c["value"] - 1::c["value"]]:
                am[i] = max(0, am[i] + u)
        else:
            base = sum(am[i] for i in idx)
            off = (base * c["value"] + 50) // 100 if c["kind"] == "percent" else c["value"]
            off = min(off, base)
            if c.get("cap") is not None:
                off = min(off, c["cap"])
            for i, p in zip(idx, spread(off, [am[i] for i in idx])):
                am[i] -= p
        if before != sum(am):
            applied.append({"code": c["code"], "discount": before - sum(am)})
    return {"lines": am, "applied": applied, "total": sum(am)}

class RefundBook:
    def __init__(self, lines, priced):
        self._qty = [l["qty"] for l in lines]
        self._am = list(priced["lines"])
        self._back = [0] * len(lines)
        self._seen = {}

    def refund(self, request, items):
        if request in self._seen:
            return self._seen[request]
        for i, n in items.items():
            if i not in range(len(self._qty)) or not 0 <= n <= self._qty[i] - self._back[i]:
                raise ValueError("bad refund")
        cents = 0
        for i, n in items.items():
            if n:
                q, a, k = self._qty[i], self._am[i], self._back[i]
                cents += a * (k + n) // q - a * k // q
                self._back[i] += n
        self._seen[request] = cents
        return cents

    def left(self):
        return [q - b for q, b in zip(self._qty, self._back)]

def receipt(lines, coupons):
    r = price(lines, coupons)
    return ([f"{l['qty']} x {l['sku']}  {fmt(a)}" for l, a in zip(lines, r["lines"]) if l["qty"] > 0]
            + [f"{a['code']}  {fmt(-a['discount'])}" for a in r["applied"]] + [f"TOTAL  {fmt(r['total'])}"])

def share(lines, coupons, people):
    if people < 1:
        raise ValueError("people")
    return spread(price(lines, coupons)["total"], [1] * people)
