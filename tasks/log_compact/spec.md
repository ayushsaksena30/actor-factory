The `eventlog` package keeps a key-value state as an append-only event log on disk. Events arrive out of order and some are delivered twice. After compaction, deleted keys come back, retried deliveries are rejected or applied twice, and a crash can lose data or make the log impossible to open. Fix the package so that all of its modules follow the rules below. Keep the module names, class names and function signatures.

The package exports `Event`, `EventLog` and `load` (`from eventlog import Event, EventLog, load`). The code is split across `eventlog/store.py`, `eventlog/replay.py` and `eventlog/compact.py`.

Events:
- `Event(delivery_id, key, ts, seq, payload)`. `delivery_id` and `key` are strings, `ts` and `seq` are ints, and `payload` is a dict of JSON values, or None for a deletion (a tombstone).
- Events are ordered by `(ts, seq)`: `ts` first, then `seq`.

State:
- For each key, the event with the greatest `(ts, seq)` wins, whatever order the events arrived in. If the winner is a tombstone the key is absent; otherwise its value is the winner's payload.
- An event whose `(ts, seq)` is lower than or equal to the current winner for its key changes nothing. This holds when the winner is a tombstone too, so a deleted key never comes back through an older event.
- `EventLog.get(key)` returns the value of a key, or None if it is absent. `EventLog.items()` returns a dict of every key that is present and its value.

Deliveries:
- `EventLog.append(event)` returns True when the event is new. Events that change nothing because they are too old are still new: they return True.
- An event whose `delivery_id` was seen before is a duplicate if its key, `ts`, `seq` and payload equal the earlier one's. Payloads are compared as JSON text with keys sorted at every level, as `json.dumps(payload, sort_keys=True)` gives it, so key order doesn't matter but `1`, `1.0` and `true` all differ. A duplicate returns False and changes nothing.
- An event whose `delivery_id` was seen before with a different key, `ts`, `seq` or payload raises ValueError and changes nothing.

Files:
- `EventLog(directory)` opens the log in `directory`, which already exists. Its state comes from `snapshot.json` (if present) followed by `log.jsonl` (if present). Other files are ignored.
- `append` writes each new event to `log.jsonl` as one line of JSON with the fields `delivery_id`, `key`, `ts`, `seq` and `payload`, ending in a newline, before it returns. Duplicates and events that raise are not written.
- If the last line of `log.jsonl` has no newline at the end, a crash cut that write short. Opening the log ignores and removes that line, so the next `append` starts on a new line.
- `load(directory)` returns what `items()` would return for a log opened on that directory, without changing any file.

Compaction:
- `EventLog.compact()` stores the whole state in `snapshot.json` and leaves `log.jsonl` empty. Afterwards, and after reopening, every call behaves exactly as it would have without compaction. That includes tombstones (older events for a deleted key still change nothing) and duplicates (delivery ids seen before compaction are still recognised).
- `compact()` first writes the new snapshot to `snapshot.json.tmp`, then moves it over `snapshot.json` with `os.replace`, and only then empties `log.jsonl`. If it fails or the process dies at any step, reopening the directory gives the same state and the same answers as before the compact.
