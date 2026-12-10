"""Free Fire RUDP framing and crypto for the Craftland client.

This is a small, dependency-free re-implementation of the pieces the engine
uses for udp traffic:

  * OICQ ("0x00") padding around a payload
  * TEA-CBC with 16 rounds and a 16-byte key
  * the XOR-obfuscated header described by the supplied Craftland capture
    (mask 34012: flags, length, sendOption, cmd, orderId)
  * CRC7

Nothing here reads or writes the supplied capture; ``template.py`` holds the
capture-derived constants and this module only frames bytes.
"""
from __future__ import annotations

import os
import struct

DELTA = 0x9E3779B9
ROUNDS = 16

FIELD_SIZES = {0: 1, 1: 2, 2: 2, 3: 1, 4: 2}
FIELD_NAMES = {0: "so", 1: "cmd", 2: "oid", 3: "flags", 4: "length"}


# Fixed lookup table used by the engine's rudp framing (not a generic CRC7
# polynomial table; copied because the two differ from index 16 onwards).
CRC7_TABLE = bytes([
    0, 9, 18, 27, 36, 45, 54, 63, 72, 65, 90, 83, 108, 101, 126, 119, 25, 16,
    11, 2, 61, 52, 47, 38, 81, 88, 67, 74, 117, 124, 103, 110, 50, 59, 32,
    41, 22, 31, 4, 13, 122, 115, 104, 97, 94, 87, 76, 69, 43, 34, 57, 48, 15,
    6, 29, 20, 99, 106, 113, 120, 71, 78, 85, 92, 100, 109, 118, 127, 64, 73,
    82, 91, 44, 37, 62, 55, 8, 1, 26, 19, 125, 116, 111, 102, 89, 80, 75, 66,
    53, 60, 39, 46, 17, 24, 3, 10, 86, 95, 68, 77, 114, 123, 96, 105, 30, 23,
    12, 5, 58, 51, 40, 33, 79, 70, 93, 84, 107, 98, 121, 112, 7, 14, 21, 28,
    35, 42, 49, 56, 65, 72, 83, 90, 101, 108, 119, 126, 9, 0, 27, 18, 45, 36,
    63, 54, 88, 81, 74, 67, 124, 117, 110, 103, 16, 25, 2, 11, 52, 61, 38,
    47, 115, 122, 97, 104, 87, 94, 69, 76, 59, 50, 41, 32, 31, 22, 13, 4,
    106, 99, 120, 113, 78, 71, 92, 85, 34, 43, 48, 57, 6, 15, 20, 29, 37, 44,
    55, 62, 1, 8, 19, 26, 109, 100, 127, 118, 73, 64, 91, 82, 60, 53, 46, 39,
    24, 17, 10, 3, 116, 125, 102, 111, 80, 89, 66, 75, 23, 30, 5, 12, 51, 58,
    33, 40, 95, 86, 77, 68, 123, 114, 105, 96, 14, 7, 28, 21, 42, 35, 56, 49,
    70, 79, 84, 93, 98, 107, 112, 121,
])


def crc7(data: bytes, crc: int = 0) -> int:
    c = crc & 0x7F
    for byte in data:
        c = CRC7_TABLE[((2 * (c & 0xFF)) ^ (byte & 0xFF)) & 0xFF] & 0x7F
    return c & 0x7F


def uleb(value: int) -> bytes:
    value = int(value)
    if value < 0:
        raise ValueError("uleb requires a non-negative value")
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value & 0x7F)
    return bytes(out)


def zig(value: int) -> bytes:
    value = int(value)
    return uleb(((value << 1) ^ (value >> 63)) & 0xFFFFFFFFFFFFFFFF)


def read_varint(buf: bytes, pos: int = 0):
    value = 0
    shift = 0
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


def build_padded(content: bytes) -> bytes:
    pad_len = (8 - (len(content) + 10) % 8) % 8
    return bytes([pad_len, 0, 0]) + b"\x00" * pad_len + bytes(content) + b"\x00" * 7


def oicq_unpad(padded: bytes):
    if not padded or len(padded) < 8:
        return None
    if not all(padded[-1 - i] == 0 for i in range(7)):
        return None
    pad_len = padded[0] & 0x07
    start = 3 + pad_len
    end = len(padded) - 7
    return padded[start:end] if start < end else b""


