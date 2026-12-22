`store.py` holds a JSON-like document (dicts with string keys, lists, str, int, float, bool, None) with undo and redo. Users see values change that nobody edited, and undo sometimes restores the wrong thing. Fix `Store` so it follows these rules. Keep the class name and method signatures.

A path is a tuple of dict keys and list indexes (0 or higher). `()` is the whole document.

Isolation:
- The store shares no dicts or lists with its callers: not with the initial document, not with values passed to `set`, not with anything returned by `get`.
- Every position in the document is independent. If the same dict or list object appears at several places in the data a caller passes in, changing one place in the store must not change the others. The same holds for what `get` returns: no dict or list object appears in it twice.

Methods:
- `get(path=())` returns the value at `path`. A missing path raises KeyError, also for list indexes and for going into a scalar.
- `set(path, value)` replaces an existing value, adds a new key to a dict, or appends to a list if the index equals its length. Anything else raises KeyError. `set((), value)` replaces the document.
- `delete(path)` removes a dict key or list item. A missing path or `()` raises KeyError.
- `undo()` and `redo()` step back and forth through changes and return True, or False if there is nothing to undo or redo.
- `transaction()` is a context manager. All changes inside it are one undo step. If the block raises, the document goes back to what it was before the block and the exception propagates. Transactions can be nested: an inner one that raises rolls back only its own changes, and one that succeeds becomes part of the outer one. Calling `undo` or `redo` inside a transaction raises RuntimeError.

History:
- A change after an undo discards what could have been redone.
- A call or outermost transaction that leaves the document exactly as it was is not a change: it adds no undo step and keeps what can be redone. So does a call that raises. `1`, `1.0` and `True` are three different values here, at any depth, but the order of dict keys doesn't matter.
