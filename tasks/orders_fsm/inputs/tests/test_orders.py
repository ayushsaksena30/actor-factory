from orders import replay


def ev(seq, type, amount=None, order="A"):
    return {"order": order, "seq": seq, "type": type, **({"amount": amount} if amount is not None else {})}


def test_happy_path():
    out = replay([ev(1, "create"), ev(2, "pay", 500), ev(3, "ship"), ev(4, "deliver")])
    assert out["A"] == {"state": "delivered", "paid": 500, "refunded": 0, "rejected": [], "pending": 0}


def test_repeated_event_is_ignored():
    out = replay([ev(1, "create"), ev(1, "create"), ev(2, "pay", 500)])
    assert out["A"]["state"] == "paid" and out["A"]["rejected"] == []


def test_full_refund():
    out = replay([ev(1, "create"), ev(2, "pay", 500), ev(3, "refund", 500)])
    assert out["A"]["state"] == "refunded"
