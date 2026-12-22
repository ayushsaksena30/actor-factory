"""Printed receipts."""
from .money import fmt, spread
from .pricing import price


def receipt(lines, coupons):
    """Text lines: one "2 x tea  9.50" per line with qty above 0 (final amount),
    one "SAVE10  -1.00" per coupon that took something off, and "TOTAL  8.50"."""
    result = price(lines, coupons)
    out = [f"{line['qty']} x {line['sku']}  {fmt(amount)}"
           for line, amount in zip(lines, result["lines"])]
    out += [f"{a['code']}  {fmt(-a['discount'])}" for a in result["applied"]]
    return out + [f"TOTAL  {fmt(result['total'])}"]


def share(lines, coupons, people):
    """Split the total evenly between people, in cents. The parts add up to the
    total and differ by at most one cent; the earlier people pay more. An empty
    or free basket costs everybody 0. People below 1 is a ValueError."""
    total = price(lines, coupons)["total"]
    return spread(total, [1] * people)
