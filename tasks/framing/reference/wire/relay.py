from .frame import MAX_BODY, encode
from .reader import FrameReader

def split_message(kind, text):
    parts, size = [""], 0
    for ch in text:
        n = len(ch.encode("utf-8"))
        if size + n > MAX_BODY:
            parts.append("")
            size = 0
        parts[-1] += ch
        size += n
    return [encode(kind, p) for p in parts]

def relay(data, kinds):
    reader = FrameReader()
    reader._buffer = data
    return b"".join(f for f in reader.frames(True) if f[3] in kinds)

def wire_size(text):
    return sum(map(len, split_message(0, text)))
