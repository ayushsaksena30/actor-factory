import re

_AMOUNT = re.compile(r"(-?)([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.([0-9]{1,2}))?")

def parse_amount(text):
    m = _AMOUNT.fullmatch(text.strip()) if isinstance(text, str) else None
    if not m:
        raise ValueError(f"not an amount: {text!r}")
    cents = int(m[2].replace(",", "")) * 100 + int((m[3] or "").ljust(2, "0"))
    return -cents if m[1] else cents

def split(total, n):
    if n < 1:
        raise ValueError("n must be at least 1")
    q, r = divmod(abs(total), n)
    sign = -1 if total < 0 else 1
    return [sign * (q + (i < r)) for i in range(n)]
