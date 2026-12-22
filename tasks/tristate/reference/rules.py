def _split(s):
    return s.split("/") if s else []

def _matches(pat, segs):
    if pat and pat[-1] == "**":
        pat = pat[:-1]
        segs = segs[:len(pat)] if len(segs) >= len(pat) else None
    return segs is not None and len(pat) == len(segs) and all(p in ("*", s) for p, s in zip(pat, segs))

def _rank(pat):
    return [{"*": 1, "**": 3}.get(p, 0) for p in pat] + [2]     # lower is more specific

def _winner(layer, segs):
    found = []
    for rule in layer:
        pat = _split(rule["path"])
        if "allow" in rule and _matches(pat, segs):
            found.append((_rank(pat), [False, True, None].index(rule["allow"]), not rule.get("final", False), rule["allow"]))
    return min(found, key=lambda f: f[:3]) if found else None

def decide(layers, path):
    for layer in layers:
        for rule in layer:
            if "**" in _split(rule["path"])[:-1]:
                raise ValueError(rule["path"])
    wins = [w for w in (_winner(layer, _split(path)) for layer in layers) if w]
    for w in reversed(wins):
        if not w[2]:
            return w[3]
    return next((w[3] for w in wins if w[3] is not None), None)

def visible(layers, paths, default=False):
    def ok(path):
        d = decide(layers, path)
        segs = _split(path)
        return (d is True or (d is None and default)) and all(
            decide(layers, "/".join(segs[:i])) is not False for i in range(len(segs)))
    return [p for p in paths if ok(p)]
