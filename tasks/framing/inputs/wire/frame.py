"""Building frames."""

import struct

START = 0x02
MAX_BODY = 1000
HEADER = struct.Struct("<BHB")          # start, length, kind


def checksum(data):
    value = 0
    for byte in data:
        value ^= byte
    return value


def encode(kind, text):
    """One frame for a message."""
    if len(text) > MAX_BODY:
        raise ValueError("body too long")
    body = text.encode("utf-8")
    return HEADER.pack(START, len(text), kind) + body + bytes([checksum(body)])
