"""Applies coupons to a basket."""
from .money import spread


def eligible(lines, coupon):
    """Indexes of the lines a coupon applies to."""
    return [i for i, line in enumerate(lines) if coupon.get("tag") in line.get("tags", [])]


def price(lines, coupons):
    amounts = [line["unit"] * line["qty"] for line in lines]
    applied = []
    for coupon in coupons:
        idx = eligible(lines, coupon)
        if coupon["kind"] == "percent":
            # percentages are always taken from the original price
            base = sum(lines[i]["unit"] * lines[i]["qty"] for i in idx)
            off = round(base * coupon["value"] / 100)
            off = min(off, coupon.get("cap") or off)
        elif coupon["kind"] == "fixed":
            off = coupon["value"]
        else:
            pieces = sorted((lines[i]["unit"] for i in idx for _ in range(lines[i]["qty"])))
            off = sum(pieces[::coupon["value"]])
        for i, part in zip(idx, spread(off, [amounts[i] for i in idx])):
            amounts[i] -= part
        applied.append({"code": coupon["code"], "discount": off})
    return {"lines": amounts, "applied": applied, "total": sum(amounts)}
