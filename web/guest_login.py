#!/usr/bin/env python3
"""Verify a guest UID/password through the engine and print an accs.txt record.

Reads one JSON line from stdin::

    {"uid": "8547998673", "password": "...", "region": "IND"}

Prints engine logs on stdout and one final line prefixed with ``__RESULT__``
containing the normalised account record as JSON.  Exit code 2 means the
login failed; the server turns that into an HTTP 400 with the last message.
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


async def main() -> int:
    try:
        payload = json.loads(sys.stdin.readline())
    except (json.JSONDecodeError, OSError):
        print("[guest-login] bad JSON payload", flush=True)
        return 2
    uid = str(payload.get("uid") or "").strip()
    password = str(payload.get("password") or "").strip()
    region = str(payload.get("region") or "IND").strip().upper()
    if not uid or not password:
        print("[guest-login] guest UID and password are required", flush=True)
        return 2

    try:
        from craftland.client import login_account
        ad = await login_account(uid=uid, password=password,
                                 access_token="", region=region)
    except Exception as exc:
        print(f"[guest-login] login failed: {type(exc).__name__}: {exc}",
              flush=True)
        return 2
    if not ad:
        print("[guest-login] engine returned no account data", flush=True)
        return 2

    def text(key: str) -> str:
        value = ad.get(key)
        if value is None:
            return ""
        if isinstance(value, (bytes, bytearray)):
            return bytes(value).hex()
        return str(value)

    record = {
        "uid": text("uid") or uid,
        "pass": password,
        "name": text("nickname") or text("name") or "",
        "region": (text("region") or region).upper(),
        "open_id": text("open_id"),
        "access_token": text("access_token"),
        "jwt": text("token") or text("jwt"),
        "ingame_id": text("account_id"),
        "game_url": text("server_url"),
        "platform": 4,
    }
    if not record["ingame_id"]:
        print("[guest-login] login did not return an account_id", flush=True)
        return 2
    print("__RESULT__" + json.dumps(record, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        raise SystemExit(130)
