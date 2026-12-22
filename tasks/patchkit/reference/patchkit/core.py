def cp(v):
    if isinstance(v, dict):
        return {k: cp(x) for k, x in v.items()}
    return [cp(x) for x in v] if isinstance(v, list) else v

def same(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(map(same, a, b))
    return a == b

def diff(old, new, path=()):
    p = list(path)
    if same(old, new):
        return []
    if isinstance(old, dict) and isinstance(new, dict):
        out = [{"op": "del", "path": p + [k], "old": cp(old[k])} for k in sorted(old.keys() - new.keys())]
        for k in sorted(old.keys() & new.keys()):
            out += diff(old[k], new[k], p + [k])
        return out + [{"op": "add", "path": p + [k], "new": cp(new[k])} for k in sorted(new.keys() - old.keys())]
    if isinstance(old, list) and isinstance(new, list):
        s, m = 0, min(len(old), len(new))
        while s < m and same(old[s], new[s]):
            s += 1
        e = 0
        while e < m - s and same(old[-1 - e], new[-1 - e]):
            e += 1
        a, b = old[s:len(old) - e], new[s:len(new) - e]
        if len(a) == len(b):
            return [c for i in range(len(a)) for c in diff(a[i], b[i], p + [s + i])]
        return ([{"op": "rem", "path": p + [s + i], "old": cp(a[i])} for i in reversed(range(len(a)))]
                + [{"op": "ins", "path": p + [s + i], "new": cp(b[i])} for i in range(len(b))])
    return [{"op": "set", "path": p, "old": cp(old), "new": cp(new)}]

class Conflict(Exception):
    def __init__(self, index):
        super().__init__(f"change {index} doesn't fit")
        self.index = index

def _at(node, k):
    if isinstance(node, dict):
        return k in node
    return isinstance(node, list) and type(k) is int and 0 <= k < len(node)

def apply(doc, changes):
    root = [cp(doc)]
    for i, c in enumerate(changes):
        node, *_ = [root]
        *ps, last = [0, *c["path"]]
        for k in ps:
            if not _at(node, k):
                raise Conflict(i)
            node = node[k]
        op = c["op"]
        if not ps and op != "set":
            raise Conflict(i)
        if op == "ins":
            ok = isinstance(node, list) and type(last) is int and 0 <= last <= len(node)
        elif op == "add":
            ok = isinstance(node, dict) and last not in node
        else:
            ok = _at(node, last) and same(node[last], c["old"]) and (op != "del" or isinstance(node, dict)) and (op != "rem" or isinstance(node, list))
        if not ok:
            raise Conflict(i)
        if op == "ins":
            node.insert(last, cp(c["new"]))
        elif op in ("set", "add"):
            node[last] = cp(c["new"])
        else:
            del node[last]
    return root[0]

def invert(changes):
    names = {"add": "del", "del": "add", "ins": "rem", "rem": "ins", "set": "set"}
    out = []
    for c in reversed(changes):
        u = {"op": names[c["op"]], "path": list(c["path"])}
        if "new" in c:
            u["old"] = cp(c["new"])
        if "old" in c:
            u["new"] = cp(c["old"])
        out.append(u)
    return out

class History:
    def __init__(self, doc):
        self._docs, self._i = [cp(doc)], 0

    @property
    def current(self):
        return cp(self._docs[self._i])

    def do(self, new):
        if same(self._docs[self._i], new):
            return False
        self._docs[self._i + 1:] = [cp(new)]
        self._i += 1
        return True

    def undo(self):
        ok = self._i > 0
        self._i -= ok
        return ok

    def redo(self):
        ok = self._i < len(self._docs) - 1
        self._i += ok
        return ok

    def squash(self, n):
        if n < 1 or n > self._i:
            raise ValueError("n")
        a = self._i - n
        drop_all = same(self._docs[a], self._docs[self._i])
        del self._docs[a + 1:self._i + drop_all]
        self._i = a + (not drop_all)

    def steps(self):
        return [diff(self._docs[k], self._docs[k + 1]) for k in range(self._i)]

def touched(old, new):
    if not (isinstance(old, dict) and isinstance(new, dict)):
        return [] if same(old, new) else ["*"]
    return sorted(k for k in old.keys() | new.keys() if k not in old or k not in new or not same(old[k], new[k]))

def _leaves(v):
    if isinstance(v, (dict, list)) and v:
        return sum(_leaves(x) for x in (v.values() if isinstance(v, dict) else v))
    return 1

def written(changes):
    return sum(_leaves(c["new"]) for c in changes if "new" in c)

def describe(old, new):
    return [f"{c['op']} {'/'.join(map(str, c['path'])) or '.'}" for c in diff(old, new)]
