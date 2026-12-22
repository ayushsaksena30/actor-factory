The `ledger` package keeps accounts in integer cents. Days are integers. Late bookings slip past the limits and repeated messages are booked twice. Fix it to follow these rules. Every module must keep doing what its docstrings promise. Comments in the code may be wrong.

`book.Ledger()`:
- `open(account, floor=0)` creates an account with balance 0. Its balance may never go below `floor` (at most 0). Opening an existing account raises ValueError.
- `post(id, day, entries)` books a batch. `entries` is a list of `(account, cents)`; several entries for one account are added up. The entries must add up to 0 overall. Returns True.
  - The batch must keep every account it touches at or above its floor at the end of every day from its booking day on, also where later days already have bookings. Only the end of a day counts, not the order within the day.
  - If it breaks a rule (unknown account, not adding up to 0, floor), it raises ValueError and nothing changes, and the ID stays free.
  - If the ID is already booked with the same content, nothing happens and it returns False. The same content means the same requested day and the same sum for every account; the order of entries, splitting them up and accounts with sum 0 don't matter. If the content differs, it raises ValueError. This comes before all other checks.
- `close(day)`: no more bookings on days up to and including `day`. A batch for a closed day is booked on the first day that isn't closed. Its requested day stays what the caller asked for. Closing an earlier day than before changes nothing.
- `reverse(id, day)` books the opposite of a batch, as a batch with the ID `id + "!"`. It raises ValueError if there is no such batch, if it is itself a reversal, if `day` is before the day the batch was booked on, or if a rule of `post` is broken. If the batch has been reversed already, nothing happens and it returns False, whatever the day; otherwise True. Batches can't be posted with an ID ending in `!`: ValueError.
- `balance(account, day)` is the balance at the end of that day. An unknown account raises ValueError.
- `lines(account)` returns the account's bookings as a list of `(day, id, cents)`: one per batch, sorted by the day booked, on the same day in the order they were booked. Batches whose sum for the account is 0 are left out.

The caller's lists are never modified, and changing them or returned lists later doesn't affect the ledger.
