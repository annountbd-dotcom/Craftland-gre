#!/usr/bin/env python3
"""Non-interactive Craftland runner for the web panel.

Reads one JSON line from stdin::

    {"slots": [1, 2], "search_code": "DBBC...", "room_code": "",
     "room_name": "", "movement": "idle", "minutes": 15}

Each selected ``src/accs.txt`` slot is logged in with the engine's own login
bridge and then joined to the Craftland map.  No source file is modified.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
SRC = ROOT / "src"
for path in (str(ROOT), str(SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

MAX_PARALLEL = 0  # 0 = no fixed limit; every selected account runs


def fail(message: str, code: int = 2) -> None:
    print(f"[craftland-runner] {message}", flush=True)
    raise SystemExit(code)


def _read_payload() -> dict:
    try:
        payload = json.loads(sys.stdin.readline())
    except (json.JSONDecodeError, OSError):
        fail("bad JSON payload")
    if not isinstance(payload, dict):
        fail("payload must be an object")
    return payload


def _selected_slots(indices) -> list[tuple[int, dict]]:
    from shared_accounts import load_accounts

    records = load_accounts(str(SRC / "accs.txt"), preserve_slots=True)
    wanted = sorted({int(i) for i in indices}) if indices else []
    selected = []
    for index in wanted:
        if not 1 <= index <= len(records):
            print(f"[craftland-runner] slot {index} out of range", flush=True)
            continue
        record = records[index - 1]
        if not isinstance(record, dict):
            print(f"[craftland-runner] slot {index} is not a valid account",
                  flush=True)
            continue
        selected.append((index, record))
    return selected


async def _run_slot(index: int, record: dict, cfg) -> bool:
    from craftland.client import login_account, run_craftland

    uid = str(record.get("uid") or "")
    password = str(record.get("pass") or "")
    token = str(record.get("access_token") or "")
    region = str(record.get("region") or cfg.region)
    print(f"[craftland-runner] slot {index} login as {uid or '(token)'} "
          f"region={region}", flush=True)
    try:
        ad = await login_account(uid=uid, password=password,
                                 access_token=token, region=region)
    except Exception as exc:
        print(f"[craftland-runner] slot {index} login failed: "
              f"{type(exc).__name__}: {exc}", flush=True)
        return False
    payload = {
        "account_id": ad["account_id"],
        "token": ad["token"],
        "aes_ak": ad["aes_ak"],
        "iv_i": ad["iv_i"],
        "functional_addrs": ad["functional_addrs"],
        "region": ad.get("region") or region,
        "server_time": ad.get("server_time"),
        "client_version": ad.get("client_version") or "",
        "nickname": ad.get("nickname", ""),
    }
    print(f"[craftland-runner] slot {index} logged in as "
          f"{payload['account_id']} {payload.get('nickname') or ''}".rstrip(),
          flush=True)

    import copy
    local = copy.deepcopy(cfg)
    local.client_version = local.client_version or "auto"
    def emit(line: str, i: int = index) -> None:
        # Tracker events must stay machine-readable; the panel strips them
        # from the console and feeds them to the match tracker.
        if line.startswith("__TRACK__"):
            print(line, flush=True)
        else:
            print(f"[slot {i}] {line}", flush=True)

    try:
        result = await run_craftland(payload, local, log=emit)
    except Exception as exc:
        print(f"[craftland-runner] slot {index} session failed: "
              f"{type(exc).__name__}: {exc}", flush=True)
        return False
    stats = result.get("stats") or {}
    print(f"[craftland-runner] slot {index} done match={result.get('match_id')} "
          f"server={result.get('server')} room={result.get('room_code')} "
          f"moves={stats.get('moves')} data={stats.get('data_packets')}",
          flush=True)
    return True


async def main() -> int:
    payload = _read_payload()
    try:
        from craftland.session import Settings
    except Exception as exc:
        fail(f"craftland import failed: {type(exc).__name__}: {exc}")

    indices = payload.get("slots") or []
    if not isinstance(indices, list):
        fail("slots must be a list")
    selected = _selected_slots(indices)
    if not selected:
        fail("no valid accounts selected")
    if MAX_PARALLEL and len(selected) > MAX_PARALLEL:
        fail(f"too many accounts selected (max {MAX_PARALLEL})")

    try:
        minutes = float(payload.get("minutes", 15))
    except (TypeError, ValueError):
        fail("minutes must be a number")
    if not 0.2 <= minutes <= 240:
        fail("minutes must be between 0.2 and 240")

    movement = str(payload.get("movement") or "idle")
    if movement not in ("idle", "walk"):
        fail("movement must be idle or walk")

    cfg = Settings(
        search_code=str(payload.get("search_code") or "").strip(),
        room_code=str(payload.get("room_code") or "").strip(),
        room_name=str(payload.get("room_name") or "").strip(),
        movement=movement,
        match_seconds=minutes * 60.0,
        dump_dir=str(payload.get("dump") or "").strip(),
    )
    from craftland import template
    if not cfg.search_code:
        cfg.search_code = template.DEFAULT_SEARCH_CODE

    print(f"[craftland-runner] joining {len(selected)} account(s) "
          f"code={cfg.search_code} movement={movement} "
          f"for {minutes:g} min", flush=True)
    results = await asyncio.gather(
        *(_run_slot(index, record, cfg) for index, record in selected),
        return_exceptions=True)
    ok = 0
    for value in results:
        if isinstance(value, Exception):
            print(f"[craftland-runner] unexpected: {type(value).__name__}: "
                  f"{value}", flush=True)
        elif value:
            ok += 1
    print(f"[craftland-runner] finished {ok}/{len(selected)} session(s)",
          flush=True)
    return 0 if ok == len(selected) else 1


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("[craftland-runner] interrupted", flush=True)
        raise SystemExit(130)
