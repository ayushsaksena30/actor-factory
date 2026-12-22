class PatchError(Exception):
    index: int


def apply_patch(doc, ops): ...
