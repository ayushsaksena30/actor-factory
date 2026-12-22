"""Layered configuration: a root tree and copy-on-write overlays."""

from contextlib import contextmanager


class Tree:
    def __init__(self, data=None, validate=None, *, _parent=None):
        self._parent = _parent
        self._data = data if data is not None else {}
        self._validate = validate

    def child(self):
        return Tree(dict(self._data), _parent=self)

    def _node(self, path):
        node = self._data
        for key in path:
            node = node[key]
        return node

    def get(self, path):
        return self._node(path)

    def to_dict(self):
        return self._data

    def set(self, path, value):
        self._node(path[:-1])[path[-1]] = value
        if self._validate is not None:
            self._validate(self._data)

    def delete(self, path):
        del self._node(path[:-1])[path[-1]]
        if self._validate is not None:
            self._validate(self._data)

    def commit(self):
        if self._parent is None:
            raise RuntimeError("the root has no parent to commit into")
        for key, value in self._data.items():
            self._parent.set((key,), value)
        for key in list(self._parent._data):
            if key not in self._data:
                self._parent.delete((key,))

    @contextmanager
    def transaction(self):
        saved = dict(self._data)
        try:
            yield self
        except BaseException:
            self._data = saved
            raise
