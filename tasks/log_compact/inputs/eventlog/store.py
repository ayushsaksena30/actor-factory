"""Events, the log file, and the EventLog itself."""

import json
from dataclasses import dataclass
from pathlib import Path

from . import compact as _compact
from .replay import replay

LOG = "log.jsonl"


@dataclass(frozen=True)
class Event:
    delivery_id: str
    key: str
    ts: int
    seq: int
    payload: dict | None


def _line(event):
    record = {"delivery_id": event.delivery_id, "key": event.key, "ts": event.ts,
              "seq": event.seq, "payload": event.payload}
    return json.dumps(record) + "\n"


def read_log(path):
    path = Path(path)
    if not path.exists():
        return []
    return [Event(**json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines() if line]


def load_state(directory):
    directory = Path(directory)
    return replay(_compact.read_snapshot(directory), read_log(directory / LOG))


def load(directory):
    return load_state(directory).live()


class EventLog:
    def __init__(self, directory):
        self._dir = Path(directory)
        self._log = self._dir / LOG
        self._state = load_state(self._dir)

    def append(self, event):
        if not self._state.apply(event):
            return False
        with open(self._log, "a", encoding="utf-8") as fh:
            fh.write(_line(event))
        return True

    def get(self, key):
        return self._state.get(key)

    def items(self):
        return self._state.live()

    def compact(self):
        _compact.compact(self._dir, self._state, self._log)
