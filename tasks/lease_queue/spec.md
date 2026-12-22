`leases.py` is a job queue with leases. In production, jobs run twice, get lost or die too early. Fix `LeaseQueue(ttl, max_attempts)` to follow these rules. Keep the class name and method signatures. The docstrings in the file are older than this spec; where they disagree, this spec is right.

Methods that change the queue:
- `put(job, now)` adds a job, available from `now`. If the job is already in the queue in any form (available, delayed, leased or dead), it returns False and changes nothing. Otherwise True.
- `claim(now)` leases the job that has been available the longest, meaning the one with the earliest available-from time. Ties go to the job that was put first. Returns `(job, token)`, or None if no job is available. Tokens are 1, 2, 3, ... for the whole queue; a claim that returns None uses up no token. Each claim is one attempt of that job.
- `renew(job, token, now)`: the lease now runs until `now + ttl`.
- `ack(job, token, now)`: the job is done. The queue forgets it, so it can be put again as a new job.
- `nack(job, token, now, delay=0)`: gives the job back, available from `now + delay`.
- `renew`, `ack` and `nack` return True only if `token` belongs to the job's current lease and that lease has not expired. Otherwise they return False and change nothing.
- `revive(job, now)` makes a dead job available from `now` with no attempts used, and returns True. For any other job it returns False. A revived job keeps its original place for ties.

Leases and death:
- A lease made or renewed at time `t` has expired at exactly `t + ttl`.
- When a lease ends by expiry, the job is available from the moment of expiry, not from when somebody noticed.
- When a lease ends by expiry or `nack` and the job has used `max_attempts` attempts, it dies at that moment instead (a `nack` delay doesn't matter then).

Methods that only look, and never change any later result, whatever `now` they are given:
- `dead(now)`: list of dead jobs in the order they died; ties in the order they were put.
- `stats(now)`: a dict with the number of jobs that are `available`, `delayed`, `leased` and `dead`.

Clock: if `now` is earlier than the latest `now` given to a method that changes the queue (whatever it returned), every method uses that latest time instead.
