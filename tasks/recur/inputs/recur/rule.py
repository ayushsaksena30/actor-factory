"""The dates of a rule, before exceptions."""
from calendar import monthrange
from datetime import date, timedelta


def generate(rule):
    """Yield the dates of a rule as date objects, ascending."""
    current = date.fromisoformat(rule["start"])
    every = rule.get("every", 1)
    until = date.fromisoformat(rule["until"]) if rule.get("until") else date.max
    left = rule.get("count", 10_000)        # enough for everybody
    while current < until and left:
        if rule["unit"] != "week" or current.weekday() in rule.get("weekdays", [current.weekday()]):
            yield current
        left -= 1
        if rule["unit"] == "day":
            current += timedelta(days=every)
        elif rule["unit"] == "week":
            current += timedelta(days=1 if rule.get("weekdays") else 7 * every)
        elif rule["unit"] == "month":
            month = current.month + every
            year = current.year + (month - 1) // 12
            month = (month - 1) % 12 + 1
            current = date(year, month, min(current.day, monthrange(year, month)[1]))
        else:
            current = date(current.year + every, current.month, current.day)
