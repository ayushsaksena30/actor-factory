from contextlib import contextmanager

def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    return [_copy(x) for x in v] if isinstance(v, list) else v

def _same(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(map(_same, a, b))
    return a == b

def _has(node, part):
    if isinstance(node, dict):
        return part in node
    return isinstance(node, list) and type(part) is int and 0 <= part < len(node)

class Store:
    def __init__(self, doc=None):
        self._doc = _copy(doc) if doc is not None else {}
        self._undo, self._redo, self._depth = [], [], 0

    def _find(self, path):
        node = self._doc
        for part in path:
            if not _has(node, part):
                raise KeyError(path)
            node = node[part]
        return node

    def get(self, path=()):
        return _copy(self._find(path))

    def set(self, path, value):
        value = _copy(value)
        with self.transaction():
            if not path:
                self._doc = value
                return
            node, last = self._find(path[:-1]), path[-1]
            if isinstance(node, list) and type(last) is int and last == len(node):
                node.append(value)
            elif isinstance(node, dict) or _has(node, last):
                node[last] = value
            else:
                raise KeyError(path)

    def delete(self, path):
        with self.transaction():
            if not path:
                raise KeyError(path)
            self._find(path)
            del self._find(path[:-1])[path[-1]]

    def _step(self, src, dst):
        if self._depth:
            raise RuntimeError("not inside a transaction")
        if not src:
            return False
        dst.append(self._doc)
        self._doc = src.pop()
        return True

    def undo(self):
        return self._step(self._undo, self._redo)

    def redo(self):
        return self._step(self._redo, self._undo)

    @contextmanager
    def transaction(self):
        before = _copy(self._doc)
        self._depth += 1
        try:
            yield self
        except BaseException:
            self._doc = before
            raise
        finally:
            self._depth -= 1
        if not self._depth and not _same(before, self._doc):
            self._undo.append(before)
            self._redo.clear()
