import copy
import itertools
import pytest
from orders import replay

def ev(seq, type, amount=None, order="A"):
    return {"order": order, "seq": seq, "type": type, **({"amount": amount} if amount is not None else {})}

def a(*events):
    r = replay(list(events))["A"]
    assert set(r) == {"state", "paid", "refunded", "rejected", "pending"}
    return (r["state"], r["paid"], r["refunded"], r["rejected"], r["pending"])

C, P = ev(1, "create"), ev(2, "pay", 500)

def test_any_arrival_order():
    evs = [C, P, ev(3, "ship"), ev(4, "deliver")]
    for p in itertools.permutations(evs):
        assert a(*p) == ("delivered", 500, 0, [], 0)

def test_gap_and_pending():
    assert a(C, ev(3, "ship"), ev(4, "deliver")) == ("created", 0, 0, [], 2)
    assert a(ev(2, "pay", 5)) == (None, 0, 0, [], 1)
    assert a(C, ev(3, "ship"), ev(3, "ship"), ev(5, "ship")) == ("created", 0, 0, [], 2)

def test_first_arrival_of_a_seq_wins_even_out_of_order():
    assert a(ev(2, "pay", 700), ev(2, "pay", 500), C) == ("paid", 700, 0, [], 0)
    assert a(ev(2, "bogus"), C, P) == ("created", 0, 0, [2], 0)

def test_rejected_seq_is_consumed():
    assert a(C, ev(2, "ship"), ev(3, "pay", 5), ev(4, "create"), ev(5, "ship")) == ("shipped", 5, 0, [2, 4], 0)
    assert a(ev(1, "pay", 5), ev(2, "create"), ev(3, "pay", 6)) == ("paid", 6, 0, [1], 0)

@pytest.mark.parametrize("amount", [0, -5])
def test_bad_amounts(amount):
    assert a(C, ev(2, "pay", amount)) == ("created", 0, 0, [2], 0)
    assert a(C, P, ev(3, "refund", amount)) == ("paid", 500, 0, [3], 0)

def test_partial_refunds():
    assert a(C, P, ev(3, "refund", 200)) == ("paid", 500, 200, [], 0)
    assert a(C, P, ev(3, "refund", 200), ev(4, "ship")) == ("paid", 500, 200, [4], 0)
    assert a(C, P, ev(3, "refund", 200), ev(4, "refund", 301), ev(5, "refund", 300)) == ("refunded", 500, 500, [4], 0)
    assert a(C, P, ev(3, "refund", 500), ev(4, "refund", 1), ev(5, "cancel")) == ("refunded", 500, 500, [4, 5], 0)

def test_cancel():
    assert a(C, ev(2, "cancel"), ev(3, "refund", 1)) == ("cancelled", 0, 0, [3], 0)
    assert a(C, P, ev(3, "cancel"), ev(4, "refund", 100), ev(5, "refund", 400)) == ("refunded", 500, 500, [], 0)
    assert a(C, P, ev(3, "ship"), ev(4, "cancel"), ev(5, "refund", 5)) == ("shipped", 500, 0, [4, 5], 0)
    assert a(C, P, ev(3, "refund", 100), ev(4, "cancel")) == ("cancelled", 500, 100, [], 0)

def test_delivered_refund():
    assert a(C, P, ev(3, "ship"), ev(4, "deliver"), ev(5, "refund", 100)) == ("delivered", 500, 100, [], 0)

def test_orders_independent_and_in_arrival_order_and_input_untouched():
    evs = [ev(2, "pay", 1, "B"), ev(1, "create"), ev(1, "create", order="B")]
    before = copy.deepcopy(evs)
    out = replay(evs)
    assert list(out) == ["B", "A"] and out["B"]["state"] == "paid" and evs == before

def test_empty():
    assert replay([]) == {}
