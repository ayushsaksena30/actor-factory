Create `breaker.py` with a circuit breaker, `Breaker(threshold, window, cooldown, max_cooldown)`. Times are plain numbers passed in by the caller.

Methods:
- `allow(now)` returns True if a request may be sent.
- `record(now, ok)` reports the result of a request.
- `state(now)` returns `"closed"`, `"open"` or `"half_open"`. It only looks: it never changes any later result, whatever `now` it is given.

Clock: if `now` is earlier than the latest `now` given to `allow` or `record`, all three methods use that latest time instead.

Closed (the start):
- `allow` returns True.
- A failure recorded at time `t` counts while `now - t < window`. When a new failure brings the count to `threshold`, the breaker opens at that moment. A success changes nothing: earlier failures still count.

Open:
- The current wait starts out as `cooldown`. Until that much time has passed since opening, `allow` returns False. Exactly when it has passed, the breaker is half-open.
- Results recorded while open are late answers to old requests. Ignore them, apart from the clock.

Half-open:
- The first `allow` returns True: this is the probe. After that `allow` returns False until the probe's result is recorded.
- If no result has come once the current wait has passed since the probe was sent, the probe is lost: the next `allow` returns True and sends a new probe. The current wait does not change.
- A result recorded before any probe has been sent is ignored like a late answer. Otherwise it is the probe's result, even if the probe is already lost.
- Probe succeeded: the breaker closes, all earlier failures are forgotten, and the current wait goes back to `cooldown`.
- Probe failed: the breaker opens again at that moment, and the current wait doubles, but never goes above `max_cooldown`.

`threshold` below 1, `window` or `cooldown` of 0 or less, or `max_cooldown` below `cooldown` raises ValueError.
