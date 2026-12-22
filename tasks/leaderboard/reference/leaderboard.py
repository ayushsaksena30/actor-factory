def leaderboard(entries, top=None, lower_is_better=False):
    if top is not None and top < 0:
        raise ValueError("top must not be negative")
    pick = min if lower_is_better else max
    best = {}
    for name, score in entries:
        old = best.get(name)
        best[name] = old if score is None else score if old is None else pick(old, score)
    alpha = lambda n: (n.casefold(), n)
    done = [(n, s) for n, s in best.items() if s is not None]
    done.sort(key=lambda p: (p[1] if lower_is_better else -p[1], alpha(p[0])))
    out = []
    for i, (n, s) in enumerate(done, 1):
        rank = out[-1][0] if out and out[-1][2] == s else i
        out.append((rank, n, s))
    if top is not None:
        return [r for r in out if r[0] <= top]
    return out + [(None, n, None) for n in sorted((n for n, s in best.items() if s is None), key=alpha)]
