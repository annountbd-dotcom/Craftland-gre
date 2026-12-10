#!/usr/bin/env python3
"""MIDX Panel — web control surface for the BR Rank stack.

Stdlib-only HTTP server. Manages:
  * accounts (src/accs.txt)          — list / import / delete / export
  * guest account generation         — subprocess: src/generate_accounts.py
  * BR ranked matches                — subprocess: web/runner.py -> src/main.py
  * live logs over SSE

The original sources in src/ are never modified. Everything runs as child
processes so the protected engine stays isolated.
"""
from __future__ import annotations

import base64
import hmac
import json
import mimetypes
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
SRC = ROOT / "src"
ACCS = SRC / "accs.txt"
STATIC = BASE / "static"

sys.path.insert(0, str(SRC))
sys.path.insert(0, str(BASE))
from shared_accounts import append_account, load_accounts  # noqa: E402
from tracker import Tracker  # noqa: E402

TRACKER = Tracker(ROOT / ".state" / "craftland_tracker.json")

VERSION = "1.0"
HOST = os.environ.get("PANEL_HOST", "127.0.0.1")
PORT = int(os.environ.get("PANEL_PORT")
           or os.environ.get("PORT")
           or "8787")
AUTH_USER = os.environ.get("PANEL_USER", "")
AUTH_PASS = os.environ.get("PANEL_PASS", "")

REGION_LIST = ["IND", "ID", "TH", "ME", "EUROPE", "VN", "BD", "PK", "TW",
               "RU", "NA", "SAC", "BR", "SG", "US"]

FIELDS = ("uid", "pass", "name", "region", "open_id", "access_token", "jwt",
          "ingame_id", "game_url", "platform")

DEP_MODULES = {
    "httpx": "httpx",
    "google-play-scraper": "google_play_scraper",
    "pycryptodome": "Crypto",
    "protobuf-decoder": "protobuf_decoder",
    "protobuf": "google.protobuf",
    "requests": "requests",
    "aiohttp": "aiohttp",
    "urllib3": "urllib3",
}

LOG_BUFFER: deque = deque(maxlen=4000)
_log_lock = threading.Lock()
_log_seq = 0


def now() -> float:
    return round(time.time(), 3)


def publish(event: dict) -> None:
    global _log_seq
    with _log_lock:
        _log_seq += 1
        seq = _log_seq
    if event.get("type") == "log":
        event["seq"] = seq
        with _log_lock:
            LOG_BUFFER.append(event)
    hub.broadcast(event)


# ---------------------------------------------------------------- SSE hub
class Hub:
    def __init__(self) -> None:
        self._clients: set[queue.Queue] = set()
        self._lock = threading.Lock()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=4000)
        with self._lock:
            self._clients.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._clients.discard(q)

    def broadcast(self, event: dict) -> None:
        data = json.dumps(event, ensure_ascii=False)
        with self._lock:
            dead = []
            for q in self._clients:
                try:
                    q.put_nowait(data)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self._clients.discard(q)


hub = Hub()


# ---------------------------------------------------------------- accounts
def parse_record(line: str):
    """Parse one accs.txt line; None when malformed."""
    raw = line.strip()
    if not raw:
        return None
    try:
        if raw.startswith("{"):
            rec = json.loads(raw)
            if not isinstance(rec, dict):
                return None
        else:
            parts = raw.split("|")
            if len(parts) < 9:
                return None
            rec = dict(zip(FIELDS, parts + ["4"] * max(0, 10 - len(parts))))
        uid = str(rec.get("uid") or "").strip()
        if not uid:
            return None
        rec["uid"] = uid
        try:
            rec["ingame_id"] = int(rec.get("ingame_id") or 0)
        except (TypeError, ValueError):
            rec["ingame_id"] = 0
        return rec
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def read_slots() -> list[dict]:
    """Nonblank lines as ordered slots (mirrors preserve_slots indexing)."""
    slots: list[dict] = []
    if not ACCS.exists():
        return slots
    with ACCS.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            slots.append({"index": len(slots) + 1, "raw": line.strip(),
                          "rec": parse_record(line)})
    return slots


