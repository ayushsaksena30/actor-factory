`orders.py` replays order events and reports where each order ended up. It gives wrong results in production, where events arrive late, twice or not at all. Fix `replay(events)` to follow these rules. The tests in `tests/test_orders.py` cover only the happy path and prove little.

Each event is a dict with `order`, `seq`, `type`, and `amount` (integer cents) for `pay` and `refund`. Return a dict from order id to a dict with exactly these keys: `state`, `paid`, `refunded`, `rejected`, `pending`.

Which events are processed:
- Per order, `seq` starts at 1. Process an order's events by ascending `seq`, whatever order they arrive in.
- If several events of one order have the same `seq`, only the first one to arrive exists. Ignore the others completely, even if they differ.
- Stop at the first missing `seq`. Later events of that order are not processed; `pending` is how many of them there are.

What an event does. If it isn't allowed, it is rejected: its `seq` is added to `rejected` (a list in ascending order), nothing else changes, and processing goes on with the next `seq`.
- `create`: only as long as the order has no state yet. State becomes `created`.
- `pay`: only in `created`, and only if `amount` is above 0. State becomes `paid`, and `paid` is set to the amount.
- `ship`: only in `paid`, and only if nothing has been refunded. State becomes `shipped`.
- `deliver`: only in `shipped`. State becomes `delivered`.
- `cancel`: only in `created` or `paid`. State becomes `cancelled`.
- `refund`: only in `paid`, `delivered` or `cancelled`, only if `amount` is above 0, and only if the total refunded would not exceed `paid`. It adds to `refunded`. When `refunded` reaches `paid`, the state becomes `refunded`; before that the state stays as it is.
- Any other type is rejected.

`state` is None until a `create` has been accepted. `paid` and `refunded` start at 0. The result lists orders by the arrival of their first event. Never modify the input.
