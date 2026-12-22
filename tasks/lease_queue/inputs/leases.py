"""A job queue with leases."""


class LeaseQueue:
    def __init__(self, ttl, max_attempts):
        self.ttl = ttl
        self.max_attempts = max_attempts
        self._ready = []        # [job, available_from]
        self._leased = {}       # job -> [token, expires]
        self._attempts = {}
        self._dead = []
        self._token = 0

    def _expire(self, now):
        """Give expired leases back. They go to the end of the queue."""
        for job, (token, expires) in list(self._leased.items()):
            if now > expires:
                self._release(job, now)

    def _release(self, job, available_from):
        del self._leased[job]
        if self._attempts[job] > self.max_attempts:
            self._dead.append(job)
        else:
            self._ready.append([job, available_from])

    def put(self, job, now):
        """Add a job. A job that is already waiting is not added twice."""
        if any(j == job for j, _ in self._ready):
            return False
        self._ready.append([job, now])
        self._attempts[job] = 0
        return True

    def claim(self, now):
        """Lease the next job in the queue."""
        self._expire(now)
        self._token += 1
        for entry in self._ready:
            job, available_from = entry
            if available_from <= now:
                self._ready.remove(entry)
                self._attempts[job] += 1
                self._leased[job] = [self._token, now + self.ttl]
                return job, self._token
        return None

    def renew(self, job, token, now):
        """Extend the lease by ttl."""
        if job in self._leased:
            self._leased[job][1] += self.ttl
            return True
        return False

    def ack(self, job, token, now):
        """Finish a job."""
        if job in self._leased:
            del self._leased[job]
            return True
        return False

    def nack(self, job, token, now, delay=0):
        """Give a job back."""
        if job in self._leased and self._leased[job][0] == token:
            self._release(job, now + delay)
            return True
        return False

    def revive(self, job, now):
        """Put a dead job back."""
        if job in self._dead:
            self._dead.remove(job)
            self._ready.append([job, now])
            return True
        return False

    def dead(self, now):
        """Dead jobs, oldest death first."""
        self._expire(now)
        return self._dead

    def stats(self, now):
        """Count jobs by state."""
        self._expire(now)
        available = sum(1 for _, t in self._ready if t <= now)
        return {"available": available, "delayed": len(self._ready) - available,
                "leased": len(self._leased), "dead": len(self._dead)}
