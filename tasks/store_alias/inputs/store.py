"""A small document store with undo and redo."""

from contextlib import contextmanager


class Store:
    def __init__(self, doc=None):
        self._doc = doc if doc is not None else {}
        self._undo = []
        self._redo = []
        self._depth = 0

    def _parent(self, path):
        node = self._doc
        for part in path[:-1]:
            node = node[part]
        return node

    def _save(self):
        if self._depth == 0:
            self._undo.append(self._copy(self._doc))
            self._redo.clear()

    @staticmethod
    def _copy(value):
        return dict(value) if isinstance(value, dict) else list(value) if isinstance(value, list) else value

    def get(self, path=()):
        node = self._doc
        for part in path:
            node = node[part]
        return self._copy(node)

    def set(self, path, value):
        self._save()
        if not path:
            self._doc = value
            return
        parent = self._parent(path)
        if isinstance(parent, list) and path[-1] == len(parent):
            parent.append(value)
        else:
            parent[path[-1]] = value

    def delete(self, path):
        self._save()
        del self._parent(path)[path[-1]]

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(self._doc)
        self._doc = self._undo.pop()
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(self._doc)
        self._doc = self._redo.pop()
        return True

    @contextmanager
    def transaction(self):
        self._save()
        self._depth += 1
        try:
            yield self
        except Exception:
            self._doc = self._undo.pop()
            raise
        finally:
            self._depth -= 1
