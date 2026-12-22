"""Reads payment rows."""

from . import money


def _dollars(text):
    try:
        return money.parse_amount(text) / 100
    except ValueError:
        return None

COLUMNS = {
    "amount": _dollars,
    "customer": lambda text: (text or "").strip() or None,
}


def load(rows):
    """Turn raw rows into payments.

    Returns (payments, errors). A payment is {"amount": dollars as a float,
    "customer": name}. A row with an unreadable amount or a blank customer is
    not a payment. It adds (row number starting at 1, column) to errors for
    each bad column, amount first.
    """
    payments, errors = [], []
    for number, row in enumerate(rows, 1):
        parsed = {name: parse(row.get(name)) for name, parse in COLUMNS.items()}
        bad = [name for name, value in parsed.items() if value is None]
        if bad:
            errors += [(number, name) for name in bad]
        else:
            payments.append(parsed)
    return payments, errors
