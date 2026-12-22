The `wire` package sends text messages as binary frames. Peers that follow the protocol below reject our frames, and our reader loses messages after line noise. Fix the package so that every module follows the protocol. What the docstrings in `relay.py` promise must hold too.

A frame is, in order:
- the byte 0x02
- the length: 2 bytes, big-endian. It counts the kind byte and the body, in bytes, and nothing else.
- the kind: 1 byte, 0 to 255
- the body: the text as UTF-8, 0 to 1000 bytes
- the checksum: 1 byte, the XOR of both length bytes, the kind and every body byte

`frame.encode(kind, text)` returns one frame. It raises ValueError if the kind is out of range or the body is over 1000 bytes.

`reader.FrameReader` reads a stream that arrives in pieces of any size:
- `feed(data)` returns a list of `(kind, text)` for the frames that are now complete, in order.
- Bytes that aren't part of a frame are dropped, and `skipped` counts all bytes dropped so far.
- If a 0x02 turns out not to start a valid frame, only that one byte is dropped, and reading goes on with the byte right after it: a real frame may start inside the broken one.
- A length that no valid frame can have is noticed as soon as both length bytes are there, without waiting for more data.
- A frame with a correct checksum whose body isn't valid UTF-8 is a frame: it is returned as `(kind, None)`, and its bytes are not counted as skipped.
- `close()` says that no more data will come. An unfinished frame then counts as broken, by the same rule as above. It returns the frames found that way, like `feed`. Afterwards the reader is empty and can be used for a new stream; `skipped` keeps counting.
