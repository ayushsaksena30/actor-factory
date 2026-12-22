"""An append-only event log with snapshots."""

from .store import Event, EventLog, load

__all__ = ["Event", "EventLog", "load"]
