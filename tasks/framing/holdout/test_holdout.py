import pytest
from wire.frame import encode
from wire.reader import FrameReader
from wire.relay import relay, split_message, wire_size

def fr(kind, body):
    """Independent encoder."""
    if isinstance(body, str):
        body = body.encode()
    core = (len(body) + 1).to_bytes(2, "big") + bytes([kind]) + body
    x = 0
    for b in core:
        x ^= b
    return b"\x02" + core + bytes([x])

def read(data, close=True):
    r = FrameReader()
    out = r.feed(data)
    return out + (r.close() if close else []), r.skipped

@pytest.mark.parametrize("kind, text", [(1, "hi"), (0, ""), (255, "é日本😀"), (2, "x" * 1000), (7, "\x02\x02"), (3, "é" * 500)])
def test_encode(kind, text):
    assert encode(kind, text) == fr(kind, text) and read(encode(kind, text)) == ([(kind, text)], 0)

def test_known_bytes():
    assert encode(1, "A") == b"\x02\x00\x02\x01A\x42"

@pytest.mark.parametrize("kind, text", [(256, ""), (-1, ""), (1, "x" * 1001), (1, "é" * 501)])
def test_encode_errors(kind, text):
    with pytest.raises(ValueError):
        encode(kind, text)

def test_byte_by_byte():
    data = b"zz" + fr(1, "é\x02") + b"\x02" + fr(2, "") + fr(3, "x" * 300)
    r = FrameReader()
    out = [m for b in data for m in r.feed(bytes([b]))]
    assert out + r.close() == [(1, "é\x02"), (2, ""), (3, "x" * 300)] and r.skipped == 3

def test_short_frame_is_returned_at_once():
    r = FrameReader()
    assert r.feed(fr(9, "")) == [(9, "")]

def test_noise_before_and_between():
    assert read(b"ab" + fr(1, "x") + b"cde" + fr(2, "y")) == ([(1, "x"), (2, "y")], 5)

def test_frame_inside_a_broken_frame():
    inner = fr(5, "inner")
    core = (len(inner) + 1).to_bytes(2, "big") + b"\x01" + inner
    bad = b"\x02" + core + b"\xff"
    assert read(bad) == ([(5, "inner")], len(bad) - len(inner))

def test_bad_checksum_drops_one_byte_at_a_time():
    f = bytearray(fr(1, "abc")); f[-1] ^= 1
    assert read(bytes(f) + fr(2, "ok")) == ([(2, "ok")], len(f))

def test_corrupt_length_byte_is_covered_by_the_checksum():
    assert read(b"\x02\x00\x02\x01A" + bytes([0x01 ^ 0x41]))[0] == []

@pytest.mark.parametrize("length", [b"\x00\x00", b"\x03\xea", b"\xff\xff"])
def test_impossible_length_is_dropped_without_waiting(length):
    r = FrameReader()
    assert r.feed(b"\x02" + length) == [] and r.skipped == 3
    assert r.feed(fr(1, "a")) == [(1, "a")]

def test_longest_length_is_possible():
    r = FrameReader()
    r.feed(b"\x02\x03\xe9")
    assert r.skipped == 0

def test_false_start_then_real_frame_needs_close():
    data = b"\x02\x01\x00" + fr(4, "real")
    r = FrameReader()
    assert r.feed(data) == [] and r.skipped == 0
    assert r.close() == [(4, "real")] and r.skipped == 3
    assert r.feed(fr(1, "next")) == [(1, "next")] and r.skipped == 3

def test_close_on_partial_and_empty():
    r = FrameReader()
    assert r.close() == [] and r.feed(fr(1, "abc")[:-1]) == [] and r.close() == [] and r.skipped == 7
    assert r.feed(b"\x02") == [] and r.close() == [] and r.skipped == 8

def test_invalid_utf8_is_a_frame():
    assert read(fr(1, b"\xff\xfe") + fr(2, "b")) == ([(1, None), (2, "b")], 0)

def test_relay_is_byte_exact():
    bad = fr(1, b"\xff\xfe")
    assert relay(b"no" + bad + fr(2, "drop") + fr(1, "é") + b"\x02", {1}) == bad + fr(1, "é")
    assert relay(b"\x02\x01\x00" + fr(1, "late"), [1]) == fr(1, "late")
    assert relay(b"", {1}) == b""

@pytest.mark.parametrize("text", ["", "abc", "x" * 1000, "x" * 1001, "é" * 501, "a" + "é" * 1000, "日" * 334, "😀" * 251, "x" * 999 + "😀"])
def test_split_and_size(text):
    frames = split_message(6, text)
    bodies = [f[4:-1].decode() for f in frames]
    assert frames == [fr(6, b) for b in bodies] and "".join(bodies) == text
    for a, b in zip(bodies, bodies[1:]):
        assert len((a + b[0]).encode()) > 1000 >= len(a.encode())
    assert wire_size(text) == sum(map(len, frames)) and (text or len(frames) == 1)
