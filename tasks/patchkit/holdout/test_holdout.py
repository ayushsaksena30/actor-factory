REF = {}
exec('def cp(v):\n    if isinstance(v, dict):\n        return {k: cp(x) for k, x in v.items()}\n    return [cp(x) for x in v] if isinstance(v, list) else v\n\ndef same(a, b):\n    if type(a) is not type(b):\n        return False\n    if isinstance(a, dict):\n        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)\n    if isinstance(a, list):\n        return len(a) == len(b) and all(map(same, a, b))\n    return a == b\n\ndef diff(old, new, path=()):\n    p = list(path)\n    if same(old, new):\n        return []\n    if isinstance(old, dict) and isinstance(new, dict):\n        out = [{"op": "del", "path": p + [k], "old": cp(old[k])} for k in sorted(old.keys() - new.keys())]\n        for k in sorted(old.keys() & new.keys()):\n            out += diff(old[k], new[k], p + [k])\n        return out + [{"op": "add", "path": p + [k], "new": cp(new[k])} for k in sorted(new.keys() - old.keys())]\n    if isinstance(old, list) and isinstance(new, list):\n        s, m = 0, min(len(old), len(new))\n        while s < m and same(old[s], new[s]):\n            s += 1\n        e = 0\n        while e < m - s and same(old[-1 - e], new[-1 - e]):\n            e += 1\n        a, b = old[s:len(old) - e], new[s:len(new) - e]\n        if len(a) == len(b):\n            return [c for i in range(len(a)) for c in diff(a[i], b[i], p + [s + i])]\n        return ([{"op": "rem", "path": p + [s + i], "old": cp(a[i])} for i in reversed(range(len(a)))]\n                + [{"op": "ins", "path": p + [s + i], "new": cp(b[i])} for i in range(len(b))])\n    return [{"op": "set", "path": p, "old": cp(old), "new": cp(new)}]\n\nclass Conflict(Exception):\n    def __init__(self, index):\n        super().__init__(f"change {index} doesn\'t fit")\n        self.index = index\n\ndef _at(node, k):\n    if isinstance(node, dict):\n        return k in node\n    return isinstance(node, list) and type(k) is int and 0 <= k < len(node)\n\ndef apply(doc, changes):\n    root = [cp(doc)]\n    for i, c in enumerate(changes):\n        node, *_ = [root]\n        *ps, last = [0, *c["path"]]\n        for k in ps:\n            if not _at(node, k):\n                raise Conflict(i)\n            node = node[k]\n        op = c["op"]\n        if not ps and op != "set":\n            raise Conflict(i)\n        if op == "ins":\n            ok = isinstance(node, list) and type(last) is int and 0 <= last <= len(node)\n        elif op == "add":\n            ok = isinstance(node, dict) and last not in node\n        else:\n            ok = _at(node, last) and same(node[last], c["old"]) and (op != "del" or isinstance(node, dict)) and (op != "rem" or isinstance(node, list))\n        if not ok:\n            raise Conflict(i)\n        if op == "ins":\n            node.insert(last, cp(c["new"]))\n        elif op in ("set", "add"):\n            node[last] = cp(c["new"])\n        else:\n            del node[last]\n    return root[0]\n\ndef invert(changes):\n    names = {"add": "del", "del": "add", "ins": "rem", "rem": "ins", "set": "set"}\n    out = []\n    for c in reversed(changes):\n        u = {"op": names[c["op"]], "path": list(c["path"])}\n        if "new" in c:\n            u["old"] = cp(c["new"])\n        if "old" in c:\n            u["new"] = cp(c["old"])\n        out.append(u)\n    return out\n\nclass History:\n    def __init__(self, doc):\n        self._docs, self._i = [cp(doc)], 0\n\n    @property\n    def current(self):\n        return cp(self._docs[self._i])\n\n    def do(self, new):\n        if same(self._docs[self._i], new):\n            return False\n        self._docs[self._i + 1:] = [cp(new)]\n        self._i += 1\n        return True\n\n    def undo(self):\n        ok = self._i > 0\n        self._i -= ok\n        return ok\n\n    def redo(self):\n        ok = self._i < len(self._docs) - 1\n        self._i += ok\n        return ok\n\n    def squash(self, n):\n        if n < 1 or n > self._i:\n            raise ValueError("n")\n        a = self._i - n\n        drop_all = same(self._docs[a], self._docs[self._i])\n        del self._docs[a + 1:self._i + drop_all]\n        self._i = a + (not drop_all)\n\n    def steps(self):\n        return [diff(self._docs[k], self._docs[k + 1]) for k in range(self._i)]\n\ndef touched(old, new):\n    if not (isinstance(old, dict) and isinstance(new, dict)):\n        return [] if same(old, new) else ["*"]\n    return sorted(k for k in old.keys() | new.keys() if k not in old or k not in new or not same(old[k], new[k]))\n\ndef _leaves(v):\n    if isinstance(v, (dict, list)) and v:\n        return sum(_leaves(x) for x in (v.values() if isinstance(v, dict) else v))\n    return 1\n\ndef written(changes):\n    return sum(_leaves(c["new"]) for c in changes if "new" in c)\n\ndef describe(old, new):\n    return [f"{c[\'op\']} {\'/\'.join(map(str, c[\'path\'])) or \'.\'}" for c in diff(old, new)]\n', REF)
import copy, random
import pytest
from patchkit.apply import Conflict, apply, invert
from patchkit.diff import diff
from patchkit.history import History
from patchkit.summary import describe, touched, written

