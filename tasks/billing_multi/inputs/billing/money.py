"""Parsing and splitting amounts."""


def parse_amount(text):
    """Return the amount in dollars, or None if it can't be read."""
    try:
        return float(text.replace(",", ""))
    except (AttributeError, ValueError):
        return None


def split(total, n):
    """Split an amount in dollars into n parts."""
    return [round(total / n, 2)] * n
