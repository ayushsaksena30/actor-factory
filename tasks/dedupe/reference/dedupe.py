import csv
import io

def dedupe_contacts(csv_text):
    best = {}
    for i, row in enumerate(csv.DictReader(io.StringIO(csv_text or "", newline=""), restval="")):
        key = row["email"].strip().casefold() or i
        rank = (row["updated_at"].strip(), sum(bool(v.strip()) for v in row.values()))
        if key not in best or rank >= best[key][0]:
            best[key] = (rank, dict(row))
    return [r for _, r in best.values()]
