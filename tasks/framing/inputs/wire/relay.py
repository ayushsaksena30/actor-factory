"""Helpers built on frames."""

from .frame import HEADER, MAX_BODY, encode
from .reader import FrameReader

OVERHEAD = HEADER.size + 1


def split_message(kind, text):
    """Frames for a text of any length.

    Each frame carries as many whole characters as fit, and joining the bodies
    gives back the text. An empty text gives one empty frame.
    """
    parts = [text[i:i + MAX_BODY] for i in range(0, len(text), MAX_BODY)]
    return [encode(kind, part) for part in parts or [""]]


def relay(data, kinds):
    """The frames in `data` whose kind is in `kinds`, joined, byte for byte as
    they were received. `data` is a complete stream. Noise is left out."""
    reader = FrameReader()
    return b"".join(encode(kind, text) for kind, text in reader.feed(data) if kind in kinds)


def wire_size(text):
    """How many bytes `split_message` produces for this text in total."""
    frames = max(1, -(-len(text) // MAX_BODY))
    return len(text) + frames * OVERHEAD