def _key_words(key: bytes):
    if len(key) != 16:
        raise ValueError("TEA key must be 16 bytes")
    return struct.unpack_from("<4I", key, 0)


def tea_encrypt(v0: int, v1: int, words) -> tuple[int, int]:
    k0, k1, k2, k3 = words
    total = 0
    for _ in range(ROUNDS):
        total = (total + DELTA) & 0xFFFFFFFF
        v0 = (v0 + ((((v1 << 4) & 0xFFFFFFFF) + k0 & 0xFFFFFFFF)
                    ^ ((v1 + total) & 0xFFFFFFFF)
                    ^ (((v1 >> 5) + k1) & 0xFFFFFFFF))) & 0xFFFFFFFF
        v1 = (v1 + ((((v0 << 4) & 0xFFFFFFFF) + k2 & 0xFFFFFFFF)
                    ^ ((v0 + total) & 0xFFFFFFFF)
                    ^ (((v0 >> 5) + k3) & 0xFFFFFFFF))) & 0xFFFFFFFF
    return v0, v1


def tea_decrypt(v0: int, v1: int, words) -> tuple[int, int]:
    k0, k1, k2, k3 = words
    total = (DELTA * ROUNDS) & 0xFFFFFFFF
    for _ in range(ROUNDS):
        v1 = (v1 - ((((v0 << 4) & 0xFFFFFFFF) + k2 & 0xFFFFFFFF)
                    ^ ((v0 + total) & 0xFFFFFFFF)
                    ^ (((v0 >> 5) + k3) & 0xFFFFFFFF))) & 0xFFFFFFFF
        v0 = (v0 - ((((v1 << 4) & 0xFFFFFFFF) + k0 & 0xFFFFFFFF)
                    ^ ((v1 + total) & 0xFFFFFFFF)
                    ^ (((v1 >> 5) + k1) & 0xFFFFFFFF))) & 0xFFFFFFFF
        total = (total - DELTA) & 0xFFFFFFFF
    return v0, v1


def tea_cbc_encrypt(padded: bytes, key: bytes) -> bytes:
    words = _key_words(key)
    out = bytearray(len(padded))
    prev_cipher = bytearray(8)
    prev_intermediate = bytearray(8)
    for i in range(0, len(padded), 8):
        block = bytearray(8)
        for j in range(8):
            block[j] = padded[i + j] ^ prev_cipher[j]
        e0, e1 = tea_encrypt(*struct.unpack_from("<2I", block, 0), words)
        enc = bytearray(8)
        struct.pack_into("<2I", enc, 0, e0, e1)
        for j in range(8):
            out[i + j] = enc[j] ^ prev_intermediate[j]
        prev_cipher[:] = out[i:i + 8]
        prev_intermediate[:] = block
    return bytes(out)


def tea_cbc_decrypt(body: bytes, key: bytes) -> bytes:
    words = _key_words(key)
    out = bytearray(len(body))
    prev_cipher = bytearray(8)
    prev_intermediate = bytearray(8)
    for i in range(0, len(body), 8):
        block = bytearray(8)
        for j in range(8):
            block[j] = body[i + j] ^ prev_intermediate[j]
        d0, d1 = tea_decrypt(*struct.unpack_from("<2I", block, 0), words)
        dec = bytearray(8)
        struct.pack_into("<2I", dec, 0, d0, d1)
        for j in range(8):
            out[i + j] = dec[j] ^ prev_cipher[j]
        prev_cipher[:] = body[i:i + 8]
        prev_intermediate[:] = dec
    return bytes(out)


def layouts(mask: str):
    digits = [int(c) for c in str(mask).strip() if c.isdigit()]
    if sorted(digits) != [0, 1, 2, 3, 4]:
        digits = [0, 1, 2, 3, 4]
    return digits, [c for c in digits if c != 2]


def _encode_header(layout, so, cmd, oid, flags, length, key: bytes) -> bytes:
    k = key[0]
    v80 = ((k << 8) | k) & 0xFFFF
    out = bytearray()
    for code in layout:
        value = {0: so, 1: cmd, 2: oid, 3: flags, 4: length}[code]
        if FIELD_SIZES[code] == 1:
            out.append((int(value) & 0xFF) ^ k)
        else:
            v = ((int(value) & 0xFFFF) ^ v80) & 0xFFFF
            out.append(v & 0xFF)
            out.append((v >> 8) & 0xFF)
    return bytes(out)


