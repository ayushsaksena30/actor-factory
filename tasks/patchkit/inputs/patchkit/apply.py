"""Applying and undoing changes."""
import copy


class Conflict(Exception):
    def __init__(self, index):
        super().__init__(f"change {index} doesn't fit")
        self.index = index


def apply(doc, changes):
    doc = copy.copy(doc)
    for index, change in enumerate(changes):
        *parents, last = change["path"]
        node = doc
        try:
            for part in parents:
                node = node[part]
            if change["op"] in ("set", "add"):
                node[last] = change["new"]
            elif change["op"] == "ins":
                node.insert(last, change["new"])
            else:
                del node[last]
        except (KeyError, IndexError):
            raise Conflict(index)
    return doc


def invert(changes):
    names = {"add": "del", "del": "add", "ins": "rem", "rem": "ins", "set": "set"}
    out = []
    for change in changes:
        undo = {"op": names[change["op"]], "path": change["path"]}
        if "new" in change:
            undo["old"] = change["new"]
        if "old" in change:
            undo["new"] = change["old"]
        out.append(undo)
    return out
