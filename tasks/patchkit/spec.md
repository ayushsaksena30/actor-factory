The `patchkit` package compares JSON-like documents (dicts with string keys, lists, str, int, float, bool, None), and applies and undoes the differences. Edits get lost and documents change behind their owners' backs. Fix it to follow these rules. Every module must keep doing what its docstrings promise. Comments in the code may be wrong.

Two values are the same only if they have the same type and content at every depth: `1`, `1.0` and `True` are three different values. The order of dict keys doesn't matter.

A change is a dict with `op`, `path` (a list of dict keys and list indexes, `[]` for the whole document) and values:
- `{"op": "set", "path", "old", "new"}`: the value at `path` changes.
- `{"op": "add", "path", "new"}` and `{"op": "del", "path", "old"}`: a dict key appears or disappears.
- `{"op": "ins", "path", "new"}` and `{"op": "rem", "path", "old"}`: a list item is inserted before the index at the end of `path`, or removed from it. Later items move.

`diff.diff(old, new)` returns the list of changes from `old` to `new`:
- Same values give no changes.
- Two dicts: first `del` for the keys only in `old`, then the changes inside the keys that are in both, then `add` for the keys only in `new`; each group sorted by key.
- Two lists: leave out the longest common start, then the longest common end of what remains. If the two middles are equally long, compare them item by item, in order. Otherwise `rem` all items of the old middle, the last one first, then `ins` all items of the new middle, the first one first.
- Anything else: `set`.

`apply.apply(doc, changes)` applies the changes in order and returns the new document. A change that doesn't fit raises `apply.Conflict`, with its position in `changes` as the attribute `index`. A change fits if its path leads somewhere, and
- for `set`, `del` and `rem`, the value there is the same as `old`;
- for `add`, the dict doesn't have the key;
- for `ins`, the index is from 0 to the length of the list.
Indexes are integers from 0; `add` and `del` work only on dicts, `ins` and `rem` only on lists.

`apply.invert(changes)` returns the changes that undo `changes`, in the order in which they have to be applied.

No function modifies what it is given. Nothing that is returned or stored shares a dict or list with anything passed in, passed out or stored elsewhere, and no dict or list appears twice within one returned document.
