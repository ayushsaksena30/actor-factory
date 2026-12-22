import threading
import time

import pytest
from inventory import Inventory, OutOfStock


class Clock:
    """A clock the test sets by hand. `delay` makes every reading slow."""

    def __init__(self, now=0.0, delay=0.0):
        self.now, self.delay = now, delay

    def __call__(self):
        if self.delay:
            time.sleep(self.delay)
        return self.now


def run_together(n, fn):
    """Start `fn(i)` on n threads at the same moment; return ("ok", value) or ("err", exc)."""
    barrier = threading.Barrier(n)
    results = [None] * n

    def worker(i):
        barrier.wait()
        try:
            results[i] = ("ok", fn(i))
        except Exception as exc:  # noqa: BLE001 - the test inspects it
            results[i] = ("err", exc)

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert not any(t.is_alive() for t in threads), "a thread is stuck"
    return results


# --- Threads ---------------------------------------------------------------

def test_six_buyers_race_for_the_last_unit():
    for _ in range(15):
        inv = Inventory({"widget": 1}, ttl=60, clock=Clock(delay=0.001))
        results = run_together(6, lambda i: inv.reserve({"widget": 1}, f"buyer-{i}"))
        wins = [v for kind, v in results if kind == "ok"]
        losses = [v for kind, v in results if kind == "err"]
        assert len(wins) == 1
        assert len(losses) == 5 and all(isinstance(e, OutOfStock) for e in losses)
        assert inv.available("widget") == 0
        assert inv.reservation(wins[0]) == {"widget": 1}


def test_multi_sku_carts_never_oversell_under_contention():
    stock = {"a": 3, "b": 3, "c": 2}
    carts = [{"a": 2, "b": 1}, {"b": 2, "c": 1}, {"a": 1, "c": 1}, {"c": 2},
             {"a": 1, "b": 1, "c": 1}, {"a": 3}]
    for _ in range(10):
        inv = Inventory(stock, ttl=60, clock=Clock(delay=0.001))
        results = run_together(6, lambda i: inv.reserve(carts[i], f"k{i}"))
        held = dict.fromkeys(stock, 0)
        for kind, value in results:
            if kind == "ok":
                for sku, qty in inv.reservation(value).items():
                    held[sku] += qty
            else:
                assert isinstance(value, OutOfStock)
        for sku in stock:
            assert held[sku] <= stock[sku]
            assert inv.available(sku) == stock[sku] - held[sku]


def test_concurrent_retries_with_one_key_make_one_reservation():
    for _ in range(10):
        inv = Inventory({"w": 10}, ttl=60, clock=Clock(delay=0.001))
        results = run_together(6, lambda i: inv.reserve({"w": 2}, "same-key"))
        assert all(kind == "ok" for kind, _ in results)
        assert len({v for _, v in results}) == 1
        assert inv.available("w") == 8


def test_failing_carts_under_contention_hold_nothing():
    inv = Inventory({"a": 5, "b": 1}, ttl=60, clock=Clock(delay=0.001))
    results = run_together(6, lambda i: inv.reserve({"a": 1, "b": 2}, f"k{i}"))
    assert all(kind == "err" and isinstance(v, OutOfStock) for kind, v in results)
    assert inv.available("a") == 5 and inv.available("b") == 1


def test_concurrent_reserve_and_release_keep_counts_consistent():
    inv = Inventory({"w": 3}, ttl=60, clock=Clock(delay=0.0005))

    def churn(i):
        for n in range(10):
            try:
                rid = inv.reserve({"w": 1}, f"t{i}-{n}")
            except OutOfStock:
                continue
            assert inv.available("w") >= 0
            assert inv.release(rid) is True

    results = run_together(6, churn)
    assert all(kind == "ok" for kind, _ in results), results
    assert inv.available("w") == 3


# --- All or nothing ----------------------------------------------------------

def test_out_of_stock_cart_holds_nothing():
    inv = Inventory({"a": 5, "b": 1}, ttl=60, clock=Clock())
    with pytest.raises(OutOfStock):
        inv.reserve({"a": 3, "b": 2}, "k1")
    assert inv.available("a") == 5 and inv.available("b") == 1
    rid = inv.reserve({"a": 5, "b": 1}, "k2")
    assert inv.reservation(rid) == {"a": 5, "b": 1}


@pytest.mark.parametrize("cart", [
    {}, {"a": 1, "nope": 1}, {"a": 2, "b": 0}, {"a": -1}, {"a": True}, {"a": 1.0}, {"a": "1"},
])
def test_invalid_cart_raises_value_error_and_holds_nothing(cart):
    inv = Inventory({"a": 5, "b": 1}, ttl=60, clock=Clock())
    with pytest.raises(ValueError):
        inv.reserve(cart, "k")
    assert inv.available("a") == 5 and inv.available("b") == 1


