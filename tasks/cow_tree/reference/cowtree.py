"""Layered configuration: a root tree and copy-on-write overlays."""

import copy
from contextlib import contextmanager

_SET, _DEL = "set", "del"


def _check_path(path):
    if not isinstance(path, tuple) or not path or not all(isinstance(k, str) for k in path):
        raise KeyError(path)


def _lookup(view, path):
    node = view
    for key in path:
        if not isinstance(node, dict) or key not in node:
            raise KeyError(path)
        node = node[key]
    return node


def _apply(view, op):
    """Apply one change to a view; skip it if its dict or key is gone."""
    kind, path, value = op
    node = view
    for key in path[:-1]:
        node = node.get(key)
        if not isinstance(node, dict):
            return
    if kind == _SET:
        node[path[-1]] = copy.deepcopy(value)
    else:
        node.pop(path[-1], None)


def _record(ops, op):
    """Add `op`, dropping earlier changes at or under its path (it replaces them)."""
    path = op[1]
    return [o for o in ops if o[1][:len(path)] != path] + [op]


class Tree:
    def __init__(self, data=None, validate=None, *, _parent=None):
        self._parent = _parent
        self._base = copy.deepcopy(data) if data is not None else {}
        self._validate = validate
        self._ops = []  # (kind, path, value); the value is never handed out
        self._saved = []  # one copy of _ops per open transaction

    def child(self):
        return Tree(_parent=self)

    def _view(self):
        view = self._parent._view() if self._parent is not None else copy.deepcopy(self._base)
        for op in self._ops:
            _apply(view, op)
        return view

    def get(self, path):
        _check_path(path)
        return _lookup(self._view(), path)

    def to_dict(self):
        return self._view()

    def set(self, path, value):
        _check_path(path)
        if not isinstance(_lookup(self._view(), path[:-1]), dict):
            raise KeyError(path)
        self._change([(_SET, path, copy.deepcopy(value))])

    def delete(self, path):
        _check_path(path)
        _lookup(self._view(), path)
        self._change([(_DEL, path, None)])

    def _change(self, ops):
        before = list(self._ops)
        for op in ops:
            self._ops = _record(self._ops, op)
        try:
            self._check()
        except BaseException:
            self._ops = before
            raise

    def _check(self):
        if self._validate is not None and not self._saved:
            self._validate(self._view())

    def commit(self):
        if self._parent is None:
            raise RuntimeError("the root has no parent to commit into")
        if self._saved:
            raise RuntimeError("commit inside an open transaction")
        self._parent._change(self._ops)
        self._ops = []

    @contextmanager
    def transaction(self):
        self._saved.append(list(self._ops))
        try:
            yield self
        except BaseException:
            self._ops = self._saved.pop()
            raise
        before = self._saved.pop()
        if not self._saved:
            try:
                self._check()
            except BaseException:
                self._ops = before
                raise
