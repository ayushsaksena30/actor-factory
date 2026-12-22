Create `docpatch.py` with `apply_patch(doc, ops)` and the exception `PatchError(Exception)`.

`doc` is JSON-like data (dict, list, str, int, float, bool, None). `ops` is a list of dicts applied in order, each with `op` and `path`, and `value` for add, replace and test. Return the patched document.

Paths:
- `""` is the whole document. Otherwise a path starts with `/` and its segments are separated by `/`, so `/` alone is the key `""`.
- In a segment, `~1` means `/` and `~0` means `~`. `~01` means the two characters `~1`.
- For a list, a segment is an index written in ASCII digits without leading zeros (`0` itself is fine). Negative indexes are invalid.

Operations:
- `add`: on a dict, set the key, whether or not it exists. On a list, insert before that index; an index equal to the length, or the segment `-`, appends. With path `""`, replace the whole document.
- `replace`: like assignment, but the target must already exist. `-` is invalid here.
- `remove`: the target must exist. Removing `""` is invalid.
- `test`: fails unless the target exists and equals `value`. Equality follows JSON: `1` equals `1.0`, but `true` never equals `1` and `false` never equals `0`, at any depth.

Errors and safety:
- Anything invalid (unknown op, bad path, missing parent or target, missing `value`, going into a string or number, failed test) raises `PatchError`. Its `index` attribute is the position of the failing op in `ops`.
- Never modify `doc` or `ops`, even on failure. The result shares no lists or dicts with them.
- `ops` that is `None` or empty returns a copy of `doc`.
