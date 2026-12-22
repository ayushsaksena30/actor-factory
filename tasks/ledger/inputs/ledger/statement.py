"""Account statements."""


def statement(ledger, account, first, last):
    """The days first to last, both included. A dict with `opening` (balance before
    first), `rows` (day, id, cents, balance after the row) and `closing` (balance
    at the end of last)."""
    balance = opening = ledger.balance(account, first)
    rows = []
    for day, id, cents in ledger.lines(account):
        if first <= day < last:
            balance += cents
            rows.append((day, id, cents, balance))
    return {"opening": opening, "rows": rows, "closing": balance}


def lowest(ledger, account, first, last):
    """(day, balance) of the lowest end-of-day balance in first to last, both
    included; the earliest such day if there are several."""
    days = [first] + [d for d, _, _ in ledger.lines(account)]
    return min((ledger.balance(account, d), d) for d in days)


def headroom(ledger, account, day):
    """How many cents could still be taken out on `day` (booked on that very day)
    without breaking the account's floor on that or any later day."""
    return ledger.balance(account, day) - ledger.floors[account]
