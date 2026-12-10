"""Minimal protobuf helpers used by the Craftland client.

Only the wire format needed by the captured Craftland flow is implemented:
varints, zig-zag varints, length-delimited fields and fixed32.  The original
capture file is never touched; bytes are copied in ``template.py``.
"""
from __future__ import annotations


def uleb(value: int) -> bytes:
    """Unsigned LEB128."""
    if value < 0:
        raise ValueError("uleb requires a non-negative value")
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value & 0x7F)
    return bytes(out)


def zig(value: int) -> bytes:
    """Signed integer as a zig-zag LEB128."""
    return uleb(((int(value) << 1) ^ (int(value) >> 63)) & 0xFFFFFFFFFFFFFFFF)


def sstring(value) -> bytes:
    """Length-delimited string with a zig-zag encoded length.

    This is the encoding used by the captured match-start and 448 payloads
    (the length is doubled, exactly like the BR-rank code in the engine).
    """
    raw = value.encode("utf-8") if isinstance(value, str) else bytes(value)
    return uleb(len(raw) << 1) + raw


def field_varint(field: int, value: int) -> bytes:
    return uleb((field << 3) | 0) + uleb(int(value))


def field_bytes(field: int, value: bytes) -> bytes:
    raw = bytes(value)
    return uleb((field << 3) | 2) + uleb(len(raw)) + raw


def field_fixed32(field: int, raw: bytes) -> bytes:
    if len(raw) != 4:
        raise ValueError("fixed32 needs exactly four bytes")
    return uleb((field << 3) | 5) + raw


def read_varint(buf: bytes, pos: int = 0):
    value = 0
    shift = 0
    start = pos
    while True:
        if pos >= len(buf):
            raise ValueError("truncated varint")
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 70:
            raise ValueError("varint too long")


def unzig(value: int) -> int:
    return (value >> 1) ^ -(value & 1)


def parse(buf: bytes):
    """Parse a message into ``[(field, wire_type, value, start, end), ...]``.

    ``value`` is an int for wire type 0, bytes for wire types 1/2/5.
    Field order and raw offsets are preserved so a captured message can be
    patched without re-encoding the opaque parts.
    """
    buf = bytes(buf)
    out = []
    pos = 0
    while pos < len(buf):
        start = pos
        key, pos = read_varint(buf, pos)
        field = key >> 3
        wire = key & 7
        if wire == 0:
            value, pos = read_varint(buf, pos)
        elif wire == 1:
            if pos + 8 > len(buf):
                raise ValueError("truncated fixed64")
            value = buf[pos:pos + 8]
            pos += 8
        elif wire == 2:
            size, pos = read_varint(buf, pos)
            if pos + size > len(buf):
                raise ValueError("truncated field")
            value = buf[pos:pos + size]
            pos += size
        elif wire == 5:
            if pos + 4 > len(buf):
                raise ValueError("truncated fixed32")
            value = buf[pos:pos + 4]
            pos += 4
        else:
            raise ValueError(f"unsupported wire type {wire}")
        out.append((field, wire, value, start, pos))
    return out


def find(items, field: int):
    return [item for item in items if item[0] == field]


def find_one(items, field: int):
    found = find(items, field)
    return found[0] if found else None


def replace_bytes(message: bytes, field: int, new_value: bytes,
                  *, occurrence: int = 0) -> bytes:
    """Replace one length-delimited field, keeping every other byte intact."""
    items = parse(message)
    matches = find(items, field)
    if len(matches) <= occurrence:
        raise KeyError(f"field {field} occurrence {occurrence} not found")
    _f, _w, _v, start, end = matches[occurrence]
    encoded = uleb((field << 3) | 2) + uleb(len(new_value)) + bytes(new_value)
    return message[:start] + encoded + message[end:]


def replace_varint(message: bytes, field: int, value: int,
                   *, occurrence: int = 0) -> bytes:
    items = parse(message)
    matches = find(items, field)
    if len(matches) <= occurrence:
        raise KeyError(f"field {field} occurrence {occurrence} not found")
    _f, _w, _v, start, end = matches[occurrence]
    encoded = uleb((field << 3) | 0) + uleb(int(value))
    return message[:start] + encoded + message[end:]


def nested(message: bytes, field: int, *, occurrence: int = 0) -> bytes:
    item = find(parse(message), field)[occurrence]
    if item[1] != 2:
        raise TypeError(f"field {field} is not length-delimited")
    return item[2]


def patch_nested(message: bytes, field: int, new_nested: bytes,
                 *, occurrence: int = 0) -> bytes:
    return replace_bytes(message, field, new_nested, occurrence=occurrence)
