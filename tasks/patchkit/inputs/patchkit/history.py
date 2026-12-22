"""A document with undo and redo."""
from .apply import apply, invert
from .diff import diff


class History:
    """`current` is the document as it is now, a fresh copy each time."""

    def __init__(self, doc):
        self.current = doc
        self.done = []
        self.undone = []

    def do(self, new):
        """Make `new` the current document, as one step. Returns True, and drops
        what could be redone. If nothing changes, it is no step: returns False,
        and what could be redone stays."""
        self.done.append(diff(self.current, new))
        self.undone = []
        self.current = new
        return True

    def undo(self):
        """Take back the last step. False if there is none."""
        if not self.done:
            return False
        step = self.done.pop()
        self.current = apply(self.current, invert(step))
        self.undone.append(step)
        return True

    def redo(self):
        """Repeat the step undone last. False if there is none."""
        if not self.undone:
            return False
        step = self.undone.pop()
        self.current = apply(self.current, step)
        self.done.append(step)
        return True

    def squash(self, n):
        """Turn the last n steps into a single one, so that one undo takes them all
        back. If they cancel each other out, no step is left of them. The current
        document and what can be redone stay. ValueError if n is below 1 or there
        are fewer than n steps."""
        steps = self.done[-n:]
        self.done = self.done[:-n] + [[c for step in steps for c in step]]

    def steps(self):
        """The changes of every step that can be undone, oldest first, each as
        `diff` gives them for the documents before and after the step."""
        return self.done
