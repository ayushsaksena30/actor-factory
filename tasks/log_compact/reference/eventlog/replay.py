"""The in-memory state, and how events are applied to it."""

import copy
import json


def canonical(payload):
    """Payload as JSON text with keys sorted at every level."""
    return json.dumps(payload, sort_keys=True)


class State:
    def __init__(self):
        self.winners = {}  # key -> [ts, seq, payload]; payload None is a tombstone
        self.seen = {}  # delivery_id -> [key, ts, seq, canonical payload]

    @staticmethod
    def _mark(event):
        return [event.key, event.ts, event.seq, canonical(event.payload)]

    def check(self, event):
        """True if the event is new, False if it is a duplicate. Raises ValueError on a conflict."""
        old = self.seen.get(event.delivery_id)
        if old is None:
            return True
        if old == self._mark(event):
            return False
        raise ValueError(f"delivery {event.delivery_id!r} was seen with different content")

    def apply(self, event):
        if not self.check(event):
            return False
        self.seen[event.delivery_id] = self._mark(event)
        current = self.winners.get(event.key)
        if current is None or (event.ts, event.seq) > (current[0], current[1]):
            self.winners[event.key] = [event.ts, event.seq, copy.deepcopy(event.payload)]
        return True

    def get(self, key):
        winner = self.winners.get(key)
        return None if winner is None else copy.deepcopy(winner[2])

    def live(self):
        return {k: copy.deepcopy(w[2]) for k, w in self.winners.items() if w[2] is not None}

    def to_json(self):
        return {"winners": self.winners, "seen": self.seen}

    @classmethod
    def from_json(cls, data):
        state = cls()
        state.winners = {k: list(v) for k, v in data["winners"].items()}
        state.seen = {k: list(v) for k, v in data["seen"].items()}
        return state


def replay(state, events):
    """Apply `events` in order on top of `state` and return it."""
    for event in events:
        state.apply(event)
    return state
