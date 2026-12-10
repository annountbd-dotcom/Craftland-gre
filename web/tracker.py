"""Persistent Craftland match tracker.

The Craftland runner prints machine-readable lines::

    __TRACK__{"event": "match_start", "account": 123, "match": 456, ...}

``JobManager`` feeds them here.  Totals survive panel restarts; live entries
are rebuilt per job because a restarted panel cannot own old sessions.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path


class Tracker:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.total_matches = 0
        self.total_sessions = 0
        self.live: dict[str, dict] = {}
        self._load()

    # ------------------------------------------------------------- storage
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        try:
            self.total_matches = max(0, int(data.get("total_matches") or 0))
            self.total_sessions = max(0, int(data.get("total_sessions") or 0))
        except (TypeError, ValueError):
            pass

    def _save(self) -> None:
        payload = {
            "total_matches": self.total_matches,
            "total_sessions": self.total_sessions,
            "updated_at": int(time.time()),
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    # -------------------------------------------------------------- events
    def apply(self, event: dict) -> dict:
        if not isinstance(event, dict):
            return self.payload()
        kind = str(event.get("event") or "")
        account = str(event.get("account") or "")
        if kind == "match_start" and account:
            with self.lock:
                self.live[account] = {
                    "account": account,
                    "name": str(event.get("name") or account),
                    "match": str(event.get("match") or ""),
                    "room": str(event.get("room") or ""),
                    "started_at": float(event.get("started")
                                        or time.time()),
                    "moves": 0,
                }
                self.total_sessions += 1
                self._save()
        elif kind == "match_end" and account:
            with self.lock:
                self.live.pop(account, None)
                self.total_matches += 1
                self._save()
        elif kind == "finished" and account:
            with self.lock:
                if self.live.pop(account, None) is not None:
                    self._save()
        return self.payload()

    def clear_live(self) -> dict:
        with self.lock:
            if self.live:
                self.live.clear()
                self._save()
        return self.payload()

    # ------------------------------------------------------------- payload
    def payload(self) -> dict:
        with self.lock:
            now = time.time()
            live = []
            for item in self.live.values():
                row = dict(item)
                row["elapsed"] = max(0, int(now - row["started_at"]))
                live.append(row)
            live.sort(key=lambda r: r["name"].lower())
            return {
                "total_matches": self.total_matches,
                "total_sessions": self.total_sessions,
                "live": live,
                "live_count": len(live),
            }
