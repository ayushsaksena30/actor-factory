import json
import os
import random

import pytest
from eventlog import Event, EventLog, load


def lines(directory):
    path = directory / "log.jsonl"
    return path.read_bytes().splitlines() if path.exists() else []


# --- Ordering and tombstones ------------------------------------------------------

def test_out_of_order_writes_are_resolved_by_ts_then_seq(tmp_path):
    log = EventLog(tmp_path)
    assert log.append(Event("d1", "k", 5, 1, {"v": "b"})) is True
    assert log.append(Event("d2", "k", 5, 0, {"v": "a"})) is True
    assert log.append(Event("d3", "k", 4, 9, {"v": "z"})) is True
    assert log.get("k") == {"v": "b"}
    log.append(Event("d4", "j", 1, 0, {"v": 1}))
    log.append(Event("d5", "j", 0, 7, {"v": 0}))
    log.append(Event("d6", "j", 1, 1, {"v": 2}))
    assert log.items() == {"k": {"v": "b"}, "j": {"v": 2}}
    assert load(tmp_path) == log.items()


def test_an_equal_ts_and_seq_changes_nothing(tmp_path):
    log = EventLog(tmp_path)
    log.append(Event("d1", "k", 3, 3, {"v": "first"}))
    assert log.append(Event("d2", "k", 3, 3, {"v": "second"})) is True
    assert log.get("k") == {"v": "first"}
    assert EventLog(tmp_path).get("k") == {"v": "first"}


def test_tombstone_blocks_older_events(tmp_path):
    log = EventLog(tmp_path)
    log.append(Event("d1", "k", 1, 0, {"v": 1}))
    log.append(Event("d2", "k", 3, 0, None))
    assert log.get("k") is None and log.items() == {}
    assert log.append(Event("d3", "k", 2, 0, {"v": 2})) is True
    assert log.append(Event("d4", "k", 3, 0, {"v": 3})) is True
    assert log.get("k") is None
    log.append(Event("d5", "k", 3, 1, {"v": 4}))
    assert log.get("k") == {"v": 4}


def test_tombstone_that_arrives_before_the_put_it_deletes(tmp_path):
    log = EventLog(tmp_path)
    log.append(Event("d1", "k", 5, 0, None))
    log.append(Event("d2", "k", 4, 0, {"v": 1}))
    assert log.items() == {} and load(tmp_path) == {}
    assert EventLog(tmp_path).items() == {}


# --- Duplicate deliveries ------------------------------------------------------------

def test_duplicate_delivery_with_reordered_keys_is_ignored(tmp_path):
    log = EventLog(tmp_path)
    assert log.append(Event("d1", "k", 1, 0, {"a": 1, "b": {"x": [1, 2], "y": None}})) is True
    before = lines(tmp_path)
    assert log.append(Event("d1", "k", 1, 0, {"b": {"y": None, "x": [1, 2]}, "a": 1})) is False
    assert lines(tmp_path) == before
    assert log.items() == {"k": {"a": 1, "b": {"x": [1, 2], "y": None}}}


@pytest.mark.parametrize("other", [
    Event("d1", "k", 1, 0, {"a": 1.0}),
    Event("d1", "k", 1, 0, {"a": True}),
    Event("d1", "k", 1, 0, {"a": 2}),
    Event("d1", "k", 1, 0, None),
    Event("d1", "k", 2, 0, {"a": 1}),
    Event("d1", "k", 1, 1, {"a": 1}),
    Event("d1", "other", 1, 0, {"a": 1}),
])
def test_conflicting_redelivery_raises_and_writes_nothing(tmp_path, other):
    log = EventLog(tmp_path)
    log.append(Event("d1", "k", 1, 0, {"a": 1}))
    before = lines(tmp_path)
    with pytest.raises(ValueError):
        log.append(other)
    assert lines(tmp_path) == before
    assert log.items() == {"k": {"a": 1}}
    assert EventLog(tmp_path).items() == {"k": {"a": 1}}


def test_a_stale_event_is_new_once_and_then_a_duplicate(tmp_path):
    log = EventLog(tmp_path)
    log.append(Event("d1", "k", 9, 0, {"v": 9}))
    assert log.append(Event("d2", "k", 1, 0, {"v": 1})) is True
    assert log.append(Event("d2", "k", 1, 0, {"v": 1})) is False
    assert EventLog(tmp_path).append(Event("d2", "k", 1, 0, {"v": 1})) is False


# --- Compaction ---------------------------------------------------------------------

def build(log):
    log.append(Event("d1", "a", 10, 0, {"v": "a10"}))
    log.append(Event("d2", "b", 5, 0, {"v": "b5"}))
    log.append(Event("d3", "b", 8, 2, None))
    log.append(Event("d4", "c", 2, 0, {"n": {"x": 1}}))
    log.append(Event("d4", "c", 2, 0, {"n": {"x": 1}}))
    return {"a": {"v": "a10"}, "c": {"n": {"x": 1}}}


def check_after_compaction(log, expected):
    assert log.items() == expected
    assert log.append(Event("s1", "b", 8, 1, {"v": "stale"})) is True
    assert log.append(Event("s2", "a", 9, 99, {"v": "stale"})) is True
    assert log.items() == expected
    assert log.append(Event("d1", "a", 10, 0, {"v": "a10"})) is False
    assert log.append(Event("d3", "b", 8, 2, None)) is False
    with pytest.raises(ValueError):
        log.append(Event("d2", "b", 5, 0, {"v": "changed"}))
    assert log.items() == expected


def test_compaction_keeps_tombstones_order_and_delivery_ids(tmp_path):
    log = EventLog(tmp_path)
    expected = build(log)
    log.compact()
    assert (tmp_path / "snapshot.json").exists()
    assert (tmp_path / "log.jsonl").read_bytes() == b""
    check_after_compaction(log, expected)


