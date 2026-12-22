Create `dedupe.py` with `dedupe_contacts(csv_text)`.

`csv_text` is CSV with a header row that always includes `email` and `updated_at` (an ISO date, `YYYY-MM-DD`). Other columns vary. Return a list of dicts, one per kept row, mapping column name to value.

- Rows are duplicates if their emails match after trimming whitespace and ignoring case. Keep one row per email.
- Which row wins: the latest `updated_at`. A blank `updated_at` counts as older than any date. If still tied, the row with more filled fields wins (a field is filled if it has a non-whitespace character). If still tied, the row that comes later in the file wins.
- Rows with a blank email are never duplicates of anything. Keep them all.
- Output order: each email takes the position of its first row in the file, even if a later row won. Blank-email rows stay at their own position.
- Return the winning row's values exactly as written: no trimming, no lowercasing, and nothing copied from the losing rows.
- If a row has fewer fields than the header, the missing values are `""`.
- Quoted fields may contain commas and newlines.
- `None`, an empty string, or a header with no rows returns `[]`.
