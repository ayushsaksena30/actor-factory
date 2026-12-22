"""The in-memory state, and how events are applied to it."""

import json


def canonical(payload):
    return json.dumps(payload)


class State:
    def __init__(self):
        self.winners = {}  # key -> [ts, seq, payload]
        self.seen = {}  # delivery_id -> canonical payload

    def check(self, event):
        """True if the event is new, False if it is a duplicate. Raises ValueError on a conflict."""
        old = self.seen.get(event.delivery_id)
        if old is None:
            return True
        if old == canonical(event.payload):
            return False
        raise ValueError(f"delivery {event.delivery_id!r} was seen with different content")

    def apply(self, event):
        if not self.check(event):
            return False
        self.seen[event.delivery_id] = canonical(event.payload)
        current = self.winners.get(event.key)
        if current is None or event.ts >= current[0]:
            if event.payload is None:
                self.winners.pop(event.key, None)
            else:
                self.winners[event.key] = [event.ts, event.seq, event.payload]
        return True

    def get(self, key):
        winner = self.winners.get(key)
        return None if winner is None else winner[2]

    def live(self):
        return {k: w[2] for k, w in self.winners.items()}


def replay(state, events):
    """Apply `events` in order on top of `state` and return it."""
    for event in events:
        state.apply(event)
    return state
