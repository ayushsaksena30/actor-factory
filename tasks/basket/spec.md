The `basket` package prices shopping baskets and works out refunds. All money is in integer cents. Totals don't add up in production. Fix the package to follow these rules; every module must keep doing what its docstrings promise. Comments in the code may be wrong.

`money.spread(total, weights)` splits `total` (0 or more) into integer parts in proportion to `weights` (integers, 0 or more). Each part is first rounded down; the cents left over go one each to the parts that lost the largest fraction, ties to the earlier one. The parts always add up to `total`. If all weights are 0, or there are none, `total` must be 0, otherwise it raises ValueError. All arithmetic is exact, also for very large numbers.

`pricing.price(lines, coupons)`:
- A line is a dict with `sku`, `unit` (cents per piece), `qty` (0 or more) and optionally `tags` (a list of strings). A line starts with the amount `unit * qty`.
- Coupons apply in the given order, each to the amounts the earlier ones left. A coupon is a dict with `code`, `kind`, `value` and optionally `tag` and `cap`. With `tag`, only lines having that tag are eligible; otherwise all are.
- A code counts once: later coupons with a code seen before are ignored, even if the earlier one gave no discount.
- `percent`: the discount is `value` percent of the sum of the eligible amounts, rounded to the nearest cent, half a cent up, and at most `cap` if there is one.
- `fixed`: the discount is `value`, at most the sum of the eligible amounts, and at most `cap` if there is one.
- For both, the discount is spread over the eligible lines in proportion to their current amounts.
- `nth`: put all pieces of the eligible lines in one row, by `unit` from high to low, ties by line order. Every `value`-th piece in the row is free: its line's amount goes down by its `unit`. A line's amount never goes below 0. `cap` doesn't apply.
- Returns a dict: `lines` (the final amount of each line, a list), `applied` (a list of `{"code": ..., "discount": ...}` in order, with what each coupon really took off; coupons that took off nothing are left out) and `total`.

`refunds.RefundBook(lines, priced)` handles returns for one basket; `priced` is the result of `price`.
- `refund(request, items)`: `request` is an ID, `items` a dict from line index to number of pieces. Returns the cents to pay back.
- After `k` of a line's `qty` pieces have come back in total, the line's refunds add up to exactly `amount * k // qty`, however the returns were split up.
- If a request ID has succeeded before, the call changes nothing and returns the same cents as then, whatever `items` says.
- More pieces than are left, a negative number or an unknown line index raises ValueError. Then nothing at all is recorded, and the ID can be used again. 0 pieces are fine.
- `left()` returns the number of pieces not yet returned, for each line.

The caller's lines, coupons and results are never modified, and changing them later doesn't affect a RefundBook.
