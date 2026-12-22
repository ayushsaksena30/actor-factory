import struct

START = 0x02
MAX_BODY = 1000
HEADER = struct.Struct(">BHB")

def checksum(data):
    value = 0
    for byte in data:
        value ^= byte
    return value

def encode(kind, text):
    return encode_bytes(kind, text.encode("utf-8"))

def encode_bytes(kind, body):
    if not 0 <= kind <= 255 or len(body) > MAX_BODY:
        raise ValueError("bad kind or body too long")
    frame = HEADER.pack(START, len(body) + 1, kind) + body
    return frame + bytes([checksum(frame[1:])])
