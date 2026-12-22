def merge_intervals(intervals):
    inf = float("inf")
    items = []
    for it in intervals or []:
        if it is None:
            continue
        a, b = it
        if a is not None and b is not None and a > b:
            a, b = b, a
        items.append((-inf if a is None else a, inf if b is None else b))
    out = []
    for a, b in sorted(items):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(None if a == -inf else a, None if b == inf else b) for a, b in out]
