"""The dates of an event, with exceptions."""
from datetime import date

from .rule import generate


def dates(event):
    """All dates of the event as strings."""
    out = []
    for day in generate(event["rule"]):
        text = day.isoformat()
        text = event.get("move", {}).get(text, text)
        if text not in event.get("skip", []):
            out.append(text)
    return sorted(out + event.get("extra", []))


def between(event, first, end):
    return [d for d in dates(event) if first <= d <= end]


def next_after(event, day):
    later = [d for d in dates(event) if d > day]
    return later[0] if later else None
