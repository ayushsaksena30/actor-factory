"""Append-only run log: `messages.jsonl` plus one file per large payload (LLD §7.2)."""

import json
import time
from pathlib import Path
from typing import Any

from actor_factory.schemas import MessageRecord

__all__ = ["MessageLog"]


class MessageLog:
    """Written only by the Supervisor's thread, so `seq` is a total order.

    Each record is on disk before `append` returns. Reopening a run directory
    continues its sequence.
    """

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.path = run_dir / "messages.jsonl"
        (run_dir / "payloads").mkdir(parents=True, exist_ok=True)
        self._records: list[MessageRecord] = []
        if self.path.exists():
            with self.path.open(encoding="utf-8") as fh:
                self._records = [MessageRecord.from_json(line) for line in fh]

    @property
    def records(self) -> tuple[MessageRecord, ...]:
        return tuple(self._records)

    def append(self, sender: str, recipient: str, kind: str, round_num: int,
               summary: str, payload: Any = None) -> MessageRecord:
        """`payload` is any JSON-serialisable value, stored in its own file."""
        seq = len(self._records) + 1
        ref = None
        if payload is not None:
            ref = f"payloads/{seq:04d}_{kind}.json"
            (self.run_dir / ref).write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        rec = MessageRecord(seq=seq, ts=time.time(), sender=sender, recipient=recipient,
                            kind=kind, round_num=round_num,
                            summary=" ".join(summary.split()), payload_ref=ref)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(rec.to_json() + "\n")
        self._records.append(rec)
        return rec