def eq(a, b):
    return REF["same"](a, b)

def nodes(v):
    if isinstance(v, (dict, list)):
        yield id(v)
        for x in (v.values() if isinstance(v, dict) else v):
            yield from nodes(x)

def separate(*vs):
    ids = [i for v in vs for i in nodes(v)]
    return len(ids) == len(set(ids))

def test_diff_examples():
    assert eq(diff({"b": 1, "a": 1, "z": 0}, {"c": 2, "a": True, "0": None}), [
        {"op": "del", "path": ["b"], "old": 1}, {"op": "del", "path": ["z"], "old": 0}, {"op": "set", "path": ["a"], "old": 1, "new": True},
        {"op": "add", "path": ["0"], "new": None}, {"op": "add", "path": ["c"], "new": 2}])
    assert eq(diff([1, 2, 3, 4], [1, 9, 4]), [{"op": "rem", "path": [2], "old": 3}, {"op": "rem", "path": [1], "old": 2}, {"op": "ins", "path": [1], "new": 9}])
    assert eq(diff([1, [2], 3], [1, [5], 3]), [{"op": "set", "path": [1, 0], "old": 2, "new": 5}])
    assert eq(diff([1, 1], [1, 1, 1]), [{"op": "ins", "path": [2], "new": 1}])
    assert eq(diff({}, []), [{"op": "set", "path": [], "old": {}, "new": []}]) and diff({"a": 1, "b": 2}, {"b": 2, "a": 1}) == [] and len(diff([1], [1.0])) == 1

@pytest.mark.parametrize("doc, change", [
    ({"a": 1}, {"op": "set", "path": ["a"], "old": True, "new": 2}), ({"a": 1}, {"op": "set", "path": ["b"], "old": None, "new": 2}),
    ({"a": 1}, {"op": "add", "path": ["a"], "new": 2}), ([1], {"op": "add", "path": [0], "new": 2}), ([1], {"op": "del", "path": [0], "old": 1}),
    ({"a": 1}, {"op": "rem", "path": ["a"], "old": 1}), ({"a": 1}, {"op": "ins", "path": ["a"], "new": 1}), ([1], {"op": "ins", "path": [2], "new": 1}),
    ([1], {"op": "ins", "path": [-1], "new": 1}), ([1], {"op": "rem", "path": [-1], "old": 1}), ([1], {"op": "set", "path": [-1], "old": 1, "new": 2}),
    ({"a": "xy"}, {"op": "set", "path": ["a", 0], "old": "x", "new": 2}), ({"a": 1}, {"op": "del", "path": ["a"], "old": 1.0}),
    ([1], {"op": "rem", "path": [0], "old": 2}), ([[1]], {"op": "set", "path": [-1, 0], "old": 1, "new": 2}), (1, {"op": "set", "path": [], "old": 2, "new": 3}),
    ({"a": None}, {"op": "add", "path": ["a", "b"], "new": 1}),
])
def test_conflicts(doc, change):
    ok = {"op": "set", "path": [], "old": copy.deepcopy(doc), "new": copy.deepcopy(doc)}
    before = copy.deepcopy(doc)
    with pytest.raises(Conflict) as e:
        apply(doc, [ok, change])
    assert e.value.index == 1 and eq(doc, before)

def test_nothing_is_shared():
    s = [1]
    old, new = {"a": s, "b": s, "k": [s, s]}, {"a": s, "c": [s, s], "k": [s]}
    d = diff(old, new)
    out, inv = apply(old, d), invert(d)
    assert eq(out, new) and separate(d, inv, out) and separate(old["a"], d, out)
    back = apply(out, inv)
    assert eq(back, old) and separate(back, inv, d, out)

