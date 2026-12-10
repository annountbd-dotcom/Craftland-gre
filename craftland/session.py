"""Craftland lobby search + UDP match session.

The TCP part follows the supplied capture:

    auth -> client info (1d14) -> preload (0e14 0820) -> match search (0e14)
    heartbeat (0e14 080f) while waiting
    0e00 f4=32  preload ack
    0e00 f4=16  match/server/key/mask/room information

The UDP part follows the captured join handshake:

    HELLO -> server ACK + HELLO -> ACK
    3043 step 1 -> 3044 + 3045 -> ACK
    3043 step 2 -> 3044 + 3045 -> ACK
    448 (sent twice) -> server data
    cmd 2000 tick echo, cmd 3 ping, cmd 2001 state upload
"""
from __future__ import annotations

import asyncio
import math
import random
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import proto, template, udp


def now() -> float:
    return time.monotonic()


@dataclass
class MatchInfo:
    server: str
    key_hex: str
    mask: str = template.DEFAULT_MASK
    match_id: int = 0
    mode: int = template.DEFAULT_MODE
    room_code: str = template.DEFAULT_ROOM_CODE
    room_name: str = template.DEFAULT_ROOM_NAME
    search_code: str = template.DEFAULT_SEARCH_CODE
    token: str = ""
    source: str = ""


@dataclass
class Settings:
    search_code: str = template.DEFAULT_SEARCH_CODE
    room_code: str = ""
    room_name: str = ""
    mode: int = template.DEFAULT_MODE
    mask: str = template.DEFAULT_MASK
    client_version: str = template.DEFAULT_CLIENT_VERSION
    device_id: str = template.DEFAULT_DEVICE_ID
    device_hash: str = template.DEFAULT_DEVICE_HASH
    region: str = "IND"
    locale: str = "en"
    region_tag: str = "INDIA"
    slot: int = 1
    movement: str = "idle"            # idle | walk
    movement_interval: float = 0.1
    movement_delay: float = 3.0
    walk_radius: float = 140.0
    walk_speed: float = 220.0
    start_pos: tuple[int, int, int] = (-4037, 4500, -36397)
    stick_a: int = 0
    stick_b: int = 200
    search_timeout: float = 75.0
    match_seconds: float = 900.0
    auto_rejoin: bool = True
    rejoin_delay: float = 2.0
    dump_dir: str = ""

    def resolved_room_code(self) -> str:
        code = (self.room_code or "").strip()
        if code.upper().startswith("#FREEFIRE"):
            code = code[len("#FREEFIRE"):]
        return code or template.DEFAULT_ROOM_CODE

    def resolved_room_name(self) -> str:
        return self.room_name or template.DEFAULT_ROOM_NAME


@dataclass
class SessionStats:
    frames: int = 0
    hello_acks: int = 0
    join_steps: int = 0
    data_packets: int = 0
    unknown_encrypted: int = 0
    pings: int = 0
    moves: int = 0
    ticks_echoed: int = 0
    server_states: int = 0
    ended: str = ""
    notes: list[str] = field(default_factory=list)


def _first(items, number, predicate=None):
    for item in items:
        if item[0] == number and (predicate is None or predicate(item)):
            return item
    return None


def _varint_field(body: bytes, number: int):
    item = _first(proto.parse(body), number, lambda it: it[1] == 0)
    return None if item is None else item[2]


def _bytes_field(body: bytes, number: int):
    item = _first(proto.parse(body), number, lambda it: it[1] == 2)
    return None if item is None else item[2]


def _decode_string(raw) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("utf-8", "replace")


def _normalise_key(raw) -> str:
    if raw is None:
        return ""
    if isinstance(raw, (bytes, bytearray)):
        if len(raw) == 16:
            return bytes(raw).hex().upper()
        try:
            text = bytes(raw).decode("ascii")
        except UnicodeDecodeError:
            text = bytes(raw).hex()
    else:
        text = str(raw)
    text = "".join(ch for ch in text if ch in "0123456789abcdefABCDEF")
    return text[:32].upper()


