from .frame import MAX_BODY, START, checksum

class FrameReader:
    def __init__(self):
        self._buffer = b""
        self.skipped = 0

    def feed(self, data):
        self._buffer += data
        return [_message(f) for f in self.frames(False)]

    def close(self):
        return [_message(f) for f in self.frames(True)]

    def frames(self, final):
        buf, pos, out = self._buffer, 0, []
        while pos < len(buf):
            if buf[pos] == START:
                size = int.from_bytes(buf[pos + 1:pos + 3], "big")
                known = len(buf) - pos >= 3
                if not known or 1 <= size <= MAX_BODY + 1:
                    end = pos + 3 + size + 1
                    if not known or end > len(buf):
                        if not final:
                            break
                    elif checksum(buf[pos + 1:end]) == 0:
                        out.append(buf[pos:end])
                        pos = end
                        continue
            pos += 1
            self.skipped += 1
        self._buffer = buf[pos:]
        return out

def _message(frame):
    try:
        return frame[3], frame[4:-1].decode("utf-8")
    except UnicodeDecodeError:
        return frame[3], None
