FROM = {"create": (None,), "pay": ("created",), "ship": ("paid",), "deliver": ("shipped",),
        "cancel": ("created", "paid"), "refund": ("paid", "delivered", "cancelled")}
TO = {"create": "created", "pay": "paid", "ship": "shipped", "deliver": "delivered", "cancel": "cancelled"}

def _apply(o, e):
    kind = e["type"]
    if kind not in FROM or o["state"] not in FROM[kind]:
        return False
    if kind in ("pay", "refund") and e["amount"] <= 0:
        return False
    if kind == "ship" and o["refunded"]:
        return False
    if kind == "refund":
        if o["refunded"] + e["amount"] > o["paid"]:
            return False
        o["refunded"] += e["amount"]
        if o["refunded"] == o["paid"]:
            o["state"] = "refunded"
        return True
    if kind == "pay":
        o["paid"] = e["amount"]
    o["state"] = TO[kind]
    return True

def replay(events):
    by = {}
    for e in events:
        by.setdefault(e["order"], {}).setdefault(e["seq"], e)
    out = {}
    for oid, evs in by.items():
        o = {"state": None, "paid": 0, "refunded": 0, "rejected": [], "pending": 0}
        n = 1
        while n in evs:
            if not _apply(o, evs[n]):
                o["rejected"].append(n)
            n += 1
        o["pending"] = len(evs) - (n - 1)
        out[oid] = o
    return out
