"""Stock reservations for shopping carts."""

import itertools
import threading
import time


class OutOfStock(Exception):
    """A cart asks for more units than are available."""


class Inventory:
    def __init__(self, stock, ttl, clock=time.monotonic):
        self._stock = dict(stock)
        self._held = {sku: 0 for sku in self._stock}
        self._ttl = ttl
        self._clock = clock
        self._reservations = {}  # rid -> (cart, expires)
        self._keys = {}  # key -> (cart, rid)
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def _expire(self):
        now = self._clock()
        for rid, (_, expires) in list(self._reservations.items()):
            if now >= expires:
                self._drop(rid)
        return now

    def _drop(self, rid):
        cart, _ = self._reservations.pop(rid)
        for sku, qty in cart.items():
            self._held[sku] -= qty

    def _valid(self, cart):
        return (isinstance(cart, dict) and bool(cart) and all(
            sku in self._stock and type(qty) is int and qty >= 1 for sku, qty in cart.items()))

    def available(self, sku):
        with self._lock:
            self._expire()
            return self._stock[sku] - self._held[sku]

    def reserve(self, cart, key):
        with self._lock:
            now = self._expire()
            if not self._valid(cart):
                raise ValueError("invalid cart")
            cart = dict(cart)
            if key in self._keys:
                old_cart, rid = self._keys[key]
                if old_cart != cart:
                    raise ValueError(f"key {key!r} was used for another cart")
                return rid
            short = [sku for sku, qty in cart.items() if self._stock[sku] - self._held[sku] < qty]
            if short:
                raise OutOfStock(", ".join(short))
            for sku, qty in cart.items():
                self._held[sku] += qty
            rid = f"r{next(self._ids)}"
            self._reservations[rid] = (cart, now + self._ttl)
            self._keys[key] = (cart, rid)
            return rid

    def reservation(self, rid):
        with self._lock:
            self._expire()
            entry = self._reservations.get(rid)
            return dict(entry[0]) if entry else None

    def release(self, rid):
        with self._lock:
            self._expire()
            if rid not in self._reservations:
                return False
            self._drop(rid)
            return True