def public_account(slot: dict) -> dict:
    rec = slot["rec"] or {}
    return {
        "index": slot["index"],
        "valid": slot["rec"] is not None,
        "uid": rec.get("uid", ""),
        "name": rec.get("name") or "Guest",
        "region": (rec.get("region") or "IND").upper(),
        "ingame_id": rec.get("ingame_id", 0),
        "has_token": bool(rec.get("access_token") or rec.get("pass")),
    }


def build_squads(slots: list[dict]) -> list[dict]:
    squads = []
    for pos, start in enumerate(range(0, len(slots), 4), 1):
        chunk = slots[start:start + 4]
        members = [public_account(s) for s in chunk]
        regions = {m["region"] for m in members if m["valid"]}
        reasons = []
        valid = [m for m in members if m["valid"]]
        if len(valid) < 2:
            reasons.append("needs 2-4 accounts")
        if len(regions) > 1:
            reasons.append("mixed regions")
        uids = [m["uid"] for m in valid]
        if len(uids) != len(set(uids)):
            reasons.append("duplicate uid")
        squads.append({
            "squad": pos,
            "members": members,
            "indices": [s["index"] for s in chunk],
            "region": next(iter(regions), ""),
            "ready": not reasons,
            "issues": reasons,
        })
    return squads


def region_counts(slots: list[dict]) -> list[dict]:
    counts: dict[str, int] = {}
    for slot in slots:
        rec = slot["rec"]
        if not rec:
            continue
        region = (rec.get("region") or "IND").upper()
        counts[region] = counts.get(region, 0) + 1
    return [{"region": k, "count": v}
            for k, v in sorted(counts.items(), key=lambda kv: -kv[1])]


def write_slots(keep: list[dict]) -> None:
    tmp = ACCS.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for slot in keep:
            f.write(slot["raw"] + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ACCS)


