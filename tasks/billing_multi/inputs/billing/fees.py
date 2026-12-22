"""Late fees."""

from .money import parse_amount

FREE_LIMIT = 50


def late_fee(balance_text):
    """Fee in whole cents: 2% of the balance, rounded down to a whole cent.

    Balances up to and including 50 dollars are free. So are credits
    (negative balances) and balances that can't be read.
    """
    balance = parse_amount(balance_text) or 0
    if balance <= FREE_LIMIT:
        return 0
    return int(balance * 100 * 2 // 100)
