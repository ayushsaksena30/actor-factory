from leases import LeaseQueue

def q(*jobs, ttl=10, n=3):
    x = LeaseQueue(ttl, n)
    for j in jobs:
        assert x.put(j, 0) is True
    return x

def st(x, now):
    s = x.stats(now)
    return s["available"], s["delayed"], s["leased"], s["dead"]

def test_expiry_boundary():
    x = q("a")
    assert x.claim(0) == ("a", 1) and x.claim(9.9) is None and x.claim(10) == ("a", 2)

def test_old_token_and_expired_lease_are_refused():
    x = q("a")
    x.claim(0)
    assert x.renew("a", 1, 10) is False and x.ack("a", 1, 10) is False and x.nack("a", 1, 10) is False
    assert x.claim(10) == ("a", 2)
    assert x.renew("a", 1, 11) is False and x.ack("a", 1, 11) is False and x.nack("a", 1, 11) is False
    assert x.ack("a", 2, 11) is True and x.ack("a", 2, 11) is False and x.ack("zz", 1, 11) is False

def test_renew_runs_from_now():
    x = q("a")
    x.claim(0)
    assert x.renew("a", 1, 2) and x.renew("a", 1, 3)
    assert st(x, 12.9) == (0, 0, 1, 0) and x.claim(13) == ("a", 2)

def test_failed_claim_uses_no_token():
    x = LeaseQueue(10, 3)
    assert x.claim(0) is None and x.claim(1) is None
    x.put("a", 2)
    assert x.claim(2) == ("a", 1)

def test_expired_job_is_available_from_the_expiry():
    x = q("a")
    x.claim(0)                       # expires at 10
    x.put("b", 11)
    assert x.claim(50)[0] == "a" and x.claim(50)[0] == "b"
    x = q("a")
    x.claim(0)
    x.put("b", 9)
    assert x.claim(50)[0] == "b"

def test_ties_go_to_the_first_put():
    x = q("a", "b", "c")
    assert [x.claim(0)[0] for _ in "abc"] == ["a", "b", "c"]
    x.nack("c", 3, 5); x.nack("a", 1, 5); x.nack("b", 2, 5)
    assert [x.claim(5)[0] for _ in "abc"] == ["a", "b", "c"]

def test_delay_and_order_by_available_from():
    x = q("a", "b")
    x.claim(0); x.claim(0)
    x.nack("a", 1, 1, 5); x.nack("b", 2, 2, 1)
    assert st(x, 2) == (0, 2, 0, 0) and x.claim(2) is None and st(x, 3) == (1, 1, 0, 0)
    assert x.claim(6)[0] == "b" and x.claim(6)[0] == "a"

def test_put_known_job():
    x = q("a", n=1)
    assert x.put("a", 0) is False
    x.claim(0)
    assert x.put("a", 1) is False and x.put("a", 10) is False and x.dead(10) == ["a"]
    x = q("a")
    x.claim(0); x.nack("a", 1, 0, 100)
    assert x.put("a", 1) is False and st(x, 1) == (0, 1, 0, 0)

def test_acked_job_is_new_again():
    x = q("a", "b", n=2)
    x.claim(0); x.nack("a", 1, 0); assert x.claim(0) == ("a", 2)
    assert x.ack("a", 2, 0) and st(x, 0) == (1, 0, 0, 0) and x.put("a", 0) is True
    assert x.claim(0)[0] == "b" and x.claim(0)[0] == "a"
    x.nack("a", 4, 1)
    assert x.dead(1) == [] and x.claim(1)[0] == "a"

def test_death_on_last_attempt():
    x = q("a", n=2)
    x.claim(0); x.nack("a", 1, 1)
    x.claim(1)
    assert x.nack("a", 2, 2, 99) is True and x.dead(2) == ["a"] and x.claim(200) is None and st(x, 2) == (0, 0, 0, 1)

def test_death_order_is_by_time_of_death():
    x = q("a", "b", "c", n=1)
    x.claim(0); x.claim(1); x.claim(2)
    x.renew("a", 1, 5)               # a dies at 15, b at 11
    x.nack("c", 3, 12)               # c dies at 12
    assert x.dead(14) == ["b", "c"] and x.dead(30) == ["b", "c", "a"]

def test_death_ties_in_put_order():
    x = q("a", "b", "c", n=1)
    for _ in "abc":
        x.claim(0)
    x.nack("c", 3, 5); x.nack("a", 1, 5); x.nack("b", 2, 5)
    assert x.dead(5) == ["a", "b", "c"]

def test_revive():
    x = q("a", "b", n=1)
    x.claim(0)
    assert x.revive("a", 5) is False and x.revive("b", 5) is False and x.revive("z", 5) is False
    assert x.revive("a", 10) is True and x.dead(10) == [] and x.revive("a", 10) is False
    assert x.claim(10)[0] == "b" and x.claim(10) == ("a", 3)
    assert x.dead(19) == [] and x.dead(20) == ["a", "b"]

def test_revived_job_keeps_its_place():
    x = q("a", n=1)
    x.claim(0); x.nack("a", 1, 1)
    x.put("b", 5); x.revive("a", 5)
    assert x.claim(5)[0] == "a"

def test_looking_changes_nothing():
    x = q("a", n=1)
    x.claim(0)
    assert x.dead(1000) == ["a"] and st(x, 1000) == (0, 0, 0, 1)
    assert x.dead(1) == [] and st(x, 1) == (0, 0, 1, 0) and x.ack("a", 1, 5) is True
    x = q("a", n=1)
    x.claim(0); x.nack("a", 1, 0)
    x.dead(0).append("zz")
    assert x.dead(0) == ["a"]

def test_clock_backwards():
    x = q("a")
    x.claim(5)
    assert x.renew("a", 1, 2) is True                 # counts as 5
    assert st(x, 14.9) == (0, 0, 1, 0) and st(x, 15) == (1, 0, 0, 0)

def test_failed_calls_advance_the_clock():
    x = q("a")
    x.claim(0)
    assert x.ack("a", 99, 10) is False and x.ack("a", 1, 5) is False and st(x, 0) == (1, 0, 0, 0)
    x = q("a")
    x.claim(0)
    assert x.claim(10) == ("a", 2)
    x = q("a", n=1)
    x.claim(0)
    assert x.put("a", 10) is False and x.dead(0) == ["a"]

def test_expiry_then_later_events_are_dated_right():
    x = q("a", "b", n=1)
    x.claim(0); x.claim(3)
    x.put("c", 100)
    assert x.dead(100) == ["a", "b"] and x.revive("b", 100) and x.claim(100)[0] == "b" and x.claim(100)[0] == "c"