# ---------------------------------------------------------------- jobs
class Manager:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.kind: str | None = None
        self.started_at: float | None = None
        self.meta: dict = {}
        self.last: dict | None = None

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def state(self) -> dict:
        active = self.running()
        return {
            "running": active,
            "kind": self.kind if active else None,
            "started_at": self.started_at if active else None,
            "meta": self.meta if active else {},
            "last": self.last,
        }

    def start(self, kind: str, argv: list[str], stdin_data: str = "", meta: dict | None = None) -> None:
        with self.lock:
            if self.running():
                raise RuntimeError("A job is already running")
            env = dict(os.environ)
            env["PYTHONUNBUFFERED"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            env.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
            proc = subprocess.Popen(
                argv, cwd=str(SRC), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, env=env, start_new_session=True,
            )
            self.proc = proc
            self.kind = kind
            self.started_at = time.time()
            self.meta = meta or {}
        publish({"type": "job", "job": self.state()})
        publish({"type": "log", "source": kind, "ts": now(),
                 "line": "> " + " ".join(argv[1:])})
        try:
            if stdin_data:
                proc.stdin.write(stdin_data)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        threading.Thread(target=self._reader, args=(proc, kind), daemon=True).start()
        threading.Thread(target=self._waiter, args=(proc, kind), daemon=True).start()

    def _reader(self, proc: subprocess.Popen, kind: str) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            marker = line.find("__TRACK__")
            if marker >= 0:
                try:
                    event = json.loads(line[marker + len("__TRACK__"):])
                except ValueError:
                    continue
                TRACKER.apply(event)
                publish({"type": "tracker", "tracker": TRACKER.payload()})
                continue
            publish({"type": "log", "source": kind, "ts": now(),
                     "line": line.rstrip("\r\n")})
        proc.stdout.close()

    def _waiter(self, proc: subprocess.Popen, kind: str) -> None:
        code = proc.wait()
        with self.lock:
            if self.proc is proc:
                self.proc = None
            self.last = {"kind": kind, "code": code, "ended_at": time.time()}
        publish({"type": "log", "source": kind, "ts": now(),
                 "line": f"[{kind}] process exited ({code})"})
        publish({"type": "job", "job": self.state()})
        if kind in ("matches", "generate"):
            publish({"type": "accounts", "accounts": accounts_payload()})
        if kind == "craftland":
            publish({"type": "tracker",
                     "tracker": TRACKER.clear_live()})

    def stop(self) -> bool:
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return False
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
        except (ProcessLookupError, PermissionError):
            try:
                proc.terminate()
            except ProcessLookupError:
                return False
        publish({"type": "log", "source": self.kind or "job", "ts": now(),
                 "line": "[panel] stop requested - sending SIGINT"})

        def escalate() -> None:
            try:
                proc.wait(timeout=10)
                return
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                return
            try:
                proc.wait(timeout=5)
                return
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

        threading.Thread(target=escalate, daemon=True).start()
        return True


manager = Manager()


# ---------------------------------------------------------------- deps
def deps_status() -> dict:
    import importlib.util
    missing = []
    for dist, mod in DEP_MODULES.items():
        try:
            if importlib.util.find_spec(mod) is None:
                missing.append(dist)
        except (ImportError, ValueError, ModuleNotFoundError):
            missing.append(dist)
    return {"ok": not missing, "missing": missing}


def accounts_payload() -> dict:
    slots = read_slots()
    return {
        "accounts": [public_account(s) for s in slots],
        "squads": build_squads(slots),
        "regions": region_counts(slots),
        "total": len(slots),
    }


def state_payload() -> dict:
    payload = accounts_payload()
    payload.update({
        "job": manager.state(),
        "deps": deps_status(),
        "regions_available": REGION_LIST,
        "version": VERSION,
        "src": str(SRC),
        "tracker": TRACKER.payload(),
    })
    return payload


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "MidxPanel/" + VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # keep console quiet
        pass

    # -- helpers
    def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode())

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def _err(self, code: int, msg: str) -> None:
        self._json({"ok": False, "error": msg}, code)

    def _authorized(self) -> bool:
        """Optional HTTP Basic auth (PANEL_USER / PANEL_PASS).

        The browser caches these credentials for the origin, so the SSE
        stream (EventSource) also authenticates after the first page load.
        """
        if not AUTH_USER:
            return True
        header = self.headers.get("Authorization", "")
        user = pw = ""
        if header.startswith("Basic "):
            try:
                raw = base64.b64decode(header[6:].strip()).decode("utf-8")
                user, _, pw = raw.partition(":")
            except (ValueError, UnicodeDecodeError):
                user = pw = ""
        if (hmac.compare_digest(user, AUTH_USER)
                and hmac.compare_digest(pw, AUTH_PASS)):
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="FF Panel"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    # -- routing
    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/healthz":
            self._json({"ok": True})
            return
        if not self._authorized():
            return
        if path == "/api/state":
            self._json(state_payload())
        elif path == "/api/accounts":
            self._json(accounts_payload())
        elif path == "/api/history":
            with _log_lock:
                items = list(LOG_BUFFER)
            self._json({"logs": items})
        elif path == "/api/export/accs":
            data = ACCS.read_bytes() if ACCS.exists() else b""
            self._send(200, data, "text/plain; charset=utf-8")
        elif path == "/api/stream":
            self._stream()
        else:
            self._static(path)

    def _static(self, path: str) -> None:
        if path in ("/", ""):
            path = "/index.html"
        rel = path.lstrip("/")
        if ".." in rel.split("/"):
            self._err(403, "forbidden")
            return
        target = (STATIC / rel).resolve()
        if not str(target).startswith(str(STATIC.resolve())) or not target.is_file():
            self._err(404, "not found")
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        data = target.read_bytes()
        self._send(200, data, ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))

    def _stream(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        q = hub.subscribe()
        try:
            hello = {"type": "hello", "job": manager.state(),
                     "accounts": accounts_payload(), "deps": deps_status(),
                     "version": VERSION, "tracker": TRACKER.payload()}
            self.wfile.write(b"data: " + json.dumps(hello, ensure_ascii=False).encode() + b"\n\n")
            with _log_lock:
                backlog = list(LOG_BUFFER)[-300:]
            for item in backlog:
                self.wfile.write(b"data: " + json.dumps(item, ensure_ascii=False).encode() + b"\n\n")
            self.wfile.flush()
            while True:
                try:
                    payload = q.get(timeout=20)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(b"data: " + payload.encode() + b"\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            hub.unsubscribe(q)

    def do_POST(self) -> None:
        if not self._authorized():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/accounts/import":
            self._import_accounts()
        elif path == "/api/accounts/add-guest":
            self._add_guest()
        elif path == "/api/accounts/delete":
            self._delete_accounts()
        elif path == "/api/generate":
            self._generate()
        elif path == "/api/run":
            self._run_matches()
        elif path == "/api/craftland":
            self._run_craftland()
        elif path == "/api/stop":
            self._json({"ok": manager.stop()})
        elif path == "/api/install-deps":
            self._install_deps()
        else:
            self._err(404, "not found")

    # -- endpoints
    def _import_accounts(self) -> None:
        body = self._read_json()
        text = str(body.get("text") or "")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines:
            self._err(400, "nothing to import")
            return
        imported, skipped = [], []
        for line in lines:
            rec = parse_record(line)
            if not rec:
                skipped.append(line[:40])
                continue
            try:
                append_account(rec, str(ACCS))
                imported.append(rec.get("uid"))
            except ValueError as exc:
                skipped.append(f"{rec.get('uid')}: {exc}")
            except (OSError, TypeError) as exc:
                skipped.append(f"{rec.get('uid')}: {type(exc).__name__}")
        payload = accounts_payload()
        payload.update({"ok": True, "imported": len(imported), "skipped": skipped})
        publish({"type": "accounts", "accounts": accounts_payload()})
        self._json(payload)

    def _add_guest(self) -> None:
        body = self._read_json()
        uid = str(body.get("uid") or "").strip()
        password = str(body.get("password") or "").strip()
        region = str(body.get("region") or "IND").strip().upper()
        if not uid or not (3 <= len(uid) <= 40) or not uid.isalnum():
            self._err(400, "guest ID must be 3-40 letters/digits")
            return
        if not password or not (6 <= len(password) <= 128):
            self._err(400, "password must be 6-128 characters")
            return
        if any(c in password for c in "|\r\n"):
            self._err(400, "password contains an invalid character")
            return
        if region not in REGION_LIST:
            self._err(400, "unknown region")
            return
        for slot in read_slots():
            rec = slot["rec"] or {}
            if str(rec.get("uid") or "") == uid:
                self._err(409, f"guest ID {uid} already exists in accs.txt")
                return

        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
        payload = json.dumps({"uid": uid, "password": password,
                              "region": region}, ensure_ascii=False)
        try:
            proc = subprocess.run(
                [sys.executable, "-u", str(BASE / "guest_login.py")],
                input=payload + "\n", capture_output=True, text=True,
                timeout=150, env=env, cwd=str(BASE),
            )
        except subprocess.TimeoutExpired:
            self._err(504, "guest login timed out")
            return
        output = (proc.stdout or "") + (proc.stderr or "")
        record = None
        for line in output.splitlines():
            if line.startswith("__RESULT__"):
                try:
                    record = json.loads(line[len("__RESULT__"):])
                except json.JSONDecodeError:
                    record = None
                break
        if proc.returncode != 0 or not isinstance(record, dict):
            tail = [ln.strip() for ln in output.splitlines() if ln.strip()]
            reason = tail[-1] if tail else "guest login failed"
            self._err(400, reason[:240])
            return
        try:
            append_account(record, str(ACCS))
        except ValueError as exc:
            self._err(409, str(exc))
            return
        except (OSError, TypeError) as exc:
            self._err(500, f"{type(exc).__name__}: {exc}")
            return
        payload = accounts_payload()
        slot_number = next((s["index"] for s in read_slots()
                            if str((s["rec"] or {}).get("uid") or "") == str(record.get("uid"))), None)
        payload.update({"ok": True, "added": str(record.get("uid")),
                        "slot": slot_number})
        publish({"type": "accounts", "accounts": accounts_payload()})
        self._json(payload)

    def _delete_accounts(self) -> None:
        body = self._read_json()
        indices = body.get("indices") or []
        if not isinstance(indices, list) or not indices:
            self._err(400, "indices required")
            return
        try:
            drop = {int(i) for i in indices}
        except (TypeError, ValueError):
            self._err(400, "indices must be integers")
            return
        slots = read_slots()
        keep = [s for s in slots if s["index"] not in drop]
        write_slots(keep)
        payload = accounts_payload()
        payload.update({"ok": True, "deleted": len(slots) - len(keep)})
        publish({"type": "accounts", "accounts": accounts_payload()})
        self._json(payload)

    def _generate(self) -> None:
        body = self._read_json()
        try:
            count = int(body.get("count"))
        except (TypeError, ValueError):
            self._err(400, "count must be an integer")
            return
        if not 1 <= count <= 500:
            self._err(400, "count must be 1-500")
            return
        prefix = str(body.get("prefix") or "vai").strip()[:24] or "vai"
        region = str(body.get("region") or "IND").strip().upper()
        if region not in REGION_LIST:
            self._err(400, "unknown region")
            return
        if not (BASE / "guest_gen.py").is_file():
            self._err(500, "guest_gen.py missing")
            return
        try:
            manager.start(
                "generate",
                [sys.executable, "-u", str(BASE / "guest_gen.py")],
                stdin_data=json.dumps({"count": count, "prefix": prefix,
                                       "region": region,
                                       "concurrency": 4}) + "\n",
                meta={"count": count, "prefix": prefix, "region": region},
            )
        except RuntimeError as exc:
            self._err(409, str(exc))
            return
        self._json({"ok": True, "count": count})

    def _run_matches(self) -> None:
        body = self._read_json()
        try:
            rounds = int(body.get("rounds"))
        except (TypeError, ValueError):
            self._err(400, "rounds must be an integer")
            return
        if not 1 <= rounds <= 10000:
            self._err(400, "rounds must be 1-10000")
            return
        squads = body.get("squads")
        if squads is not None and not isinstance(squads, list):
            self._err(400, "squads must be a list")
            return
        slots = read_slots()
        if not slots:
            self._err(400, "accs.txt is empty - generate or import accounts first")
            return
        all_squads = build_squads(slots)
        if not squads:
            chosen = [s for s in all_squads]
        else:
            wanted = {int(s) for s in squads if str(s).isdigit()}
            chosen = [s for s in all_squads if s["squad"] in wanted]
        indices = sorted({i for s in chosen for i in s["indices"]})
        if not indices:
            self._err(400, "no squads selected")
            return
        if not any(s["ready"] for s in chosen):
            self._err(400, "no selected squad is ready (need 2+ same-region unique accounts)")
            return
        try:
            manager.start(
                "matches",
                [sys.executable, "-u", str(BASE / "runner.py")],
                stdin_data=json.dumps({"rounds": rounds, "indices": indices}) + "\n",
                meta={"rounds": rounds, "squads": [s["squad"] for s in chosen],
                      "accounts": len(indices)},
            )
        except RuntimeError as exc:
            self._err(409, str(exc))
            return
        self._json({"ok": True})

    def _run_craftland(self) -> None:
        body = self._read_json()
        slots = body.get("slots")
        if not isinstance(slots, list):
            slots = []
        try:
            indices = {int(s) for s in slots}
        except (TypeError, ValueError):
            self._err(400, "slots must be integers")
            return

        # Manual IDs: accept saved UID / in-game ID / slot number, so the same
        # run can be started without ticking the account list.
        manual = body.get("ids")
        if isinstance(manual, str):
            tokens = [t for t in manual.replace(",", " ").split() if t]
        elif isinstance(manual, list):
            tokens = [str(t).strip() for t in manual if str(t).strip()]
        else:
            tokens = []
        if tokens:
            lookup: dict[str, list[int]] = {}
            for slot in read_slots():
                rec = slot["rec"] or {}
                keys = {str(slot["index"]), f"#{slot['index']}"}
                if rec.get("uid"):
                    keys.add(str(rec["uid"]))
                if rec.get("ingame_id"):
                    keys.add(str(rec["ingame_id"]))
                for key in keys:
                    lookup.setdefault(key, []).append(slot["index"])
            unresolved = []
            for token in tokens:
                found = lookup.get(token) or lookup.get(token.lower())
                if not found:
                    unresolved.append(token)
                    continue
                indices.update(found)
            if unresolved:
                self._err(400, "ID not found in accs.txt: "
                               + ", ".join(unresolved[:5]))
                return

        indices = sorted(indices)
        if not indices:
            self._err(400, "select an account or enter a manual ID")
            return
        available = {s["index"] for s in read_slots()}
        if any(i not in available for i in indices):
            self._err(400, "one or more selected slots no longer exist")
            return
        search_code = str(body.get("search_code") or "").strip()
        if len(search_code) > 80 or any(c in search_code for c in "\r\n"):
            self._err(400, "invalid search code")
            return
        room_code = str(body.get("room_code") or "").strip()
        room_name = str(body.get("room_name") or "").strip()
        if len(room_code) > 80 or len(room_name) > 120:
            self._err(400, "room code/name too long")
            return
        try:
            minutes = float(body.get("minutes", 15))
        except (TypeError, ValueError):
            self._err(400, "minutes must be a number")
            return
        if not 0.2 <= minutes <= 240:
            self._err(400, "minutes must be between 0.2 and 240")
            return
        movement = str(body.get("movement") or "idle")
        if movement not in ("idle", "walk"):
            self._err(400, "movement must be idle or walk")
            return
        payload = {
            "slots": indices, "search_code": search_code,
            "room_code": room_code, "room_name": room_name,
            "minutes": minutes, "movement": movement,
        }
        try:
            manager.start(
                "craftland",
                [sys.executable, "-u", str(BASE / "craftland_runner.py")],
                stdin_data=json.dumps(payload, ensure_ascii=False) + "\n",
                meta={"accounts": len(indices), "minutes": minutes,
                      "movement": movement, "search_code": search_code},
            )
        except RuntimeError as exc:
            self._err(409, str(exc))
            return
        self._json({"ok": True})

    def _install_deps(self) -> None:
        if not (SRC / "requirements.txt").is_file():
            self._err(500, "requirements.txt missing")
            return
        try:
            manager.start(
                "deps",
                [sys.executable, "-u", "-m", "pip", "install",
                 "--disable-pip-version-check", "-r", "requirements.txt"],
                meta={"step": "pip install"},
            )
        except RuntimeError as exc:
            self._err(409, str(exc))
            return
        self._json({"ok": True})


def main() -> None:
    if not SRC.is_dir():
        raise SystemExit(f"src/ not found at {SRC}")
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    print(f"MIDX Panel {VERSION} -> http://{HOST}:{PORT}")
    print(f"  src: {SRC}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
