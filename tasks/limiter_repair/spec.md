`limiter.py` contains a sliding-window rate limiter that misbehaves in production. Fix it so that it follows these rules. Keep the class name and method signatures.

`RateLimiter(limit, window)` allows at most `limit` requests per `key` in any `window` seconds.

- `allow(key, now)` returns True and records the request if it is allowed, otherwise False. A denied request is not recorded and never delays later requests.
- A request recorded at time `t` counts while `now - t < window`. At exactly `t + window` it no longer counts.
- `remaining(key, now)` returns how many more requests would be allowed at `now`, never below 0.
- `retry_after(key, now)` returns 0 if a request would be allowed at `now`, otherwise the number of seconds until one would be. With `limit` 0 nothing is ever allowed, so it returns None.
- `remaining` and `retry_after` only look: calling them never changes any later result, whatever `now` they are given.
- Clocks can go backwards. If `now` is earlier than the latest `now` passed to `allow` for that key (allowed or denied), all three methods use that latest time instead for that key. `retry_after` is then counted from that latest time.
- Keys are independent, and so are RateLimiter instances.
- `limit` below 0 or `window` of 0 or less raises ValueError.