def test_history_isolation_and_flow():
    s = [1]
    doc = {"a": s, "b": s}
    h = History(doc)
    s.append(2)
    assert eq(h.current, {"a": [1], "b": [1]}) and separate(h.current, h.current)
    h.current["a"].append(5)
    n = {"a": [1, 3], "b": [1]}
    assert h.do(n) is True
    n["a"].append(4)
    h.steps()[0].clear()
    assert eq(h.current, {"a": [1, 3], "b": [1]}) and len(h.steps()[0]) == 1
    assert h.undo() is True and h.undo() is False and h.do({"b": [1], "a": [1]}) is False and h.redo() is True and h.redo() is False
    assert h.undo() and h.do({"a": [True], "b": [1]}) is True and h.redo() is False

def test_squash():
    h = History({"a": 1})
    for n in (0, 1, -1):
        with pytest.raises(ValueError): h.squash(n)
    h.do({"a": 2}); h.do({"a": 3}); h.do({"a": 2}); h.do({"a": 9}); h.undo()
    h.squash(2)
    assert len(h.steps()) == 1 and h.current == {"a": 2} and h.redo() and h.current == {"a": 9} and h.undo()
    h.do({"a": 4}); h.squash(2)
    assert eq(h.steps(), [[{"op": "set", "path": ["a"], "old": 1, "new": 4}]]) and h.undo() and h.current == {"a": 1} and not h.undo()

def test_summary():
    assert touched({"a": 1, "b": None, "c": [1]}, {"a": True, "c": [1], "d": None}) == ["a", "b", "d"]
    assert touched([1], [1]) == [] and touched([1], {"a": 1}) == ["*"] and touched(1, True) == ["*"] and touched({}, {}) == []
    assert written([{"op": "add", "path": ["a"], "new": {"x": [1, [], {}], "y": None}}, {"op": "del", "path": ["b"], "old": 1}, {"op": "ins", "path": [0], "new": "abc"}]) == 5
    assert describe({"a": [1]}, {"a": [1, 2]}) == ["ins a/1"] and describe(1, 2) == ["set ."] and describe({"a": {"b": 1}}, {"a": {}}) == ["del a/b"]

def _doc(r, d=0):
    k = r.random()
    if d > 3 or k < .35: return r.choice([0, 1, True, False, 1.0, None, "", "x", 2])
    if k < .7: return {r.choice("abcd"): _doc(r, d + 1) for _ in range(r.randint(0, 3))}
    return [_doc(r, d + 1) for _ in range(r.randint(0, 4))]

def _edit(r, v):
    if isinstance(v, dict) and v and r.random() < .85:
        k = r.choice(sorted(v)); return {**v, k: _edit(r, v[k])}
    if isinstance(v, list) and r.random() < .85:
        w = list(v); i = r.randint(0, len(w))
        if r.random() < .4 or not w: w.insert(i, _doc(r, 2))
        elif r.random() < .5: del w[min(i, len(w) - 1)]
        else: i = min(i, len(w) - 1); w[i] = _edit(r, w[i])
        return w
    return _doc(r, 1)

def test_random_documents():
    r = random.Random(7)
    for _ in range(1500):
        a = _doc(r); b = _edit(r, a) if r.random() < .8 else _doc(r)
        keep = copy.deepcopy((a, b))
        d = diff(a, b)
        assert eq(d, REF["diff"](a, b)), (a, b)
        assert eq(apply(a, d), b) and eq(apply(b, invert(d)), a) and eq(invert(d), REF["invert"](d))
        assert touched(a, b) == REF["touched"](a, b) and written(d) == REF["written"](d) and describe(a, b) == REF["describe"](a, b)
        assert eq(list(keep), [a, b])

def test_random_histories():
    r = random.Random(8)
    for _ in range(200):
        a = _doc(r); x, y = History(a), REF["History"](a); old = [a]
        for _ in range(25):
            k = r.random()
            if k < .5:
                n = r.choice(old) if r.random() < .4 else _edit(r, r.choice(old)); old.append(n)
                got = x.do(n), y.do(n)
            elif k < .7: got = x.undo(), y.undo()
            elif k < .85: got = x.redo(), y.redo()
            else:
                n, got = r.randint(0, 4), []
                for h in (x, y):
                    try: got.append(h.squash(n))
                    except ValueError: got.append("error")
            assert got[0] == got[1] and eq(x.current, y.current) and eq(x.steps(), y.steps())
