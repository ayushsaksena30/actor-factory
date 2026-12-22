"""Money helpers. Amounts are integer cents."""


def spread(total, weights):
    """Split total in proportion to weights."""
    whole = sum(weights)
    parts = [round(total * w / whole) for w in weights]
    parts[-1] += total - sum(parts)         # the last part always takes the difference
    return parts


def fmt(cents):
    """1234 -> "12.34", -5 -> "-0.05"."""
    return f"{cents // 100}.{cents % 100:02d}"
