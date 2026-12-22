import pytest
from limiter import RateLimiter

def test_boundary():
    r = RateLimiter(1, 10)
    assert r.allow("a", 0) is True and r.allow("a", 9) is False and r.allow("a", 10) is True

def test_denied_not_recorded():
    r = RateLimiter(2, 10)
    assert [r.allow("a", t) for t in (0, 1, 2, 3, 9, 10, 10.5, 11)] == [True, True, False, False, False, True, False, True]

def test_instances_and_keys_independent():
    a, b = RateLimiter(1, 10), RateLimiter(1, 10)
    assert a.allow("k", 0) and b.allow("k", 0) and a.allow("j", 0)

def test_remaining():
    r = RateLimiter(2, 10)
    assert r.remaining("a", 0) == 2
    r.allow("a", 0); r.allow("a", 5); r.allow("a", 6)
    assert [r.remaining("a", t) for t in (6, 9.5, 10, 15)] == [0, 0, 1, 2]

def test_retry_after_uses_the_oldest_hit():
    r = RateLimiter(2, 10)
    assert r.retry_after("a", 0) == 0
    r.allow("a", 0); r.allow("a", 4)
    assert r.retry_after("a", 6) == 4 and r.retry_after("a", 10) == 0

def test_queries_have_no_side_effects():
    r = RateLimiter(1, 10)
    r.allow("a", 0)
    assert r.remaining("a", 100) == 1 and r.retry_after("a", 100) == 0
    assert r.remaining("a", 5) == 0 and r.retry_after("a", 5) == 5 and r.allow("a", 5) is False

def test_clock_backwards():
    r = RateLimiter(2, 10)
    assert r.allow("a", 100) and r.allow("a", 50)          # the second counts as 100
    assert r.remaining("a", 50) == 0 and r.retry_after("a", 50) == 10
    assert r.allow("a", 109) is False and r.retry_after("a", 0) == 1
    assert r.allow("a", 110) and r.allow("a", 110) and not r.allow("a", 110)

def test_denied_call_advances_the_clock():
    r = RateLimiter(1, 10)
    r.allow("a", 0)
    assert r.allow("a", 8) is False
    assert r.retry_after("a", 3) == 2

def test_clock_is_per_key():
    r = RateLimiter(1, 10)
    r.allow("a", 100)
    assert r.allow("b", 0) and r.allow("b", 10)

def test_limit_zero():
    r = RateLimiter(0, 10)
    assert r.allow("a", 0) is False and r.remaining("a", 0) == 0 and r.retry_after("a", 0) is None

@pytest.mark.parametrize("args", [(-1, 10), (1, 0), (1, -5)])
def test_bad_arguments(args):
    with pytest.raises(ValueError):
        RateLimiter(*args)
