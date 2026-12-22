"""Sliding-window rate limiter."""


class RateLimiter:
    def __init__(self, limit, window, _hits={}):
        self.limit = limit
        self.window = window
        self._hits = _hits

    def _prune(self, key, now):
        hits = self._hits.setdefault(key, [])
        while hits and now - hits[0] > self.window:
            hits.pop(0)
        return hits

    def allow(self, key, now):
        """Record a request at `now` and say whether it is allowed."""
        hits = self._prune(key, now)
        hits.append(now)
        return len(hits) <= self.limit

    def remaining(self, key, now):
        """How many more requests would be allowed at `now`."""
        return self.limit - len(self._prune(key, now))

    def retry_after(self, key, now):
        """Seconds until the next request would be allowed; 0 if allowed now."""
        hits = self._prune(key, now)
        if len(hits) < self.limit:
            return 0
        return self.window - (now - hits[-1])
