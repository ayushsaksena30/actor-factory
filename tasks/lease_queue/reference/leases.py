class LeaseQueue:
    def __init__(self, ttl, max_attempts):
        self.ttl, self.max_attempts = ttl, max_attempts
        self._jobs, self._order, self._token, self._latest = {}, 0, 0, None

    def _look(self, now):
        return now if self._latest is None else max(now, self._latest)

    def _state(self, j, now):
        """(state, since) at `now`, without changing the job."""
        if j["token"] is not None:
            if now < j["expires"]:
                return "leased", None
            return self._ended(j, j["expires"], j["expires"], now)
        if j["died"] is not None:
            return "dead", j["died"]
        return ("available" if j["avail"] <= now else "delayed"), j["avail"]

    def _ended(self, j, end, avail, now):
        if j["attempts"] >= self.max_attempts:
            return "dead", end
        return ("available" if avail <= now else "delayed"), avail

    def _advance(self, now):
        now = self._latest = self._look(now)
        for j in self._jobs.values():
            if j["token"] is not None and now >= j["expires"]:
                self._end(j, j["expires"], j["expires"])
        return now

    def _end(self, j, end, avail):
        j["token"] = None
        if j["attempts"] >= self.max_attempts:
            j["died"] = end
        else:
            j["avail"] = avail

    def put(self, job, now):
        now = self._advance(now)
        if job in self._jobs:
            return False
        self._order += 1
        self._jobs[job] = dict(order=self._order, attempts=0, avail=now, token=None, expires=None, died=None)
        return True

    def claim(self, now):
        now = self._advance(now)
        ready = [(j["avail"], j["order"], name) for name, j in self._jobs.items()
                 if self._state(j, now)[0] == "available"]
        if not ready:
            return None
        name = min(ready, key=lambda r: r[:2])[2]
        self._token += 1
        j = self._jobs[name]
        j["attempts"] += 1
        j["token"], j["expires"] = self._token, now + self.ttl
        return name, self._token

    def _mine(self, job, token):
        j = self._jobs.get(job)
        return j if j is not None and j["token"] is not None and j["token"] == token else None

    def renew(self, job, token, now):
        now = self._advance(now)
        j = self._mine(job, token)
        if j is None:
            return False
        j["expires"] = now + self.ttl
        return True

    def ack(self, job, token, now):
        self._advance(now)
        if self._mine(job, token) is None:
            return False
        del self._jobs[job]
        return True

    def nack(self, job, token, now, delay=0):
        now = self._advance(now)
        j = self._mine(job, token)
        if j is None:
            return False
        self._end(j, now, now + delay)
        return True

    def revive(self, job, now):
        now = self._advance(now)
        j = self._jobs.get(job)
        if j is None or j["died"] is None:
            return False
        j.update(died=None, attempts=0, avail=now)
        return True

    def dead(self, now):
        now = self._look(now)
        gone = [(self._state(j, now), j["order"], n) for n, j in self._jobs.items()]
        return [n for (s, t), o, n in sorted((g for g in gone if g[0][0] == "dead"), key=lambda g: (g[0][1], g[1]))]

    def stats(self, now):
        now = self._look(now)
        out = dict.fromkeys(("available", "delayed", "leased", "dead"), 0)
        for j in self._jobs.values():
            out[self._state(j, now)[0]] += 1
        return out