def pack(msg_key: int, layout, so, cmd, oid, flags, content: bytes,
         key: bytes, encrypted: bool = True) -> bytes:
    body = tea_cbc_encrypt(build_padded(content), key) if encrypted else bytes(content)
    header = bytes([msg_key & 0xFF, 0]) + _encode_header(
        layout, so, cmd, oid, flags, len(body), key)
    packet = bytearray(header + body)
    packet[1] = crc7(bytes(packet[2:])) & 0x7F
    return bytes(packet)


def pack_ack(order: int, key: bytes, mask: str, msg_key: int = 0x68) -> bytes:
    _, nr = layouts(mask)
    return pack(msg_key, nr, 0, 2, None, 1, int(order).to_bytes(2, "little"), key)


def pack_ping(key: bytes, mask: str, msg_key: int = 0x6B) -> bytes:
    _, nr = layouts(mask)
    counter = int.from_bytes(os.urandom(4), "little")
    # The capture uses a live millisecond counter; the server only echoes it.
    import time
    counter = int(time.time() * 1000) & 0xFFFFFFFF
    body = struct.pack("<I", counter) + b"\x00\x00\x00"
    return pack(msg_key, nr, 0, 3, None, 0, body, key, encrypted=False)


def unpack(packet: bytes, key: bytes, mask: str):
    """Decode one datagram.

    Returns ``None`` when the fixed header does not fit.  The content is
    ``None`` when the body is marked encrypted but cannot be decrypted with
    the join key (the live Craftland stream switches keys after the join, see
    README).  Header fields are still returned so the client can ACK those
    packets by order id.
    """
    data = bytes(packet)
    if len(data) < 8:
        return None
    k = key[0]
    v80 = ((k << 8) | k) & 0xFFFF
    flags_guess = data[2] ^ k
    ru, nr = layouts(mask)
    candidates = []
    seen = set()
    for layout in ([tuple(ru), tuple(nr)] if flags_guess & 1 else [tuple(nr), tuple(ru)]):
        if layout in seen:
            continue
        seen.add(layout)
        off = 2
        fields = {}
        ok = True
        for code in layout:
            size = FIELD_SIZES[code]
            if off + size > len(data):
                ok = False
                break
            fields[FIELD_NAMES[code]] = (
                data[off] ^ k if size == 1
                else int.from_bytes(data[off:off + 2], "little") ^ v80)
            off += size
        if not ok:
            continue
        extra = 3 if fields["flags"] & 4 else 0
        if off + extra > len(data):
            continue
        if fields["length"] != len(data) - off - extra:
            continue
        ack_order = None
        if extra:
            ack_order = int.from_bytes(data[off:off + 2], "little") ^ v80
        body = data[off + extra: off + extra + fields["length"]]
        content = None
        if fields["flags"] & 1:
            if len(body) >= 8 and len(body) % 8 == 0:
                content = oicq_unpad(tea_cbc_decrypt(body, key))
        else:
            content = body
        crc_ok = (data[1] & 0x7F) == (crc7(data[2:]) & 0x7F)
        candidates.append({
            "cmd": fields["cmd"],
            "flags": fields["flags"],
            "so": fields["so"],
            "oid": fields.get("oid"),
            "ack": ack_order,
            "length": fields["length"],
            "content": content,
            "crc_ok": crc_ok,
            "layout": list(layout),
        })
    if not candidates:
        return None
    # Prefer a CRC-valid candidate, then one whose body decrypted.
    candidates.sort(key=lambda c: (c["crc_ok"], c["content"] is not None), reverse=True)
    return candidates[0]


def build_hello(account_id, key: bytes, mask: str, suffix: int | None = None) -> bytes:
    if suffix is None:
        suffix = 1000 + (int.from_bytes(os.urandom(2), "little") % 9000)
    text = f"{int(account_id)}_{int(suffix):04d}".encode("ascii")
    content = len(text).to_bytes(4, "little") + text + b"\x00" * 9
    ru, _ = layouts(mask)
    return pack(0x5F, ru, 1, 1, 0, 1, content, key)


