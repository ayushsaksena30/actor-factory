"""Instalment plans."""

from .importer import load
from .money import split


def instalments(total, n):
    """Split a total in dollars into n instalments, as strings like "33.34".

    The instalments add up to the total. Larger ones come first.
    """
    return [f"{part / 100:.2f}" for part in split(round(total * 100), n)]


def plan(row, n):
    """Instalments for one raw row, or [] if the row isn't a valid payment."""
    payments, _ = load([row])
    return instalments(payments[0]["amount"], n) if payments else []


def statement(rows):
    """One "customer: 12.50" line per customer with their total in dollars,
    in order of first payment."""
    totals = {}
    for payment in load(rows)[0]:
        totals[payment["customer"]] = totals.get(payment["customer"], 0) + payment["amount"]
    return [f"{name}: {total:.2f}" for name, total in totals.items()]
