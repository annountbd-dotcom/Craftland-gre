"""Account login bridge and Craftland runner.

Login is delegated to the existing, unmodified engine module ``nggl_core``
(imported from ``src/``).  When dependencies are not installed the caller can
pass a pre-authenticated JSON record instead; no source file is touched.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from .session import LobbySearch, MatchInfo, SessionStats, Settings, UdpMatch


def _bytes16(value, name: str) -> bytes:
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
    elif isinstance(value, str):
        text = value.strip()
        if len(text) == 32:
            raw = bytes.fromhex(text)
        else:
            raw = text.encode("utf-8")
    else:
        raise TypeError(f"{name} is not bytes or text")
    if len(raw) != 16:
        raise ValueError(f"{name} must be 16 bytes, got {len(raw)}")
    return raw


def _load_slot(slot: int) -> dict:
    from shared_accounts import load_accounts
    records = load_accounts(str(SRC / "accs.txt"), preserve_slots=True)
    if slot < 1 or slot > len(records):
        raise IndexError(f"slot {slot} out of range (1..{len(records)})")
    record = records[slot - 1]
    if not isinstance(record, dict):
        raise ValueError(f"slot {slot} is not a valid account")
    return record


async def login_account(*, uid: str = "", password: str = "",
                        access_token: str = "", region: str = "IND") -> dict:
    import nggl_core
    if access_token:
        ad = await nggl_core.process_account_token(access_token, region)
    elif uid and password:
        ad = await nggl_core.process_account_uid_pass(uid, password, region)
    else:
        raise ValueError("login needs uid+password or an access token")
    if not ad:
        raise RuntimeError("engine login failed; check the printed login stage")
    return ad


def load_login_json(path: str) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("login JSON must be an object")
    return data


def adapter_from_record(record: dict, cfg: Settings) -> dict:
    """Normalise a pre-authenticated record into the engine's ``ad`` shape."""
    account_id = record.get("account_id") or record.get("ingame_id")
    token = record.get("token") or record.get("jwt")
    key = record.get("aes_ak") or record.get("aes_key_hex") or record.get("key")
    iv = record.get("iv_i") or record.get("aes_iv_hex") or record.get("iv")
    address = (record.get("functional_addrs") or record.get("game_url")
               or record.get("address"))
    if not account_id or not token or not key or not iv or not address:
        raise ValueError("login JSON needs account_id, token, aes_ak, iv_i "
                         "and functional_addrs")
    return {
        "account_id": int(account_id),
        "token": str(token),
        "aes_ak": _bytes16(key, "aes_ak"),
        "iv_i": _bytes16(iv, "iv_i"),
        "functional_addrs": str(address),
        "region": str(record.get("region") or cfg.region),
        "server_time": record.get("server_time"),
        "client_version": str(record.get("client_version") or ""),
        "nickname": record.get("nickname", ""),
    }


_STAT_FIELDS = ("frames", "hello_acks", "join_steps", "data_packets",
                "unknown_encrypted", "pings", "moves", "ticks_echoed",
                "server_states")


def _merge_stats(total: SessionStats, part: SessionStats) -> None:
    for name in _STAT_FIELDS:
        setattr(total, name, getattr(total, name) + getattr(part, name))
    total.notes.extend(part.notes)
    total.ended = part.ended


def _track(log, **payload) -> None:
    """Emit a machine-readable event for the panel's match tracker."""
    try:
        log("__TRACK__" + json.dumps(payload, separators=(",", ":")))
    except Exception:
        pass


async def run_craftland(record: dict, cfg: Settings, log=print) -> dict:
    account_id = int(record["account_id"])
    token = str(record["token"])
    key = _bytes16(record["aes_ak"], "aes_ak")
    iv = _bytes16(record["iv_i"], "iv_i")
    address = str(record["functional_addrs"])
    region = str(record.get("region") or cfg.region)
    if record.get("client_version") and not cfg.client_version:
        cfg.client_version = str(record["client_version"])
    if cfg.client_version in ("", "auto"):
        cfg.client_version = record.get("client_version") or "1.134.21"

    log(f"[craftland] account={account_id} region={region} "
        f"lobby={address}")

    import copy
    import time as _time

    deadline = _time.monotonic() + max(5.0, cfg.match_seconds)
    total = SessionStats()
    sessions = 0
    last: MatchInfo | None = None
    attempts = 0
    search_failures = 0
    while True:
        remaining = deadline - _time.monotonic()
        if remaining < 5.0:
            break
        local = copy.copy(cfg)
        local.match_seconds = remaining
        if attempts:
            # A failed/queued search should not eat the whole budget.
            local.search_timeout = min(local.search_timeout, 30.0)
        attempts += 1
        search = LobbySearch(local, account_id, token, key, iv, address,
                             region, server_time=record.get("server_time"),
                             log=log)
        try:
            info: MatchInfo = await search.search()
        except asyncio.CancelledError:
            await search.close()
            raise
        except Exception as exc:
            await search.close()
            if sessions == 0:
                raise
            search_failures += 1
            log(f"[craftland] rejoin search failed "
                f"({search_failures}/3): {type(exc).__name__}: {exc}")
            if search_failures >= 3:
                log("[craftland] giving up: no room accepted 3 searches")
                break
            delay = min(5.0, max(0.0, deadline - _time.monotonic()))
            if delay <= 0:
                break
            await asyncio.sleep(delay)
            continue
        if not info.match_id:
            info.match_id = int(record.get("match_id") or 0)
        if not info.match_id:
            await search.close()
            if sessions == 0:
                raise ValueError("match id missing from the 0e00 f4=16 frame")
            log("[craftland] rejoin got no match id; retrying")
            continue

        sessions += 1
        search_failures = 0
        last = info
        log(f"[craftland] session {sessions}: match={info.match_id} "
            f"room={info.room_code}")
        _track(log, event="match_start", account=account_id,
               name=record.get("nickname") or str(account_id),
               match=info.match_id, room=info.room_code,
               started=_time.time())
        match = UdpMatch(local, info, account_id, log=log)
        keepalive = asyncio.create_task(search.keepalive())
        try:
            stats = await match.run()
        finally:
            keepalive.cancel()
            try:
                await keepalive
            except asyncio.CancelledError:
                pass
            await search.close()
        _merge_stats(total, stats)
        _track(log, event="match_end", account=account_id,
               match=info.match_id, ended=stats.ended or "timeout",
               moves=stats.moves, data=stats.data_packets)

        if not cfg.auto_rejoin:
            break
        if sessions > 1 and stats.ended in ("", "timeout"):
            # Repeated silent timeouts suggest the server no longer accepts
            # this room; do not hammer it.
            if total.moves == 0:
                break
        pause = min(cfg.rejoin_delay, max(0.0, deadline - _time.monotonic()))
        if pause <= 0:
            break
        log(f"[craftland] match ended ({stats.ended or 'timeout'}); "
            f"rejoining in {pause:.0f}s")
        await asyncio.sleep(pause)

    if last is None:
        raise TimeoutError("no Craftland session started before the deadline")
    log(f"[craftland] finished {sessions} session(s): "
        f"moves={total.moves} pings={total.pings} "
        f"data={total.data_packets} states={total.server_states}")
    _track(log, event="finished", account=account_id, sessions=sessions)
    return {
        "account_id": account_id,
        "match_id": last.match_id,
        "server": last.server,
        "room_code": last.room_code,
        "room_name": last.room_name,
        "sessions": sessions,
        "stats": total.__dict__,
    }