def build_join_step(step: int, account_id: int, match_id: int, key: bytes,
                    mask: str, order: int, msg_key: int = 0x5C) -> bytes:
    ru, _ = layouts(mask)
    content = bytes([step & 0xFF]) + uleb(int(account_id)) + uleb(int(match_id))
    return pack(msg_key, ru, 2, 3043, order, 1, content, key)


def build_client_state_448(account_id: int, match_id: int, mode: int,
                           room_code: str, room_name: str, client_version: str,
                           device_id: str, device_hash: str, ticks: int,
                           key: bytes, region: str = "IN",
                           client_ip: str = "127.0.0.1",
                           msg_key: int = 0x60, order: int = 2,
                           mask: str = "34012") -> bytes:
    """The 270-byte join body, verified byte-for-byte against the capture."""
    from .proto import sstring

    def sstr(value):
        return sstring(value)

    body = bytearray()
    body += uleb(int(account_id))
    body += uleb(int(match_id))
    body += b"\x01"
    body += uleb(int(mode))
    body += uleb(int(match_id))
    body += uleb(32) + uleb(0) + uleb(1001)
    body += b"\x00" * 4 + b"\x01\x01\x03\x01\x01"
    body += sstr(region) + bytes.fromhex("0003030001000004")
    body += sstr(client_version)
    body += sstr(device_id)
    body += b"\x00" * 8
    body += sstr(room_code)
    body += sstr(room_name)
    body += b"\x00" * 8
    body += bytes.fromhex("00000100000000000100000000000c00")
    body += uleb((int(ticks) << 1) & 0xFFFFFFFFFFFFFFFF)
    body += b"\x02\x00"
    body += sstr(client_ip)
    body += sstr(device_hash)
    body += b"\x00"
    ru, _ = layouts(mask)
    return pack(msg_key, ru, 2, 448, order, 1, bytes(body), key)


def build_player_state(entity_id: int, pos, sticks, inputs, velocity, pose, aim,
                       net_tick: int, counter_ms: int, key: bytes,
                       physx_state: int = 0, stick_aux: int = 0,
                       mask: str = "34012", msg_key: int = 0x6A) -> bytes:
    """C2S 2001 in the exact capture field order (plaintext, flags 0)."""
    body = bytearray()
    body += uleb(int(entity_id))
    for value in pos:
        body += zig(value)
    body += uleb(int(sticks[0]))
    body += uleb(int(stick_aux))
    body += uleb(int(sticks[1]))
    body += uleb(int(inputs[0]))
    body += uleb(int(inputs[1]))
    for value in velocity:
        body += zig(value)
    body += uleb(int(physx_state))
    body += uleb(int(pose))
    for value in aim:
        bits = struct.unpack("<I", struct.pack("<f", float(value)))[0]
        body += uleb(bits)
    body += uleb(0) + uleb(0) + uleb(int(net_tick) & 0xFFFFFFFF)
    body += uleb(0) + uleb(0) + uleb(0) + uleb(int(counter_ms) & 0xFFFFFFFF)
    _, nr = layouts(mask)
    return pack(msg_key, nr, 0, 2001, None, 0, bytes(body), key,
                encrypted=False)


def parse_player_state(content: bytes):
    """Parse the plaintext cmd 2001 body into ``(entity, (x, y, z))``.

    Only the leading entity id and position are read; the rest of the body
    (sticks, velocity, pose, aim, counters) is left untouched.  Returns
    ``None`` when the buffer is too short or malformed.
    """
    try:
        pos = 0
        entity, pos = read_varint(content, pos)
        coords = []
        for _ in range(3):
            raw, pos = read_varint(content, pos)
            coords.append((raw >> 1) ^ -(raw & 1))
        return entity, tuple(coords)
    except (ValueError, IndexError):
        return None


def dotnet_ticks(unix_seconds: float | None = None) -> int:
    import time
    value = time.time() if unix_seconds is None else float(unix_seconds)
    seconds = int(value)
    fraction = int((value - seconds) * 10_000_000)
    return (seconds + 62135596800) * 10_000_000 + fraction
