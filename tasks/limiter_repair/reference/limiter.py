class RateLimiter:
    def __init__(self, limit, window):
        if limit < 0 or window <= 0:
            raise ValueError("bad limit or window")
        self.limit, self.window = limit, window
        self._hits, self._latest = {}, {}

    def _view(self, key, now):
        now = max(now, self._latest.get(key, now))
        return now, [t for t in self._hits.get(key, []) if now - t < self.window]

    def allow(self, key, now):
        now, live = self._view(key, now)
        self._latest[key] = now
        ok = len(live) < self.limit
        self._hits[key] = live + [now] if ok else live
        return ok

    def remaining(self, key, now):
        return self.limit - len(self._view(key, now)[1])

    def retry_after(self, key, now):
        if self.limit == 0:
            return None
        now, live = self._view(key, now)
        return 0 if len(live) < self.limit else live[0] + self.window - now
