"""TCP lobby helpers for the Craftland match-search flow.

The supplied capture documents two different frame layouts:

  C2S : opcode(2) + length(4, big endian) + AES-128-CBC(pkcs7(protobuf))
  S2C : opcode(2) + length(3, big endian) + protobuf

The auth/login frame is a special C2S frame without the generic header.
"""
from __future__ import annotations

import asyncio
import time

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

from . import proto

REGION_AUTH_BYTE = {
    "IND": 0x14,
    "ID": 0x15,
    "TH": 0x15,
    "ME": 0x15,
    "EUROPE": 0x15,
    "VN": 0x15,
    "BD": 0x19,
    "PK": 0x15,
    "TW": 0x15,
    "RU": 0x15,
    "NA": 0x15,
    "SAC": 0x15,
}

AUTH_OPCODE = 0x83  # capture uses 83 <region byte>; engine uses 72/81


def aes_encrypt(plain: bytes, key: bytes, iv: bytes) -> bytes:
    return AES.new(key, AES.MODE_CBC, iv).encrypt(pad(plain, 16))


def aes_decrypt(cipher: bytes, key: bytes, iv: bytes) -> bytes:
    return unpad(AES.new(key, AES.MODE_CBC, iv).decrypt(cipher), 16)


def build_auth_packet(account_id: int, token: str, key: bytes, iv: bytes,
                      region: str = "IND", opcode: int = AUTH_OPCODE,
                      server_time: int | None = None) -> bytes:
    region_byte = REGION_AUTH_BYTE.get(str(region).upper(), 0x15)
    if server_time is None:
        server_time = int(time.time())
    encrypted = aes_encrypt(token.encode("utf-8"), key, iv)
    return (bytes([opcode & 0xFF, region_byte])
            + int(account_id).to_bytes(8, "big")
            + (int(server_time) & 0xFFFFFFFF).to_bytes(4, "big")
            + b"\x00\x00\x00\x00"
            + len(encrypted).to_bytes(4, "big")
            + encrypted)


def build_client_info(device_id: str) -> bytes:
    """1d14: {1:6, 2:{1:3, 2:device_id, 3:2, 4:1}} from the capture."""
    inner = (proto.field_varint(1, 3)
             + proto.field_bytes(2, str(device_id).encode("utf-8"))
             + proto.field_varint(3, 2)
             + proto.field_varint(4, 1))
    return proto.field_varint(1, 6) + proto.field_bytes(2, inner)


def build_preload() -> bytes:
    """0e14: {1:32} (``0820`` in the capture)."""
    return proto.field_varint(1, 32)


def build_heartbeat() -> bytes:
    """0e14: {1:15} (``080f`` in the capture)."""
    return proto.field_varint(1, 15)


def frame(opcode: int, plain: bytes, key: bytes, iv: bytes) -> bytes:
    encrypted = aes_encrypt(plain, key, iv)
    return (int(opcode).to_bytes(2, "big")
            + len(encrypted).to_bytes(4, "big")
            + encrypted)


class LobbyConnection:
    def __init__(self, reader: asyncio.StreamReader,
                 writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer

    @classmethod
    async def open(cls, host: str, port: int, timeout: float = 15.0):
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout)
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(6, 1, 1)  # IPPROTO_TCP, TCP_NODELAY
            except OSError:
                pass
        return cls(reader, writer)

    async def send_raw(self, data: bytes) -> None:
        self.writer.write(data)
        await self.writer.drain()

    async def send_frame(self, opcode: int, plain: bytes, key: bytes,
                         iv: bytes) -> None:
        await self.send_raw(frame(opcode, plain, key, iv))

    async def read_frame(self, timeout: float | None = None):
        """Return ``(opcode, body)`` or ``None`` on timeout."""
        try:
            if timeout is None:
                header = await self.reader.readexactly(5)
            else:
                header = await asyncio.wait_for(
                    self.reader.readexactly(5), timeout=timeout)
            opcode = int.from_bytes(header[0:2], "big")
            length = int.from_bytes(header[2:5], "big")
            if length > 8 * 1024 * 1024:
                raise ValueError(f"implausible frame length {length}")
            if timeout is None:
                body = await self.reader.readexactly(length)
            else:
                body = await asyncio.wait_for(
                    self.reader.readexactly(length), timeout=timeout)
            return opcode, body
        except (asyncio.TimeoutError, asyncio.IncompleteReadError):
            return None

    async def close(self) -> None:
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:
            pass