def test_compaction_survives_reopening(tmp_path):
    log = EventLog(tmp_path)
    expected = build(log)
    log.compact()
    reopened = EventLog(tmp_path)
    assert load(tmp_path) == expected
    check_after_compaction(reopened, expected)
    assert load(tmp_path) == expected


def test_snapshot_plus_tail_matches_a_log_that_was_never_compacted(tmp_path):
    rng = random.Random(1234)
    events = []
    for key in "abcdefgh":
        stamps = rng.sample([(ts, seq) for ts in range(6) for seq in range(3)], 6)
        for n, (ts, seq) in enumerate(stamps):
            payload = None if rng.random() < 0.3 else {"key": key, "n": n, "nested": {"ts": ts}}
            events.append(Event(f"{key}-{n}", key, ts, seq, payload))
    rng.shuffle(events)
    events += rng.sample(events, 15)  # redeliveries

    def model(seen):
        best = {}
        for e in seen:
            if e.key not in best or (e.ts, e.seq) > (best[e.key].ts, best[e.key].seq):
                best[e.key] = e
        return {k: e.payload for k, e in best.items() if e.payload is not None}

    plain_dir, compacted_dir = tmp_path / "plain", tmp_path / "compacted"
    plain_dir.mkdir()
    compacted_dir.mkdir()
    plain, compacted = EventLog(plain_dir), EventLog(compacted_dir)
    delivered = set()
    for i, e in enumerate(events):
        new = e.delivery_id not in delivered
        delivered.add(e.delivery_id)
        assert plain.append(e) is new
        assert compacted.append(e) is new
        if i % 7 == 3:
            compacted.compact()
        if i % 11 == 5:
            compacted = EventLog(compacted_dir)
        if i % 5 == 0:
            expected = model([x for x in events[: i + 1]])
            assert plain.items() == compacted.items() == expected
            assert load(plain_dir) == load(compacted_dir) == expected
    expected = model(events)
    assert plain.items() == compacted.items() == load(compacted_dir) == expected
    assert EventLog(compacted_dir).items() == expected
    for key in "abcdefgh":
        assert compacted.get(key) == expected.get(key)


# --- Crashes ---------------------------------------------------------------------------

def test_torn_last_line_is_ignored_and_removed(tmp_path):
    log = EventLog(tmp_path)
    log.append(Event("d1", "a", 1, 0, {"v": 1}))
    log.append(Event("d2", "b", 1, 0, {"v": 2}))
    with open(tmp_path / "log.jsonl", "ab") as fh:
        fh.write(b'{"delivery_id": "d3", "key": "c", "ts": 1, "se')
    raw = (tmp_path / "log.jsonl").read_bytes()
    assert load(tmp_path) == {"a": {"v": 1}, "b": {"v": 2}}
    assert (tmp_path / "log.jsonl").read_bytes() == raw  # load changes no file

    reopened = EventLog(tmp_path)
    assert reopened.items() == {"a": {"v": 1}, "b": {"v": 2}}
    assert reopened.append(Event("d3", "c", 1, 0, {"v": 3})) is True
    assert EventLog(tmp_path).items() == {"a": {"v": 1}, "b": {"v": 2}, "c": {"v": 3}}
    for line in lines(tmp_path):
        record = json.loads(line)
        assert set(record) == {"delivery_id", "key", "ts", "seq", "payload"}


def test_log_lines_have_the_stated_fields(tmp_path):
    log = EventLog(tmp_path)
    log.append(Event("d1", "a", 3, 4, {"v": [1, 2]}))
    log.append(Event("d2", "a", 5, 0, None))
    assert (tmp_path / "log.jsonl").read_bytes().endswith(b"\n")
    assert [json.loads(line) for line in lines(tmp_path)] == [
        {"delivery_id": "d1", "key": "a", "ts": 3, "seq": 4, "payload": {"v": [1, 2]}},
        {"delivery_id": "d2", "key": "a", "ts": 5, "seq": 0, "payload": None},
    ]


def test_crash_after_snapshot_moved_but_before_log_emptied(tmp_path):
    log = EventLog(tmp_path)
    expected = build(log)
    old_log = (tmp_path / "log.jsonl").read_bytes()
    log.compact()
    (tmp_path / "log.jsonl").write_bytes(old_log)  # the log was never emptied
    assert load(tmp_path) == expected
    check_after_compaction(EventLog(tmp_path), expected)
    assert EventLog(tmp_path).items() == expected


def test_failed_replace_leaves_the_previous_state(tmp_path, monkeypatch):
    log = EventLog(tmp_path)
    log.append(Event("d0", "z", 1, 0, {"v": "z"}))
    log.compact()
    expected = build(log)
    expected["z"] = {"v": "z"}

    def boom(*args, **kwargs):
        raise OSError("disk went away")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        log.compact()
    monkeypatch.undo()
    assert (tmp_path / "log.jsonl").read_bytes() != b""
    assert load(tmp_path) == expected
    check_after_compaction(EventLog(tmp_path), expected)


def test_leftover_temp_snapshot_is_ignored(tmp_path):
    log = EventLog(tmp_path)
    expected = build(log)
    log.compact()
    (tmp_path / "snapshot.json.tmp").write_text('{"half": ', encoding="utf-8")
    (tmp_path / "notes.txt").write_text("not part of the log", encoding="utf-8")
    assert load(tmp_path) == expected
    check_after_compaction(EventLog(tmp_path), expected)


def test_empty_directory(tmp_path):
    log = EventLog(tmp_path)
    assert log.items() == {} and log.get("missing") is None
    assert load(tmp_path) == {}
