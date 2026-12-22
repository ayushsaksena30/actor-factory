"""Stock reservations for shopping carts."""

import itertools
import time


class OutOfStock(Exception):
    """A cart asks for more units than are available."""


class Inventory:
    def __init__(self, stock, ttl, clock=time.monotonic):
        self._stock = dict(stock)
        self._held = {sku: 0 for sku in stock}
        self._ttl = ttl
        self._clock = clock
        self._reservations = {}  # rid -> (cart, expires)
        self._keys = {}  # key -> (cart, rid)
        self._ids = itertools.count(1)

    def _expire(self):
        now = self._clock()
        for rid, (_, expires) in list(self._reservations.items()):
            if now > expires:
                self._drop(rid)

    def _drop(self, rid):
        cart, _ = self._reservations.pop(rid)
        for sku, qty in cart.items():
            self._held[sku] -= qty

    def available(self, sku):
        self._expire()
        return self._stock[sku] - self._held[sku]

    def reserve(self, cart, key):
        self._expire()
        if key in self._keys:
            old_cart, rid = self._keys[key]
            if old_cart != cart:
                raise ValueError(f"key {key!r} was used for another cart")
            return rid
        rid = f"r{next(self._ids)}"
        self._keys[key] = (cart, rid)
        expires = None
        for sku, qty in cart.items():
            if qty < 1:
                raise ValueError(f"bad quantity for {sku!r}")
            if self.available(sku) < qty:
                raise OutOfStock(sku)
            expires = self._clock() + self._ttl
            self._held[sku] += qty
        self._reservations[rid] = (cart, expires)
        return rid

    def reservation(self, rid):
        self._expire()
        entry = self._reservations.get(rid)
        return entry[0] if entry else None

    def release(self, rid):
        self._expire()
        if rid not in self._reservations:
            return False
        self._drop(rid)
        return True
