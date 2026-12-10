#!/usr/bin/env python3
"""Craftland match-search + UDP autoplay client.

Examples
--------
Build the two capture-derived packets only (no network)::

    python3 -m craftland.run --build-only --account-id 19147190352 \
        --match-id 2121925571140597762 --search-code DBBC9C2B... --room-code 70DD...

Join with a slot from src/accs.txt::

    cd ff-panel
    python3 -m craftland.run --slot 1 --search-code DBBC9C2B... \
        --movement idle --match-seconds 600

Join with a pre-authenticated JSON record::

    python3 -m craftland.run --login-json /path/to/login.json \
        --search-code DBBC9C2B...
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

from . import template, udp


def _parse_pos(text: str):
    parts = [int(p.strip()) for p in str(text).split(",")]
    if len(parts) != 3:
        raise argparse.ArgumentTypeError("start position must be x,y,z")
    return tuple(parts)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="craftland",
        description="Free Fire Craftland match search and autoplay client")
    parser.add_argument("--slot", type=int, default=0,
                        help="1-based account slot in src/accs.txt")
    parser.add_argument("--uid", default="", help="guest UID for login")
    parser.add_argument("--pass", dest="password", default="",
                        help="guest password for login")
    parser.add_argument("--token", default="",
                        help="access token instead of UID/password")
    parser.add_argument("--region", default="IND")
    parser.add_argument("--login-json", default="",
                        help="pre-authenticated account JSON")

    parser.add_argument("--search-code", "--map-code", dest="search_code",
                        default=template.DEFAULT_SEARCH_CODE,
                        help="Craftland map/search code (with or without "
                             "#FREEFIRE prefix)")
    parser.add_argument("--room-code", default="",
                        help="override the 36-char room code for 448")
    parser.add_argument("--room-name", default="",
                        help="override the room name for 448")
    parser.add_argument("--mode", type=int, default=template.DEFAULT_MODE)
    parser.add_argument("--mask", default=template.DEFAULT_MASK)
    parser.add_argument("--client-version",
                        default=template.DEFAULT_CLIENT_VERSION,
                        help="capture version by default; 'auto' uses the "
                             "login version")
    parser.add_argument("--device-id", default=template.DEFAULT_DEVICE_ID)
    parser.add_argument("--device-hash", default=template.DEFAULT_DEVICE_HASH)
    parser.add_argument("--region-tag", default="INDIA")
    parser.add_argument("--locale", default="en")

    parser.add_argument("--movement", choices=("idle", "walk"), default="idle")
    parser.add_argument("--movement-interval", type=float, default=0.1,
                        help="seconds between cmd 2001 updates (capture ~0.1)")
    parser.add_argument("--movement-delay", type=float, default=3.0,
                        help="seconds after 448 before movement starts")
    parser.add_argument("--walk-radius", type=float, default=140.0,
                        help="walk mode stays inside this circle around spawn")
    parser.add_argument("--walk-speed", type=float, default=220.0,
                        help="walk mode tangential speed in units/second")
    parser.add_argument("--start-pos", type=_parse_pos,
                        default=(-4037, 4500, -36397))
    parser.add_argument("--slot-index", type=int, default=1,
                        help="entity slot used in cmd 2001 (capture: 1)")
    parser.add_argument("--stick-a", type=int, default=0)
    parser.add_argument("--stick-b", type=int, default=200)
    parser.add_argument("--match-seconds", type=float, default=900.0,
                        help="total budget; auto-rejoin continues until it "
                             "runs out")
    parser.add_argument("--no-rejoin", action="store_true",
                        help="stop after the first match instead of searching "
                             "again when the server ends it")
    parser.add_argument("--rejoin-delay", type=float, default=2.0,
                        help="seconds to wait before searching the next match")
    parser.add_argument("--search-timeout", type=float, default=75.0)
    parser.add_argument("--dump", default="",
                        help="directory for captured frames/packets")

    parser.add_argument("--build-only", action="store_true",
                        help="print the generated 448 and search request")
    parser.add_argument("--account-id", type=int, default=0,
                        help="account id for --build-only")
    parser.add_argument("--match-id", type=int, default=0,
                        help="match id for --build-only")
    parser.add_argument("--udp-key", default="",
                        help="UDP key (32 hex) for --build-only framing")
    return parser


def settings_from_args(args) -> "Settings":
    from .session import Settings
    return Settings(
        search_code=args.search_code,
        room_code=args.room_code,
        room_name=args.room_name,
        mode=args.mode,
        mask=args.mask,
        client_version=args.client_version,
        device_id=args.device_id,
        device_hash=args.device_hash,
        region=args.region,
        locale=args.locale,
        region_tag=args.region_tag,
        slot=args.slot_index,
        movement=args.movement,
        movement_interval=args.movement_interval,
        movement_delay=args.movement_delay,
        walk_radius=args.walk_radius,
        walk_speed=args.walk_speed,
        start_pos=args.start_pos,
        stick_a=args.stick_a,
        stick_b=args.stick_b,
        search_timeout=args.search_timeout,
        match_seconds=args.match_seconds,
        auto_rejoin=not args.no_rejoin,
        rejoin_delay=args.rejoin_delay,
        dump_dir=args.dump,
    )


def print_build(cfg, account_id: int, match_id: int, udp_key: str = "") -> None:
    version = (template.DEFAULT_CLIENT_VERSION
               if cfg.client_version in ("", "auto") else cfg.client_version)
    key = bytes.fromhex(udp_key) if udp_key else b"\x00" * 16
    if len(key) != 16:
        raise ValueError("--udp-key must be 32 hex characters")
    search = template.build_match_start(
        account_id, cfg.search_code, client_version=version,
        locale=cfg.locale, region_tag=cfg.region_tag)
    state = udp.build_client_state_448(
        account_id, match_id, cfg.mode, cfg.resolved_room_code(),
        cfg.resolved_room_name(), version, cfg.device_id, cfg.device_hash,
        udp.dotnet_ticks(), key, mask=cfg.mask, order=2)
    print(f"search request: {len(search)} bytes")
    print(search.hex())
    print()
    print(f"448 body packet: {len(state)} bytes")
    print(state.hex())


async def async_main(args) -> int:
    from .client import (adapter_from_record, load_login_json, login_account,
                         run_craftland)
    cfg = settings_from_args(args)

    if args.build_only:
        account_id = args.account_id or int(time.time()) % 10_000_000_000
        match_id = args.match_id or 1
        print_build(cfg, account_id, match_id, udp_key=args.udp_key)
        return 0

    if args.login_json:
        record = adapter_from_record(load_login_json(args.login_json), cfg)
    else:
        uid = args.uid
        password = args.password
        token = args.token
        if args.slot:
            from .client import _load_slot
            rec = _load_slot(args.slot)
            uid = uid or str(rec.get("uid", ""))
            password = password or str(rec.get("pass", ""))
            token = token or str(rec.get("access_token", ""))
            args.region = str(rec.get("region") or args.region)
        ad = await login_account(uid=uid, password=password,
                                 access_token=token, region=args.region)
        record = {
            "account_id": ad["account_id"],
            "token": ad["token"],
            "aes_ak": ad["aes_ak"],
            "iv_i": ad["iv_i"],
            "functional_addrs": ad["functional_addrs"],
            "region": ad.get("region") or args.region,
            "server_time": ad.get("server_time"),
            "client_version": ad.get("client_version") or "",
            "nickname": ad.get("nickname", ""),
        }

    result = await run_craftland(record, cfg)
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return asyncio.run(async_main(args))
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"craftland: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
