import copy
import re

class PatchError(Exception):
    def __init__(self, message, index):
        super().__init__(message)
        self.index = index

def _eq(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_eq(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_eq, a, b))
    return a == b

def _key(node, seg, limit_extra=0):
    if isinstance(node, dict):
        return seg
    if isinstance(node, list):
        if limit_extra and seg == "-":
            return len(node)
        if re.fullmatch(r"0|[1-9][0-9]*", seg) and int(seg) < len(node) + limit_extra:
            return int(seg)
    raise ValueError("bad segment")

def _one(doc, op):
    kind, path = op["op"], op["path"]
    if kind not in ("add", "replace", "remove", "test"):
        raise ValueError("unknown op")
    value = copy.deepcopy(op["value"]) if kind != "remove" else None
    if path == "":
        if kind == "remove" or (kind == "test" and not _eq(doc, value)):
            raise ValueError("bad root op")
        return doc if kind == "test" else value
    if not path.startswith("/"):
        raise ValueError("bad path")
    *parents, last = [s.replace("~1", "/").replace("~0", "~") for s in path[1:].split("/")]
    node = doc
    for seg in parents:
        node = node[_key(node, seg)]
    key = _key(node, last, 1 if kind == "add" else 0)
    if kind == "add":
        node.insert(key, value) if isinstance(node, list) else node.__setitem__(key, value)
        return doc
    old = node[key]
    if kind == "replace":
        node[key] = value
    elif kind == "remove":
        del node[key]
    elif not _eq(old, value):
        raise ValueError("test failed")
    return doc

def apply_patch(doc, ops):
    doc = copy.deepcopy(doc)
    for i, op in enumerate(ops or []):
        try:
            doc = _one(doc, op)
        except (KeyError, ValueError, TypeError, AttributeError) as e:
            raise PatchError(str(e), i) from None
    return doc
