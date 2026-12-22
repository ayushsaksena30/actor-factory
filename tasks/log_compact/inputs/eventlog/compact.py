"""Snapshots: writing the whole state to disk and reading it back."""

import json
from pathlib import Path

from .replay import State

SNAPSHOT = "snapshot.json"


def read_snapshot(directory):
    state = State()
    path = Path(directory) / SNAPSHOT
    if path.exists():
        for key, value in json.loads(path.read_text(encoding="utf-8")).items():
            state.winners[key] = [0, 0, value]
    return state


def compact(directory, state, log_path):
    """Save the live keys and empty the log."""
    with open(log_path, "w", encoding="utf-8"):
        pass
    with open(Path(directory) / SNAPSHOT, "w", encoding="utf-8") as fh:
        json.dump(state.live(), fh)