def test_unknown_sku_in_available_raises_key_error():
    inv = Inventory({"a": 1}, ttl=60, clock=Clock())
    with pytest.raises(KeyError):
        inv.available("zzz")


def test_zero_stock_sku():
    inv = Inventory({"a": 0, "b": 2}, ttl=60, clock=Clock())
    with pytest.raises(OutOfStock):
        inv.reserve({"b": 1, "a": 1}, "k")
    assert inv.available("b") == 2


# --- Idempotency keys ----------------------------------------------------------

def test_same_key_and_equal_cart_returns_the_original_reservation():
    inv = Inventory({"a": 5, "b": 5}, ttl=60, clock=Clock())
    rid = inv.reserve({"a": 1, "b": 2}, "k")
    assert inv.reserve({"b": 2, "a": 1}, "k") == rid
    assert inv.available("a") == 4 and inv.available("b") == 3


def test_same_key_with_a_different_cart_raises_and_changes_nothing():
    inv = Inventory({"a": 5, "b": 5}, ttl=60, clock=Clock())
    rid = inv.reserve({"a": 1, "b": 2}, "k")
    for other in ({"a": 1, "b": 1}, {"a": 1}, {"a": 2, "b": 2}):
        with pytest.raises(ValueError):
            inv.reserve(other, "k")
    assert inv.available("a") == 4 and inv.available("b") == 3
    assert inv.reservation(rid) == {"a": 1, "b": 2}


def test_retry_after_release_or_expiry_returns_the_id_and_holds_nothing():
    clock = Clock()
    inv = Inventory({"a": 2}, ttl=10, clock=clock)
    rid = inv.reserve({"a": 1}, "k1")
    assert inv.release(rid) is True
    assert inv.reserve({"a": 1}, "k1") == rid
    assert inv.available("a") == 2 and inv.reservation(rid) is None

    rid2 = inv.reserve({"a": 2}, "k2")
    clock.now = 10
    assert inv.reserve({"a": 2}, "k2") == rid2
    assert inv.available("a") == 2 and inv.reservation(rid2) is None


def test_a_call_that_raised_does_not_use_up_its_key():
    inv = Inventory({"a": 1}, ttl=60, clock=Clock())
    blocker = inv.reserve({"a": 1}, "other")
    with pytest.raises(OutOfStock):
        inv.reserve({"a": 1}, "k")
    inv.release(blocker)
    rid = inv.reserve({"a": 1}, "k")
    assert rid != blocker and inv.reservation(rid) == {"a": 1}

    with pytest.raises(ValueError):
        inv.reserve({"a": 0}, "k2")
    inv.release(rid)
    assert inv.reservation(inv.reserve({"a": 1}, "k2")) == {"a": 1}


def test_reservations_are_independent_of_the_callers_dicts():
    inv = Inventory({"a": 5}, ttl=60, clock=Clock())
    cart = {"a": 2}
    rid = inv.reserve(cart, "k")
    cart["a"] = 3
    assert inv.reservation(rid) == {"a": 2}
    assert inv.reserve({"a": 2}, "k") == rid
    with pytest.raises(ValueError):
        inv.reserve(cart, "k")
    inv.reservation(rid)["a"] = 5
    assert inv.reservation(rid) == {"a": 2}
    assert inv.available("a") == 3


# --- Expiry ----------------------------------------------------------------------

def test_ttl_boundary():
    clock = Clock(now=100.0)
    inv = Inventory({"w": 1}, ttl=10, clock=clock)
    rid = inv.reserve({"w": 1}, "k")
    clock.now = 109.999
    assert inv.reservation(rid) == {"w": 1}
    assert inv.available("w") == 0
    with pytest.raises(OutOfStock):
        inv.reserve({"w": 1}, "k2")
    clock.now = 110.0
    assert inv.reservation(rid) is None
    assert inv.available("w") == 1
    assert inv.release(rid) is False
    rid2 = inv.reserve({"w": 1}, "k3")
    assert rid2 != rid and inv.reservation(rid2) == {"w": 1}


def test_expiry_frees_every_sku_without_any_call_in_between():
    clock = Clock()
    inv = Inventory({"a": 2, "b": 3}, ttl=5, clock=clock)
    inv.reserve({"a": 2, "b": 3}, "k")
    clock.now = 5
    rid = inv.reserve({"a": 2, "b": 3}, "k2")
    assert inv.reservation(rid) == {"a": 2, "b": 3}
    assert inv.available("a") == 0 and inv.available("b") == 0


def test_release_rules():
    inv = Inventory({"a": 2}, ttl=60, clock=Clock())
    rid = inv.reserve({"a": 2}, "k")
    assert inv.release("no-such-id") is False
    assert inv.release(rid) is True
    assert inv.release(rid) is False
    assert inv.available("a") == 2
