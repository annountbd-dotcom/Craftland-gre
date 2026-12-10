#!/usr/bin/env python3
"""Non-interactive match runner.

Reads one JSON line from stdin:
    {"rounds": int, "indices": [1-based accs.txt slot numbers]}

Imports the frontend (src/main.py) and drives its existing start_matches()
pipeline with the selection and round count injected. No source is modified.
"""
import asyncio
import builtins
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))


def fail(message: str, code: int = 2) -> None:
    print(f"[panel-runner] {message}", flush=True)
    raise SystemExit(code)


def main() -> None:
    try:
        payload = json.loads(sys.stdin.readline())
        rounds = int(payload["rounds"])
        indices = payload.get("indices") or []
        if not 1 <= rounds <= 10000:
            raise ValueError("rounds out of range")
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        fail(f"bad payload: {type(exc).__name__}")
        return

    try:
        import main as frontend
    except Exception as exc:  # dependencies or protected files missing
        fail(f"import failed: {type(exc).__name__}: {exc}")
        return

    accs = SRC / "accs.txt"
    slots = frontend.load_accounts(str(accs), preserve_slots=True)
    if indices:
        wanted = sorted({int(i) for i in indices})
        selected = [slots[i - 1] for i in wanted if 1 <= i <= len(slots)]
    else:
        selected = slots
    if not selected:
        fail("no accounts selected")
        return

    # start_matches() reads accs.txt itself and prompts once for rounds.
    frontend.load_accounts = lambda *a, **k: selected

    original_input = builtins.input

    def patched_input(prompt: str = "") -> str:
        if "Matches per" in prompt:
            return str(rounds)
        if "Select" in prompt:
            raise EOFError
        return original_input(prompt)

    builtins.input = patched_input
    print(f"[panel-runner] rounds={rounds} accounts={len([r for r in selected if isinstance(r, dict)])} "
          f"slots={len(selected)}", flush=True)
    try:
        asyncio.run(frontend.start_matches(frontend.MATCH_MODE))
    except KeyboardInterrupt:
        print("[panel-runner] interrupted", flush=True)


if __name__ == "__main__":
    main()
