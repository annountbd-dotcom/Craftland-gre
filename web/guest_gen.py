#!/usr/bin/env python3
"""Headless bridge to the uploaded guest-ID generator (``app.py``).

The original upload is never modified.  This wrapper imports it in place,
sets its region globals the same way the interactive menu does, and calls
``generate_one`` for each requested account.  Every successful account is
appended to ``src/accs.txt`` in the panel's pipe format, so the panel picks it
up automatically.

stdin JSON::

    {"count": 2, "region": "IND", "prefix": "vai", "concurrency": 8}

Notes
-----
* The upload's old SDK user-agent gets HTTP 429 from Garena right now; a
  current one is injected before generating.
* Garena rate-limits ``guest:register`` per public IP after roughly ten
  accounts, so registrations are farmed through rotating public proxies in
  parallel.  Token/MajorLogin/bio still run from this device.
* The 5-minute TCP "keep online" bot from the original script is disabled:
  the job process exits after generating, so it would die immediately.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import queue
import random
import shutil
import string
import sys
import tempfile
import threading
import time as _time
import warnings
from pathlib import Path

import requests
from urllib3.exceptions import InsecureRequestWarning

warnings.simplefilter("ignore", InsecureRequestWarning)

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
SRC = ROOT / "src"
for path in (str(ROOT), str(SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

DEFAULT_APP = Path(
    "/data/user/0/ai.antigem/files/home/.antigem/uploads/"
    "8d4e785b8e0e452a/app.py"
)
BUNDLED_APP = ROOT / "app.py"
WORKING_UA = "GarenaMSDK/4.0.42(OnePlus 11;Android 13;en;US;)"


def generator_path() -> Path:
    """Bundled ``app.py`` first, then the local upload (dev machine)."""
    env = os.environ.get("GUEST_GEN_APP")
    if env:
        return Path(env)
    if BUNDLED_APP.is_file():
        return BUNDLED_APP
    return DEFAULT_APP


def temp_root() -> Path:
    env = os.environ.get("GUEST_GEN_TMP")
    return Path(env) if env else Path(tempfile.gettempdir())

PROXY_SOURCES = (
    "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http"
    "&timeout=3500&country=all&ssl=yes&anonymity=elite",
    "https://raw.githubusercontent.com/TheSpeedX/SOCKS-List/master/http.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
)


class ProxyRegistrar:
    """Create guest registrations through rotating public proxies.

    Garena rate-limits ``guest:register`` per public IP after roughly ten
    accounts.  The upload has a proxy pool, but it probes serially with long
    timeouts, so a batch stalls.  Here a pool of background threads probes
    proxies in parallel; every genuine Garena ``200`` yields a real
    ``(uid, password)`` that ``generate_one`` picks up and turns into a full
    account through the normal token/login flow.
    """

    def __init__(self, module: object, workers: int, target) -> None:
        self.module = module
        self.target = target            # callable -> max registrations
        self.workers = max(1, workers)
        self.stop = threading.Event()
        self.fetch_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.seen: set[str] = set()
        self.proxy_q: queue.Queue[str] = queue.Queue()
        self.acc_q: queue.Queue[tuple[str, str]] = queue.Queue()
        self.last_fetch = 0.0
        self.produced = 0
        self.consumed = 0
        self.probes = 0
        self.hits = 0
        self.last_notice = 0.0
        self.threads: list[threading.Thread] = []

    # -- proxy pool ---------------------------------------------------
    def _fetch(self, force: bool = False) -> None:
        with self.fetch_lock:
            now = _time.time()
            if not force and now - self.last_fetch < 25:
                return
            self.last_fetch = now
            fresh: list[str] = []
            for src in PROXY_SOURCES:
                try:
                    r = requests.get(src, timeout=6)
                    if r.status_code != 200:
                        continue
                    for line in r.text.splitlines():
                        line = line.strip()
                        if line and ":" in line and "#" not in line:
                            fresh.append(line)
                except Exception:
                    continue
            with self.state_lock:
                new = [p for p in dict.fromkeys(fresh) if p not in self.seen]
                self.seen.update(new)
                if not new and self.seen:
                    # Every proxy was tried once; lists rotate, so allow a
                    # second pass (some proxies recover after a while).
                    new = random.sample(list(self.seen),
                                        min(120, len(self.seen)))
                random.shuffle(new)
                for proxy in new:
                    self.proxy_q.put(proxy)
                total = len(self.seen)
            if new:
                print(f"[guest-gen] proxy pool: +{len(new)} proxies "
                      f"({total} known)", flush=True)

    def _next_proxy(self, timeout: float = 2.0) -> str | None:
        try:
            return self.proxy_q.get_nowait()
        except queue.Empty:
            pass
        self._fetch()
        try:
            return self.proxy_q.get(timeout=timeout)
        except queue.Empty:
            return None

    # -- registration probe -------------------------------------------
    def _probe(self, proxy: str) -> tuple[str, str] | None:
        module = self.module
        password = module.generate_password()
        body = json.dumps({"app_id": 100067, "client_type": 2,
                           "password": password, "source": 2},
                          separators=(",", ":"))
        headers = {
            "User-Agent": module.MSDK_UA,
            "Authorization": f"Signature {module._gen_sig(body)}",
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "Host": "100067.connect.garena.com",
            "Connection": "Keep-Alive",
        }
        try:
            r = requests.post(
                "https://100067.connect.garena.com/api/v2/oauth/guest:register",
                headers=headers, data=body, timeout=5,
                proxies={"http": f"http://{proxy}",
                         "https": f"http://{proxy}"},
                verify=False)
        except Exception:
            return None
        if r.status_code != 200:
            return None
        try:
            data = r.json()
        except ValueError:
            return None                    # proxy served its own page
        uid = (data.get("data") or {}).get("uid") \
            if data.get("code") == 0 else None
        if not uid:
            return None
        uid = str(uid)
        module._PW_STASH[uid] = password
        return uid, password

    def _worker(self) -> None:
        while not self.stop.is_set():
            with self.state_lock:
                if self.produced >= self.target():
                    self.stop.wait(0.5)
                    continue
                if self.acc_q.qsize() >= self.workers + 2:
                    self.stop.wait(0.3)
                    continue
                self.probes += 1
            proxy = self._next_proxy()
            if proxy is None:
                self.stop.wait(1.0)
                continue
            result = self._probe(proxy)
            if result:
                with self.state_lock:
                    self.produced += 1
                    self.hits += 1
                self.acc_q.put(result)
            with self.state_lock:
                now = _time.time()
                if now - self.last_notice >= 30:
                    self.last_notice = now
                    done = self.consumed
                    print(f"[guest-gen] proxy scan: {self.probes} probes, "
                          f"{self.hits} accounts, {done} used", flush=True)

    def start(self) -> None:
        self._fetch(force=True)
        for _ in range(self.workers):
            thread = threading.Thread(target=self._worker, daemon=True)
            thread.start()
            self.threads.append(thread)

    def close(self) -> None:
        self.stop.set()
        with self.state_lock:
            print(f"[guest-gen] proxy scan finished: {self.probes} probes, "
                  f"{self.hits} accounts", flush=True)

    # -- replacement for app.guest_register ---------------------------
    def guest_register(self, device_id: str,
                       max_retries: int = 15) -> tuple[str | None, str | None]:
        deadline = _time.time() + 40
        while not self.stop.is_set() and _time.time() < deadline:
            try:
                uid, password = self.acc_q.get(timeout=2.5)
            except queue.Empty:
                continue
            with self.state_lock:
                self.consumed += 1
            return uid, password
        return None, None


def fail(message: str, code: int = 2) -> None:
    print(f"[guest-gen] {message}", flush=True)
    raise SystemExit(code)


def load_app() -> object:
    path = generator_path()
    if not path.is_file():
        fail(f"generator not found: {path}")
    spec = importlib.util.spec_from_file_location("guest_gen_app", path)
    if spec is None or spec.loader is None:
        fail("could not load generator module")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # missing requests/Crypto, syntax, ...
        fail(f"generator import failed: {type(exc).__name__}: {exc}")
    return module


def configure(module: object, region: str, prefix: str,
              workdir: Path) -> None:
    region = region.upper()
    module.REGION = region
    module.LANG = "en"
    module.JSON_FILE = str(workdir / "accounts.json")
    module.TXT_FILE = str(workdir / "accounts.txt")
    module.LOGIN_HOST = "loginbp.ppmainecoonghj.com"
    module.MAJOR_LOGIN_URL = f"https://{module.LOGIN_HOST}/MajorLogin"
    if region == "IND":
        module.DEFAULT_CLIENT_URL = "https://client.ind.freefiremobile.com"
        module.BIO_TEXT = "[b][FF0000]TG-@SILENT_API"
    else:
        module.REGION = "BD"
        module.DEFAULT_CLIENT_URL = "https://clientbp.ppmainecoonghj.com"
        module.BIO_TEXT = "[b][FFD700]TG-@SILENT_API"
    module.MSDK_UA = WORKING_UA
    # The original starts a 5-minute online bot per account; not useful here.
    module._connect_tcp = lambda *args, **kwargs: None
    # guest:register needs IP rotation (handled by ProxyRegistrar below);
    # the upload's slow serial proxy helper is not used for later stages.
    module.get_next_proxy = lambda: None
    module.fetch_fresh_proxies = lambda: None

    # Surface which generation stage failed instead of silent None storms.
    # Fewer inner retries keep rate-limited attempts short; the wrapper paces
    # retries with backoff instead of hammering Garena.
    last_stage = {"at": 0.0}

    def wrap(name: str, ok, max_retries: int | None = None) -> None:
        original = getattr(module, name)

        def inner(*args, **kwargs):
            if max_retries is not None:
                kwargs.setdefault("max_retries", max_retries)
            result = original(*args, **kwargs)
            if not ok(result):
                now = _time.time()
                if now - last_stage["at"] >= 120:
                    last_stage["at"] = now
                    print(f"[guest-gen] stage {name} failed", flush=True)
            return result

        setattr(module, name, inner)

    wrap("guest_token", bool, max_retries=4)
    wrap("major_register", bool, max_retries=3)
    wrap("PyL", bool)
    wrap("MajorLogin", bool, max_retries=4)
    wrap("ExtractMajorLogin", bool)
    wrap("upload_bio_sync", bool)

    if prefix:
        superscripts = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")

        def nickname() -> str:
            digits = str(random.randint(1000, 9999)).translate(superscripts)
            return f"{prefix}{digits}"

        module.generate_nickname = nickname


def accs_path() -> Path:
    return Path(os.environ.get("GUEST_GEN_ACCS") or (SRC / "accs.txt"))


def save_account(module: object, item: dict) -> int | None:
    from shared_accounts import append_account, load_accounts

    uid = str(item.get("uid") or "").strip()
    if not uid:
        return None
    record = {
        "uid": uid,
        "pass": item.get("password") or "",
        "name": item.get("name") or "",
        "region": str(item.get("region") or getattr(module, "REGION", "IND")).upper(),
        "open_id": item.get("open_id") or "",
        "access_token": item.get("access_token") or "",
        "jwt": "",
        "ingame_id": str(item.get("account_id") or ""),
        "game_url": getattr(module, "DEFAULT_CLIENT_URL", ""),
        "platform": 4,
    }
    path = accs_path()
    before = load_accounts(str(path))
    try:
        append_account(record, str(path))
    except ValueError as exc:
        print(f"[guest-gen] skip {uid}: {exc}", flush=True)
        return None
    except (OSError, TypeError) as exc:
        print(f"[guest-gen] skip {uid}: {type(exc).__name__}: {exc}",
              flush=True)
        return None
    return len(before) + 1


async def generate(module: object, count: int, concurrency: int) -> int:
    sem = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()
    state = {"attempts": 0, "ok": 0, "streak": 0}
    max_attempts = count * 10 + 30

    async def progress(status: str, data: dict | None = None) -> None:
        if status != "success" or not isinstance(data, dict):
            return
        async with lock:
            if state["ok"] >= count:
                # A parallel worker finished after the target was reached;
                # never save more accounts than the user asked for.
                print("[guest-gen] extra account skipped "
                      "(requested count already reached)", flush=True)
                return
            slot = save_account(module, data)
            state["ok"] += 1
            if state["ok"] >= count:
                # Stop farming proxies and make queued/future registrations
                # return immediately so the job ends soon after the target.
                registrar.stop.set()
            tag = f"slot {slot}" if slot else "not saved"
            print(f"[+] [{state['ok']}/{count}] game {data.get('account_id')} "
                  f"| garena {data.get('uid')} | {data.get('name')} "
                  f"| {tag}", flush=True)

    async def worker() -> None:
        while True:
            async with lock:
                if state["ok"] >= count or state["attempts"] >= max_attempts:
                    return
                state["attempts"] += 1
            try:
                await module.generate_one(sem, progress)
            except Exception as exc:
                print(f"[guest-gen] attempt failed: "
                      f"{type(exc).__name__}: {exc}", flush=True)
            if state["ok"] >= count:
                return
            # The proxy pool blocks inside guest_register until it has a
            # fresh uid; a tiny pause only stops a hot failure loop.
            await asyncio.sleep(random.uniform(0.1, 0.3))

    workers = [asyncio.create_task(worker())
               for _ in range(max(1, min(concurrency, count)))]
    registrar = ProxyRegistrar(
        module,
        workers=min(24, max(6, concurrency * 6)),
        target=lambda: count + concurrency * 2 + 6,
    )
    registrar.start()
    module.guest_register = registrar.guest_register
    try:
        await asyncio.gather(*workers, return_exceptions=True)
    finally:
        registrar.close()
    return state["ok"]


def main() -> int:
    try:
        payload = json.loads(sys.stdin.readline())
    except (json.JSONDecodeError, OSError):
        fail("bad JSON payload")
    if not isinstance(payload, dict):
        fail("payload must be an object")
    try:
        count = int(payload.get("count") or 1)
        concurrency = int(payload.get("concurrency") or 8)
    except (TypeError, ValueError):
        fail("count/concurrency must be integers")
    region = str(payload.get("region") or "IND").strip().upper()
    prefix = str(payload.get("prefix") or "").strip()[:24]
    if region not in ("IND", "BD"):
        fail("region must be IND or BD")
    if not 1 <= count <= 500:
        fail("count must be 1-500")
    concurrency = max(1, min(concurrency, 16, count))

    module = load_app()
    workdir = Path(tempfile.mkdtemp(prefix="ff-guest-", dir=temp_root()))
    try:
        configure(module, region, prefix, workdir)
        print(f"[guest-gen] app.py | region={region} count={count} "
              f"workers={concurrency} | accs={accs_path()}", flush=True)
        made = asyncio.run(generate(module, count, concurrency))
        print(f"[guest-gen] done: {made}/{count} account(s) added", flush=True)
        return 0 if made else 3
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
