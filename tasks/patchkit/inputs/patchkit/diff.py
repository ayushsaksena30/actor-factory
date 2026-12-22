"""Finding differences."""


def diff(old, new, path=()):
    path = list(path)
    if old == new:
        return []
    if isinstance(old, dict) and isinstance(new, dict):
        out = []
        for key in sorted(set(old) | set(new)):
            if key not in new:
                out.append({"op": "del", "path": path + [key], "old": old[key]})
            elif key not in old:
                out.append({"op": "add", "path": path + [key], "new": new[key]})
            else:
                out += diff(old[key], new[key], path + [key])
        return out
    if isinstance(old, list) and isinstance(new, list):
        out = []
        shared = min(len(old), len(new))
        for i in range(shared):
            out += diff(old[i], new[i], path + [i])
        # indexes don't change while items are removed from the end
        out += [{"op": "rem", "path": path + [i], "old": old[i]} for i in range(shared, len(old))]
        out += [{"op": "ins", "path": path + [i], "new": new[i]} for i in range(shared, len(new))]
        return out
    return [{"op": "set", "path": path, "old": old, "new": new}]
