"""Replays order events into the final status of each order."""

NEXT = {"create": "created", "pay": "paid", "ship": "shipped", "deliver": "delivered", "cancel": "cancelled"}
ALLOWED = {
    "create": (None,),
    "pay": ("created",),
    "ship": ("paid",),
    "deliver": ("shipped",),
    "cancel": ("created", "paid", "shipped"),
    "refund": ("paid", "shipped", "delivered"),
}


def _new():
    return {"state": None, "paid": 0, "refunded": 0, "rejected": [], "pending": 0, "last": 0}


def replay(events):
    orders = {}
    for event in events:
        order = orders.setdefault(event["order"], _new())
        if event["seq"] <= order["last"]:
            continue                      # duplicate
        order["last"] = event["seq"]
        kind = event["type"]
        if order["state"] not in ALLOWED[kind]:
            order["rejected"].append(event["seq"])
            continue
        if kind == "pay":
            order["paid"] = event["amount"]
        if kind == "refund":
            order["refunded"] += event["amount"]
            if order["refunded"] >= order["paid"]:
                order["state"] = "refunded"
            continue
        order["state"] = NEXT[kind]
    for order in orders.values():
        del order["last"]
    return orders
