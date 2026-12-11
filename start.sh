#!/bin/sh
# Start the FF panel.
#
# Local / VPS:
#   ./start.sh                              # 127.0.0.1:8787
#   PANEL_HOST=0.0.0.0 ./start.sh           # behind firewall + auth proxy
#
# Railway / container:
#   PORT is provided by the platform and used automatically.
#   PANEL_DATA_DIR=/data persists accounts + tracker on a volume.
#
# Optional env:
#   PANEL_USER / PANEL_PASS   HTTP Basic auth (recommended on public hosts)
#   GUEST_GEN_APP             generator path (default: ./app.py)
#   GUEST_GEN_ACCS            account store (default: ./src/accs.txt)
#   GUEST_GEN_TMP             generator temp dir (default: system temp)
set -e
cd "$(dirname "$0")" || exit 1

: "${PANEL_HOST:=127.0.0.1}"
: "${PANEL_PORT:=${PORT:-8787}}"
if [ -n "${RAILWAY_ENVIRONMENT:-}" ]; then
    PANEL_HOST=0.0.0.0
fi
export PANEL_HOST PANEL_PORT

# Persist runtime data on a mounted volume (Railway: mount volume at /data).
if [ -n "${PANEL_DATA_DIR:-}" ]; then
    mkdir -p "$PANEL_DATA_DIR/.state"
    if [ ! -f "$PANEL_DATA_DIR/accs.txt" ]; then
        if [ -f src/accs.txt ]; then
            cp src/accs.txt "$PANEL_DATA_DIR/accs.txt"
        else
            # The source file may be absent from the deployed repository.
            # Create an empty persistent store instead of crashing at startup.
            : > "$PANEL_DATA_DIR/accs.txt"
        fi
        chmod 600 "$PANEL_DATA_DIR/accs.txt" 2>/dev/null || true
    fi
    ln -sfn "$PANEL_DATA_DIR/accs.txt" src/accs.txt

    if [ -d .state ] && [ ! -L .state ]; then
        cp -n .state/* "$PANEL_DATA_DIR/.state/" 2>/dev/null || true
        rm -rf .state
    fi
    ln -sfn "$PANEL_DATA_DIR/.state" .state
fi

if [ -x .venv/bin/python ]; then
    PY=.venv/bin/python
else
    PY=python3
fi

exec "$PY" web/server.py
