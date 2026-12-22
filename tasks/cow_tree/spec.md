`cowtree.py` holds layered configuration: a root tree, and overlays that change it only within their own scope. Overlays leak their changes into their parent and their siblings, callers can change a tree through dicts it handed out, and a failed commit leaves half of its changes behind. Fix `Tree` so it follows these rules. Keep the class name and method signatures.

Data and paths:
- Values are JSON-like: dicts with string keys, lists, str, int, float, bool and None.
- A path is a non-empty tuple of string keys that leads through nested dicts. Lists are plain values: paths don't go into them.
- `Tree(data=None, validate=None)` makes a root tree from a dict (None means `{}`).
- `tree.child()` returns a new overlay on `tree`. Overlays can have overlays of their own, to any depth. `child()` doesn't copy any data: an overlay stores only its own changes, so making one is fast however large the tree is.

Views:
- Every tree has a view, which is a dict. The root's view is its data. An overlay's view is its parent's current view with the overlay's own changes applied in the order they were made. So an overlay sees later changes to its parent, except where its own changes cover them.
- `get(path)` returns the value at `path` in the view, and `to_dict()` returns the whole view. A missing path raises KeyError, and so does a path that goes into something that isn't a dict.
- `set(path, value)` puts `value` at `path`. Every key before the last must lead to a dict in the view, otherwise it raises KeyError. The value replaces whatever was there. If it is a dict, keys that the parent has under that path are hidden from this tree, including keys the parent adds later.
- `delete(path)` removes the key at `path` from the view. A missing path raises KeyError. In an overlay this is a tombstone: the key is hidden in this tree and in its overlays, but the parent keeps it. Setting the path again in the overlay gives the new value, with nothing from the parent's old value under it.
- If one of an overlay's changes is inside a dict that its parent's view no longer has, or deletes a key the parent's view no longer has, that change is skipped.

Isolation:
- Changing an overlay never changes its parent, its siblings, or their views.
- A tree shares no dicts or lists with its callers: not with `data`, not with values passed to `set`, not with anything that `get` or `to_dict` returns, and not with what `validate` is called with. Changing any of those never changes a tree. A value set at two paths gives two independent copies.

Commit:
- `overlay.commit()` makes the overlay's changes in its parent, in the order they were made, as one change. A tombstone becomes a deletion in the parent. Afterwards the overlay has no changes of its own, and its view is the same as before.
- `commit()` on the root raises RuntimeError. So does `commit()` on an overlay inside one of its own open transactions.

Validation:
- If the root has a `validate` function, it is called with a copy of the root's view after every change to the root, including a commit into it. A commit is validated once, on its final result, never after only some of its changes.
- If `validate` raises, the change is undone and the exception propagates. For a commit, that means the parent is unchanged and the overlay keeps its changes.

Transactions:
- `transaction()` is a context manager on any tree. If the block raises, the tree's changes go back to what they were before the block and the exception propagates.
- Transactions nest. An inner one that raises undoes only its own changes. One that succeeds becomes part of the outer one.
- On the root, `validate` is not called inside a transaction, only once when the outermost transaction ends. If it raises then, the whole transaction is undone and the exception propagates.
- A commit into a tree is a change to that tree, so undoing a transaction on the tree undoes the commit. The overlay doesn't get its changes back.