def parse_match_frame(body: bytes):
    """Return ``(tag, info_dict)`` for a 0e00/0300 frame.

    ``tag`` is the value of top-level field 4 (16 = server/key info,
    2 = room information, 32 = preload ack).
    """
    top = proto.parse(body)
    tag_item = _first(top, 4, lambda it: it[1] == 0)
    tag = None if tag_item is None else tag_item[2]
    f5_item = _first(top, 5, lambda it: it[1] == 2)
    f5 = f5_item[2] if f5_item else b""
    data = {}
    if f5:
        data = {
            "f1": _varint_field(f5, 1),
            "f2": _bytes_field(f5, 2),
            "f3": _bytes_field(f5, 3),
            "f4": _bytes_field(f5, 4),
            "f5": _varint_field(f5, 5),
            "f19": _bytes_field(f5, 19),
            "f20": _bytes_field(f5, 20),
            "f42": _bytes_field(f5, 42),
        }
        # Some builds put room/map details under f5.f27.
        f27 = _bytes_field(f5, 27)
        if f27:
            data["f27_f2"] = _bytes_field(f27, 2)
            data["f27_f9"] = _bytes_field(f27, 9)
    return tag, data, top


class LobbySearch:
    def __init__(self, cfg: Settings, account_id: int, token: str,
                 key: bytes, iv: bytes, address: str, region: str,
                 server_time: int | None = None, log=print):
        self.cfg = cfg
        self.account_id = int(account_id)
        self.token = token
        self.key = key
        self.iv = iv
        self.address = address
        self.region = region
        self.server_time = server_time
        self.log = log
        self.conn: tcp.LobbyConnection | None = None
        self.room_hint: dict = {}
        self.stats = SessionStats()

    async def _dump(self, name: str, payload: bytes) -> None:
        if not self.cfg.dump_dir:
            return
        try:
            directory = Path(self.cfg.dump_dir)
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / f"{int(time.time() * 1000)}_{name}.hex"
            path.write_text(payload.hex(), encoding="ascii")
        except OSError:
            pass

    async def search(self) -> MatchInfo:
        from . import tcp
        host, port = self.address.rsplit(":", 1)
        self.conn = await tcp.LobbyConnection.open(host, int(port))
        try:
            auth = tcp.build_auth_packet(
                self.account_id, self.token, self.key, self.iv,
                region=self.region, server_time=self.server_time)
            await self.conn.send_raw(auth)
            self.log(f"[tcp] auth sent to {host}:{port} ({len(auth)} bytes)")

            # The capture waits ~3 s before the client-info frame.
            await asyncio.sleep(3.0)

            await self.conn.send_frame(0x1D14, tcp.build_client_info(
                self.cfg.device_id), self.key, self.iv)
            self.log("[tcp] client info (1d14) sent")
            await self.conn.send_frame(0x0E14, tcp.build_preload(),
                                       self.key, self.iv)
            self.log("[tcp] preload (0e14 0820) sent")

            started = now()
            preload_sent_at = started
            next_heartbeat = 0.0
            search_sent = False
            deadline = started + self.cfg.search_timeout
            while now() < deadline:
                if not search_sent and now() - preload_sent_at > 8.0:
                    # Some lobbies do not send the f4=32 preload ack; the
                    # capture shows the search as the next step anyway.
                    self.log("[tcp] preload ack missing, sending search")
                    await self._send_search()
                    search_sent = True
                    next_heartbeat = now() + 1.0
                if search_sent and now() >= next_heartbeat:
                    await self.conn.send_frame(0x0E14, tcp.build_heartbeat(),
                                               self.key, self.iv)
                    next_heartbeat = now() + 1.0
                frame = await self.conn.read_frame(timeout=0.2)
                if frame is None:
                    continue
                opcode, body = frame
                self.stats.frames += 1
                await self._dump(f"s2c_{opcode:04x}", body)
                if opcode in (0x0E00, 0x0300):
                    tag, data, top = parse_match_frame(body)
                    if data:
                        self.log(f"[tcp] opcode {opcode:04x} f4={tag} "
                                 f"keys={sorted(data)}")
                    if tag == 32:
                        if not search_sent:
                            await self._send_search()
                            search_sent = True
                            next_heartbeat = now() + 1.0
                        continue
                    if tag == 2 and data:
                        self.room_hint.update({k: v for k, v in data.items() if v})
                        continue
                    if tag == 16 and data:
                        info = self._match_info(data)
                        self.log(f"[tcp] match found: {info.server} "
                                 f"mask={info.mask} match={info.match_id}")
                        return info
                elif opcode == 0x0E14:
                    # Heartbeat/response frame; keep waiting.
                    continue
                elif opcode in (0x1D00, 0x1D14):
                    continue
                else:
                    self.log(f"[tcp] ignoring opcode {opcode:04x} "
                             f"({len(body)} bytes)")
            raise TimeoutError("Craftland search timed out")
        except BaseException:
            await self.close()
            raise

    async def keepalive(self, interval: float = 5.0) -> None:
        """Hold the lobby socket open while the UDP match runs.

        The engine sends the same 2-byte gateway keepalive (``0214`` for IND)
        every 5 s on its live TCP session.  Closing the socket right after the
        match frame can make the server drop the room.
        """
        prefix = b"\x02\x14" if str(self.region).upper() == "IND" else b"\x02\x15"
        try:
            while True:
                await asyncio.sleep(interval)
                if self.conn is None:
                    return
                await self.conn.send_raw(prefix)
        except (asyncio.CancelledError, OSError, ConnectionError):
            return

    async def close(self) -> None:
        conn = self.conn
        self.conn = None
        if conn is not None:
            await conn.close()

    async def _send_search(self) -> None:
        plain = template.build_match_start(
            self.account_id, self.cfg.search_code,
            client_version=self.cfg.client_version,
            locale=self.cfg.locale, region_tag=self.cfg.region_tag)
        await self._dump("c2s_match_start", plain)
        await self.conn.send_frame(0x0E14, plain, self.key, self.iv)
        self.log(f"[tcp] Craftland search sent ({len(plain)} bytes) "
                 f"code={self.cfg.search_code}")

    def _match_info(self, data: dict) -> MatchInfo:
        server = _decode_string(data.get("f2")).strip()
        key_hex = _normalise_key(data.get("f3"))
        mask_text = _decode_string(data.get("f42")).strip()
        digits = "".join(ch for ch in mask_text if ch.isdigit())
        mask = digits[-5:] if len(digits) >= 5 else (digits or self.cfg.mask)
        room_code = (_decode_string(data.get("f19")).strip()
                     or self.cfg.resolved_room_code())
        room_name = (_decode_string(data.get("f20")).strip()
                     or self.cfg.resolved_room_name())
        mode = data.get("f5")
        if not isinstance(mode, int) or not (0 < mode < 10000):
            mode = self.room_hint.get("f5") or self.cfg.mode
        match_id = data.get("f1")
        if not isinstance(match_id, int) or match_id <= 0:
            match_id = 0
        token = _decode_string(data.get("f4"))
        if len(key_hex) != 32:
            raise ValueError("match frame did not contain a 16-byte UDP key")
        if not server or ":" not in server:
            raise ValueError("match frame did not contain ip:port")
        return MatchInfo(server=server, key_hex=key_hex, mask=mask,
                         match_id=int(match_id), mode=int(mode),
                         room_code=room_code, room_name=room_name,
                         search_code=self.cfg.search_code, token=token,
                         source="lobby")


