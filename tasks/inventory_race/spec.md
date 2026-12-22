`inventory.py` holds stock for shopping carts. Under load it sells the same unit twice, a cart that fails can leave stock held, and retried requests create extra reservations. Fix `Inventory` so it follows these rules. Keep the class names and method signatures.

`Inventory(stock, ttl, clock=time.monotonic)`: `stock` maps each SKU (a string) to its number of units, 0 or more. `ttl` is how long a reservation lasts, in the clock's units. `clock()` returns the current time.

Carts:
- A cart is a dict that maps SKUs to quantities. It is valid if it is not empty, every SKU in it is in the stock, and every quantity is an int of 1 or more. `True` and `1.0` are not quantities.
- Two carts are equal if they have the same SKUs with the same quantities. Key order doesn't matter.
- `available(sku)` is the stock of that SKU minus the units held by active reservations. An unknown SKU raises KeyError.

Reserving:
- `reserve(cart, key)` either holds every unit the cart asks for and returns a new reservation id (a string), or holds nothing at all.
- An invalid cart raises ValueError. If any SKU has fewer units available than the cart asks for, it raises `OutOfStock` (defined in `inventory.py`). In both cases no unit is held: `available` is unchanged for every SKU.
- `key` makes retries safe. If a reservation was already made with this key and an equal cart, `reserve` returns that reservation's id and holds nothing more, even if the reservation has since expired or been released. If one was made with this key and a different cart, it raises ValueError and changes nothing.
- A call that raised does not use up its key: a later call with the same key is handled as if the key were new.
- Changing the cart dict after passing it in doesn't change the reservation.

Expiry and release:
- A reservation made when the clock read `t` expires when the clock reads `t + ttl` or later. From then on its units are available again.
- `reservation(rid)` returns a new dict with the cart of an active reservation, or None if the id is unknown or the reservation has expired or been released.
- `release(rid)` frees the units of an active reservation and returns True. It returns False if the id is unknown or the reservation has expired or was already released.
- There is no background thread. Every method behaves as if expired reservations were already gone.

Threads:
- Any method may be called from many threads at the same time, and every rule above holds under any interleaving. In particular, the units held by active reservations never add up to more than the stock of any SKU.
- Concurrent `reserve` calls with the same key and equal carts make one reservation, and all of them return its id.
- `clock` may be slow, and may be called from several threads at once.
