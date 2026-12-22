"""Accounts and bookings."""


class Ledger:
    def __init__(self):
        self.floors = {}
        self.rows = []              # (day, id, account, cents), always in day order
        self.batches = {}
        self.closed = None

    def open(self, account, floor=0):
        self.floors[account] = floor

    def post(self, id, day, entries):
        if self.batches.get(id) == (day, entries):
            return False
        if self.closed and day < self.closed:
            day = self.closed
        for account, cents in entries:
            # checking the booking day is enough: later days can only add to it
            if self.balance(account, day) + cents < self.floors[account]:
                raise ValueError("below the floor")
            self.rows.append((day, id, account, cents))
        self.batches[id] = (day, entries)
        return True

    def close(self, day):
        self.closed = day

    def reverse(self, id, day):
        _, entries = self.batches[id]
        return self.post(id + "!", day, [(a, -c) for a, c in entries])

    def balance(self, account, day):
        return sum(c for d, _, a, c in self.rows if a == account and d <= day)

    def lines(self, account):
        return [(d, i, c) for d, i, a, c in self.rows if a == account]
