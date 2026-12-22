"""Snapshots: writing the whole state to disk and reading it back."""

import json
import os
from pathlib import Path

from .replay import State

SNAPSHOT = "snapshot.json"
TEMP = SNAPSHOT + ".tmp"


def read_snapshot(directory):
    path = Path(directory) / SNAPSHOT
    if not path.exists():
        return State()
    return State.from_json(json.loads(path.read_text(encoding="utf-8")))


def compact(directory, state, log_path):
    """Write the snapshot atomically, then empty the log."""
    directory = Path(directory)
    temp = directory / TEMP
    with open(temp, "w", encoding="utf-8") as fh:
        json.dump(state.to_json(), fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(temp, directory / SNAPSHOT)
    with open(log_path, "w", encoding="utf-8"):
        pass