class UdpMatch:
    def __init__(self, cfg: Settings, info: MatchInfo, account_id: int, log=print):
        self.cfg = cfg
        self.info = info
        self.account_id = int(account_id)
        self.key = bytes.fromhex(info.key_hex)
        self.mask = info.mask
        self.log = log
        self.sock: socket.socket | None = None
        self.remote = None
        self.stats = SessionStats()
        self.next_ack = 1
        self.acked = set()
        self.hello_acked = False
        self.state_seen = False
        self.join_step = 0
        self.startup_sent = False
        self.startup_time = 0.0
        self.state_ticks = 0
        self.resent = False
        self.move_start_at = 0.0
        self.last_ping = 0.0
        self.last_move = 0.0
        self.last_join = 0.0
        self.move_started = 0.0
        self.pos = tuple(int(v) for v in cfg.start_pos)
        self.heading = 0.0
        self.roam_origin = None
        self.roam_angle = 0.0
        self.dump_seq = 0

    async def _dump(self, direction: str, packet: bytes) -> None:
        if not self.cfg.dump_dir:
            return
        try:
            directory = Path(self.cfg.dump_dir)
            directory.mkdir(parents=True, exist_ok=True)
            self.dump_seq += 1
            path = directory / f"udp_{self.dump_seq:05d}_{direction}.hex"
            path.write_text(packet.hex(), encoding="ascii")
        except OSError:
            pass

    async def _send(self, packet: bytes, direction="c2s") -> None:
        await self._dump(direction, packet)
        loop = asyncio.get_running_loop()
        await loop.sock_sendto(self.sock, packet, self.remote)

    async def _send_ack(self, order: int) -> None:
        if not 0 <= order <= 0xFFFF:
            return
        await self._send(udp.pack_ack(order, self.key, self.mask,
                                      msg_key=random.choice((0x64, 0x65, 0x67,
                                                              0x68, 0x69, 0x6B,
                                                              0x6C, 0x6D))))

    async def _ack_frame(self, frame) -> None:
        oid = frame.get("oid")
        if oid is None or not (frame.get("flags") & 1):
            return
        order = (int(oid) + 1) & 0xFFFF
        if oid in self.acked:
            return
        self.acked.add(int(oid))
        if order > self.next_ack:
            self.next_ack = order
        await self._send_ack(order)

    async def _send_join(self) -> None:
        order = self.join_step
        packet = udp.build_join_step(
            self.join_step + 1, self.account_id, self.info.match_id,
            self.key, self.mask, order,
            msg_key=0x5C + 2 * order)
        await self._send(packet)
        self.last_join = now()
        self.stats.join_steps += 1
        self.log(f"[udp] JOIN step {self.join_step + 1} sent "
                 f"(order {order})")

    async def _send_448(self) -> None:
        if not self.state_ticks:
            self.state_ticks = udp.dotnet_ticks()
        packet = udp.build_client_state_448(
            self.account_id, self.info.match_id, self.info.mode,
            self.info.room_code, self.info.room_name,
            self.cfg.client_version, self.cfg.device_id,
            self.cfg.device_hash, self.state_ticks, self.key, region="IN",
            client_ip="127.0.0.1", mask=self.mask, order=2,
            msg_key=random.choice((0x5A, 0x60)))
        await self._send(packet)
        first = not self.startup_sent
        self.startup_sent = True
        self.startup_time = now()
        if first:
            self.move_started = self.startup_time
            self.move_start_at = self.startup_time + self.cfg.movement_delay
        self.log(f"[udp] 448 state sent ({len(packet)} bytes) "
                 f"match={self.info.match_id} mode={self.info.mode}")

    async def _send_move(self) -> None:
        elapsed = now() - self.move_started
        counter_ms = int(elapsed * 1000) & 0xFFFFFFFF
        if self.cfg.movement == "walk":
            interval = max(0.05, self.cfg.movement_interval)
            if self.roam_origin is None:
                self.roam_origin = self.pos
                self.roam_angle = random.uniform(-math.pi, math.pi)
            radius = max(20.0, float(self.cfg.walk_radius))
            # Keep the bot inside a small circle around its spawn.  The old
            # straight-line walk left the map within ~10-15 s (fall/water
            # death), which is why the player disappeared early.
            angular = (max(20.0, float(self.cfg.walk_speed)) / radius) * interval
            self.roam_angle += angular
            ox, oy, oz = self.roam_origin
            x = int(ox + math.sin(self.roam_angle) * radius)
            z = int(oz + math.cos(self.roam_angle) * radius)
            new_pos = (x, oy, z)
            dx = x - self.pos[0]
            dz = z - self.pos[2]
            velocity = (int(dx / interval), 0, int(dz / interval))
            sticks = (self.cfg.stick_a, self.cfg.stick_b)
            pose = 0
            inputs = (0, 0)
            self.pos = new_pos
        else:
            new_pos = self.pos
            velocity = (0, 0, 0)
            sticks = (self.cfg.stick_a, self.cfg.stick_b)
            pose = 0
            inputs = (0, 0)
        entity = (1 << 24) | (int(self.cfg.slot) & 0xFF)
        packet = udp.build_player_state(
            entity, new_pos, sticks, inputs, velocity, pose, (0.0, 0.0, 1.0),
            net_tick=1000, counter_ms=counter_ms, key=self.key,
            physx_state=0, stick_aux=0, mask=self.mask,
            msg_key=random.randint(0x64, 0x6D))
        await self._send(packet)
        self.stats.moves += 1

    async def _echo_tick(self, content: bytes) -> None:
        _, nr = udp.layouts(self.mask)
        packet = udp.pack(random.randint(0x64, 0x6D), nr, 0, 2000, None, 0,
                          bytes(content[:2]), self.key, encrypted=False)
        await self._send(packet)
        self.stats.ticks_echoed += 1

    async def run(self) -> SessionStats:
        host, port_text = self.info.server.rsplit(":", 1)
        port = int(port_text)
        addresses = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_DGRAM)
        if not addresses:
            raise OSError(f"cannot resolve {host}")
        ip = addresses[0][4][0]
        self.remote = (ip, port)

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        except OSError:
            pass

        self.log(f"[udp] server {ip}:{port} mask={self.mask} "
                 f"mode={self.info.mode} room={self.info.room_code}")
        if self.cfg.dump_dir:
            try:
                directory = Path(self.cfg.dump_dir)
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "session.txt").write_text(
                    f"server={ip}:{port}\nmask={self.mask}\n"
                    f"key={self.key.hex()}\nmatch={self.info.match_id}\n"
                    f"mode={self.info.mode}\nroom={self.info.room_code}\n",
                    encoding="utf-8")
            except OSError:
                pass
        hello = udp.build_hello(self.account_id, self.key, self.mask)
        await self._send(hello)
        self.log(f"[udp] HELLO sent ({len(hello)} bytes)")

        loop = asyncio.get_running_loop()
        started = now()
        deadline = started + self.cfg.match_seconds
        last_hello = started

        try:
            while now() < deadline:
                if not self.hello_acked and now() - last_hello > 4.0:
                    await self._send(hello)
                    last_hello = now()
                if self.hello_acked and not self.startup_sent and \
                        self.join_step < 2 and now() - self.last_join > 4.0:
                    await self._send_join()
                if self.startup_sent and not self.resent and \
                        now() - self.startup_time > 0.6:
                    await self._send_448()
                    self.resent = True
                if self.startup_sent and now() - self.last_ping >= 2.5:
                    await self._send(udp.pack_ping(
                        self.key, self.mask,
                        msg_key=random.choice((0x66, 0x6B, 0x6D, 0x69))))
                    self.last_ping = now()
                    self.stats.pings += 1
                if self.startup_sent and self.move_start_at and \
                        now() >= self.move_start_at and \
                        now() - self.last_move >= self.cfg.movement_interval:
                    await self._send_move()
                    self.last_move = now()

                try:
                    packet, _addr = await asyncio.wait_for(
                        loop.sock_recvfrom(self.sock, 65535), timeout=0.05)
                except asyncio.TimeoutError:
                    continue
                if not packet:
                    continue
                frame = udp.unpack(packet, self.key, self.mask)
                if frame is None:
                    continue
                if self.cfg.dump_dir:
                    await self._dump(f"s2c_{frame['cmd']}", packet)
                cmd = frame["cmd"]
                content = frame["content"]
                if content is None:
                    self.stats.unknown_encrypted += 1
                elif content is not None:
                    pass

                if cmd in (4, 103):
                    self.stats.ended = "disconnect" if cmd == 4 else "match_end"
                    self.log(f"[udp] server end marker cmd={cmd}")
                    break

                if cmd == 1:
                    await self._ack_frame(frame)
                    self.hello_acked = True
                    self.stats.hello_acks += 1
                    self.log("[udp] server HELLO")
                    if self.join_step == 0 and not self.startup_sent:
                        await asyncio.sleep(0.05)
                        await self._send_join()
                    continue

                if cmd == 3044:
                    await self._ack_frame(frame)
                    continue

                if cmd == 3045:
                    await self._ack_frame(frame)
                    step = content[0] if content else None
                    self.log(f"[udp] 3045 step={(step if step is not None else '?')} "
                             f"({content.hex() if content else 'encrypted'})")
                    if step == 1 and self.join_step == 0:
                        self.join_step = 1
                        await asyncio.sleep(0.02)
                        await self._send_join()
                    elif step == 2 and self.join_step == 1:
                        self.join_step = 2
                        await asyncio.sleep(0.02)
                        await self._send_448()
                        self.resent = False
                    elif step == 1 and self.join_step == 1 and \
                            now() - self.last_join > 1.5:
                        # Server is still waiting for step 2 (our packet was
                        # lost); resend the same order id.
                        await self._send_join()
                    continue

                if cmd == 2000:
                    self.stats.data_packets += 1
                    if content and not (frame["flags"] & 1):
                        await self._echo_tick(content)
                    continue

                if cmd == 2001:
                    self.stats.data_packets += 1
                    # Plaintext authoritative self-state.  Adopt the server's
                    # position instead of walking from the capture spawn, which
                    # is only valid for the captured map and otherwise makes the
                    # bot fall out of the world (server 107/103 within seconds).
                    if content and not (frame["flags"] & 1):
                        parsed = udp.parse_player_state(content)
                        if parsed is not None:
                            entity, pos = parsed
                            self.pos = tuple(int(v) for v in pos)
                            if self.roam_origin is None:
                                self.roam_origin = self.pos
                            self.state_seen = True
                            self.stats.server_states += 1
                            if self.stats.server_states == 1:
                                self.log(f"[udp] self state pos={self.pos} "
                                         f"entity={entity}")
                    continue

                if cmd in (99, 176, 849, 1364, 2012, 2002):
                    # World snapshots are encrypted with a per-match key we do
                    # not have.  The engine ignores them rather than ACKing; a
                    # wrong ACK corrupts the server's reliable-order window and
                    # is what made sessions drop after ~10-15 s.
                    self.stats.data_packets += 1
                    continue

                if cmd == 101:
                    # RUDP_PLAYER_JOIN: acknowledge like the engine does.
                    self.stats.data_packets += 1
                    await self._send_ack(2)
                    continue

                if cmd == 3:
                    continue

                if cmd == 130 and content:
                    self.log(f"[udp] cmd130 {content.hex()}")
        finally:
            try:
                if self.sock is not None:
                    self.sock.close()
            except OSError:
                pass
            self.sock = None

        self.log(f"[udp] session closed ({self.stats.ended or 'timeout'}): "
                 f"moves={self.stats.moves} pings={self.stats.pings} "
                 f"data={self.stats.data_packets}")
        return self.stats
