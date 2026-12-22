class Breaker:
    def __init__(self, threshold, window, cooldown, max_cooldown):
        if threshold < 1 or window <= 0 or cooldown <= 0 or max_cooldown < cooldown:
            raise ValueError("bad arguments")
        self.threshold, self.window = threshold, window
        self.cooldown, self.max_cooldown = cooldown, max_cooldown
        self._wait, self._fails = cooldown, []
        self._opened = self._probe = self._latest = None

    def _time(self, now):
        return now if self._latest is None else max(now, self._latest)

    def _state(self, now):
        if self._opened is None:
            return "closed"
        return "half_open" if now - self._opened >= self._wait else "open"

    def state(self, now):
        return self._state(self._time(now))

    def allow(self, now):
        now = self._latest = self._time(now)
        state = self._state(now)
        if state != "half_open":
            return state == "closed"
        if self._probe is None or now - self._probe >= self._wait:
            self._probe = now
            return True
        return False

    def record(self, now, ok):
        now = self._latest = self._time(now)
        if self._opened is None:
            if not ok:
                self._fails = [t for t in self._fails if now - t < self.window] + [now]
                if len(self._fails) >= self.threshold:
                    self._opened, self._probe = now, None
        elif self._probe is not None:
            self._probe = None
            if ok:
                self._opened, self._fails, self._wait = None, [], self.cooldown
            else:
                self._opened, self._wait = now, min(self._wait * 2, self.max_cooldown)
