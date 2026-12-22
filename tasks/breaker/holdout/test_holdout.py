import pytest
from breaker import Breaker

def opened(at=0, max_cooldown=50):
    b = Breaker(1, 10, 10, max_cooldown)
    b.record(at, False)
    return b

def test_threshold_and_window_boundary():
    b = Breaker(2, 10, 5, 5)
    b.record(0, False); b.record(10, False)
    assert b.state(10) == "closed" and b.allow(10) is True
    b.record(19, False)
    assert b.state(19) == "open" and b.allow(19) is False

def test_success_does_not_clear_failures():
    b = Breaker(2, 10, 5, 5)
    b.record(0, False); b.record(1, True); b.record(2, False)
    assert b.state(2) == "open"

def test_cooldown_boundary_and_single_probe():
    b = opened()
    assert b.allow(9.5) is False and b.state(9.5) == "open" and b.state(10) == "half_open"
    assert [b.allow(10), b.allow(10), b.allow(19)] == [True, False, False] and b.state(19) == "half_open"

def test_lost_probe_is_replaced_without_doubling():
    b = opened()
    b.allow(12)
    assert [b.allow(21), b.allow(22), b.allow(31), b.allow(32)] == [False, True, False, True]
    b.record(33, False)                                   # doubles once: 20
    assert b.allow(52) is False and b.allow(53) is True

def test_result_of_a_lost_probe_counts():
    b = opened()
    b.allow(10); b.record(40, True)
    assert b.state(40) == "closed"

def test_doubling_is_capped_and_reset():
    b = opened(max_cooldown=35)
    t = 0
    for wait in (10, 20, 35, 35):
        assert b.allow(t + wait - 1) is False and b.allow(t + wait) is True
        t += wait
        b.record(t, False)
    assert b.allow(t + 35) is True
    b.record(t + 36, True)
    assert b.state(t + 36) == "closed"
    b.record(t + 37, False)
    assert b.allow(t + 46) is False and b.allow(t + 47) is True

def test_late_results_while_open_are_ignored():
    b = opened()
    b.record(3, True)
    assert b.state(3) == "open"
    b.record(9, False)                                    # neither extends nor doubles
    assert b.allow(10) is True

def test_result_before_any_probe_is_ignored():
    for ok in (True, False):
        b = opened()
        b.record(11, ok)
        assert b.state(11) == "half_open" and b.allow(11) is True and b.allow(11) is False

def test_failures_forgotten_after_closing():
    b = Breaker(2, 100, 5, 5)
    b.record(0, False); b.record(1, False)
    assert b.allow(6); b.record(7, True); b.record(8, False)
    assert b.state(8) == "closed"
    b.record(9, False)
    assert b.state(9) == "open"

def test_state_has_no_side_effects():
    b = opened()
    assert b.state(1000) == "half_open" and b.state(5) == "open" and b.allow(5) is False
    b = Breaker(2, 10, 5, 5)
    b.record(0, False)
    assert b.state(500) == "closed"
    b.record(1, False)
    assert b.state(1) == "open"

def test_clock_backwards():
    b = Breaker(2, 10, 5, 5)
    b.record(100, False); b.record(50, False)             # counts as 100
    assert b.state(0) == "open" and b.allow(104) is False and b.allow(3) is False and b.allow(105) is True

def test_allow_and_ignored_results_advance_the_clock():
    b = Breaker(1, 10, 10, 50)
    b.allow(20); b.record(5, False)                       # opens at 20
    assert b.state(29) == "open" and b.state(30) == "half_open"
    b.record(30, True)                                    # ignored, but time is now 30
    assert b.state(0) == "half_open" and b.allow(0) is True

def test_old_failures_do_not_reopen_after_probe_failure_cycle():
    b = Breaker(2, 1000, 5, 20)
    b.record(0, False); b.record(1, False)
    b.allow(6); b.record(6, False)                        # wait 10
    b.allow(16); b.record(16, True)
    b.record(17, False)
    assert b.state(17) == "closed"

@pytest.mark.parametrize("args", [(0, 1, 1, 1), (1, 0, 1, 1), (1, 1, 0, 1), (1, 1, 2, 1), (1, -1, 1, 1)])
def test_bad_arguments(args):
    with pytest.raises(ValueError):
        Breaker(*args)
