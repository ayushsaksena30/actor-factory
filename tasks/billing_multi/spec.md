Amounts in the `billing` package lose cents because `billing/money.py` uses floats. Fix `billing/money.py`:

- `parse_amount(text)` returns an `int` number of cents instead of a float number of dollars. It accepts an optional leading `-`, digits with optional `,` thousands separators, and an optional `.` with one or two decimals: `"1,234.5"` is 123450, `"-0.07"` is -7. Surrounding whitespace is ignored. A comma is only valid between groups of exactly three digits: `"1,234,567"` is fine, `"12,34"` is not.
- Anything else, including None, an empty string, `"1."`, `".5"` and `"1.234"`, raises ValueError instead of returning None.
- `split(total, n)` takes and returns integer cents. The parts add up to exactly `total`, differ by at most 1 cent, and the parts further from zero come first: `split(100, 3)` is `[34, 33, 33]` and `split(-100, 3)` is `[-34, -33, -33]`. `n` below 1 raises ValueError.

Everything else in the package must keep doing what its docstrings say.
