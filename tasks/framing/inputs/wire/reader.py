"""Reading frames from a stream."""

from .frame import HEADER, START, checksum


class FrameReader:
    def __init__(self):
        self._buffer = b""
        self.skipped = 0

    def feed(self, data):
        """Add received bytes and return the messages that are complete."""
        self._buffer += data
        messages = []
        while len(self._buffer) >= HEADER.size:
            start, length, kind = HEADER.unpack_from(self._buffer)
            if start != START:
                self._buffer = self._buffer[1:]
                self.skipped += 1
                continue
            end = HEADER.size + length + 1
            if len(self._buffer) < end:
                break
            body = self._buffer[HEADER.size:end - 1]
            if checksum(body) == self._buffer[end - 1]:
                messages.append((kind, body.decode("utf-8", "replace")))
            else:
                self.skipped += end
            self._buffer = self._buffer[end:]
        return messages

    def close(self):
        """End of the stream."""
        self.skipped += len(self._buffer)
        self._buffer = b""
        return []
