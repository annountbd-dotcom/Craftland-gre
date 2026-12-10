#!/usr/bin/env python3
"""Offline byte-exact self test against the supplied Craftland capture.

Run from ``ff-panel``::

    python3 -m craftland.selftest [path/to/craftland_full.json]

The default path points at the original upload; nothing is written back.
Every packet the client can build from the capture is compared byte for byte:
the TCP search request, UDP HELLO, an ACK, both join steps, the 448 client
state and a 2001 movement frame.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import template, udp

DEFAULT_CAPTURE = Path(
    "/data/user/0/ai.antigem/files/home/.antigem/uploads/"
    "3f52553f39b742f3/craftland_full.json")


def _packets(capture: dict):
    return sorted(capture["udp"]["packets"], key=lambda p: p["time"])


def _find(packets, cmd, direction="C2S", nth=0):
    hits = [p for p in packets
            if str(p.get("cmd")) == cmd and p["direction"] == direction]
    return hits[nth] if len(hits) > nth else None


def _msg_key(packet) -> int:
    value = packet.get("msg_key")
    return value if isinstance(value, int) else int(value, 16)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    path = Path(argv[0]) if argv else DEFAULT_CAPTURE
    if not path.exists():
        print(f"capture not found: {path}", file=sys.stderr)
        return 2
    capture = json.loads(path.read_text(encoding="utf-8"))
    decoded = capture["udp"]["cmd_448_decoded"]
    info = capture["info"]
    key = bytes.fromhex(capture["udp"]["key_hex"])
    mask = capture["udp"].get("mask", "34012")
    account_id = int(info["account_id"])
    match_id = int(info["match_id"])
    packets = _packets(capture)

    checks = []

    search_capture = bytes.fromhex(capture["tcp"]["match_start"]["plain_hex"])
    checks.append(("search", template.build_match_start(
        account_id, template.DEFAULT_SEARCH_CODE, client_version="1.134.21",
        locale="en", region_tag="INDIA"), search_capture))

    hello = _find(packets, "1")
    if hello:
        # HELLO payload is "<account>_<4 digit suffix>"; the suffix is random
        # per client, so compare using the capture's own value.
        text = bytes.fromhex(hello["plain_hex"])[4:20].decode("ascii", "replace")
        suffix = int(text.rsplit("_", 1)[1]) if "_" in text else 2231
        checks.append(("hello", udp.build_hello(
            account_id, key, mask, suffix=suffix),
            bytes.fromhex(hello["packet_hex"])))

    ack = _find(packets, "2")
    if ack:
        checks.append(("ack", udp.pack_ack(
            1, key, mask, msg_key=_msg_key(ack)),
            bytes.fromhex(ack["packet_hex"])))

    for step, nth in ((1, 0), (2, 1)):
        join = _find(packets, "3043", nth=nth)
        if join:
            checks.append((f"join{step}", udp.build_join_step(
                step, account_id, match_id, key, mask, step - 1,
                msg_key=_msg_key(join)), bytes.fromhex(join["packet_hex"])))

    state = _find(packets, "448")
    if state:
        checks.append(("448", udp.build_client_state_448(
            account_id, match_id, int(decoded["mode_id"]),
            decoded["room_code (map code)"], decoded["room_name (map name)"],
            decoded["client_version"], decoded["device_id"],
            decoded["device_hash"], int(decoded["login_ticks_zigzag"]), key,
            region="IN", client_ip=decoded["client_ip"],
            msg_key=state["msg_key"] if isinstance(state["msg_key"], int)
            else int(state["msg_key"], 16),
            order=2, mask=mask), bytes.fromhex(state["packet_hex"])))

    move = _find(packets, "2001")
    if move:
        plain = bytes.fromhex(move["plain_hex"])
        # Tail carries the live millisecond counter as the final varint; read
        # it back so the rebuilt body is comparable.
        counter = None
        for start in range(max(0, len(plain) - 5), len(plain)):
            try:
                value, pos = udp.read_varint(plain, start)
            except ValueError:
                continue
            if pos == len(plain):
                counter = value
                break
        if counter is not None:
            checks.append(("2001", udp.build_player_state(
                16777217, (-4037, 4500, -36397), (0, 200), (0, 0), (0, 0, 0),
                0, (0.0, 0.0, 1.0), 1000, counter, key, mask=mask,
                msg_key=_msg_key(move)), bytes.fromhex(move["packet_hex"])))

    failures = 0
    for name, mine, expected in checks:
        ok = mine == expected
        failures += 0 if ok else 1
        print(f"{name:8s}: {'OK' if ok else 'FAIL'} ({len(mine)} B)")
    print("result  :", "PASS" if failures == 0 else f"{failures} FAIL")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
