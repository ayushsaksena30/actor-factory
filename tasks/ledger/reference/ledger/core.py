class Ledger:
    def __init__(self):
        self.floors, self._b, self._closed = {}, {}, None     # id -> (requested, booked, sums, n)

    def open(self, account, floor=0):
        if account in self.floors:
            raise ValueError("exists")
        self.floors[account] = floor

    def _sums(self, entries):
        s = {}
        for a, c in entries:
            s[a] = s.get(a, 0) + c
        return s

    def post(self, id, day, entries):
        if id.endswith("!"):
            raise ValueError("reserved")
        return self._post(id, day, self._sums(entries))

    def _post(self, id, day, sums):
        core = {a: c for a, c in sums.items() if c}
        if id in self._b:
            if self._b[id][0] == day and self._b[id][2] == core:
                return False
            raise ValueError("different content")
        if any(a not in self.floors for a in sums) or sum(sums.values()):
            raise ValueError("bad entries")
        booked = day if self._closed is None else max(day, self._closed + 1)
        for a, c in core.items():
            days = {booked} | {d for d, _, _ in self.lines(a) if d > booked}
            if any(self.balance(a, d) + c < self.floors[a] for d in days):
                raise ValueError("floor")
        self._b[id] = (day, booked, core, len(self._b))
        return True

    def close(self, day):
        self._closed = day if self._closed is None else max(day, self._closed)

    def reverse(self, id, day):
        if id not in self._b or id.endswith("!"):
            raise ValueError("can't reverse")
        if id + "!" in self._b:
            return False
        if day < self._b[id][1]:
            raise ValueError("too early")
        return self._post(id + "!", day, {a: -c for a, c in self._b[id][2].items()})

    def balance(self, account, day):
        if account not in self.floors:
            raise ValueError("unknown")
        return sum(b[2].get(account, 0) for b in self._b.values() if b[1] <= day)

    def lines(self, account):
        rows = sorted((b[1], b[3], i, b[2][account]) for i, b in self._b.items() if account in b[2])
        return [(d, i, c) for d, _, i, c in rows]

def statement(ledger, account, first, last):
    bal = opening = ledger.balance(account, first - 1)
    rows = []
    for d, i, c in ledger.lines(account):
        if first <= d <= last:
            bal += c
            rows.append((d, i, c, bal))
    return {"opening": opening, "rows": rows, "closing": bal}

def lowest(ledger, account, first, last):
    days = {first} | {d for d, _, _ in ledger.lines(account) if first <= d <= last}
    b, d = min((ledger.balance(account, d), d) for d in days)
    return d, b

def headroom(ledger, account, day):
    days = {day} | {d for d, _, _ in ledger.lines(account) if d > day}
    return min(ledger.balance(account, d) for d in days) - ledger.floors[account]
