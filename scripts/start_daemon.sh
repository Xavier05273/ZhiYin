#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_ROOT="$(dirname "$SCRIPT_DIR")"
if [ -x "$PKG_ROOT/.venv/bin/python" ]; then
    VENV_PY="$PKG_ROOT/.venv/bin/python"
elif [ -n "${NEURAL_IME_VENV:-}" ] && [ -x "$NEURAL_IME_VENV/bin/python" ]; then
    # Explicit override for dev machines that keep the venv elsewhere.
    VENV_PY="$NEURAL_IME_VENV/bin/python"
else
    VENV_PY="$(command -v python3)"
fi

LOG_FILE="/tmp/neural_bopomofo_ime.log"
PID_FILE="/tmp/neural_bopomofo_ime.pid"

if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    exit 0
fi

if command -v setsid >/dev/null 2>&1; then
    setsid -f "$VENV_PY" "$PKG_ROOT/ime_engine/server.py" </dev/null >"$LOG_FILE" 2>&1
    sleep 0.2
    pgrep -f "$PKG_ROOT/ime_engine/server.py" | head -n 1 > "$PID_FILE" || true
else
    # macOS / BSD fallback without setsid
    nohup "$VENV_PY" "$PKG_ROOT/ime_engine/server.py" </dev/null >"$LOG_FILE" 2>&1 &
    DAEMON_PID=$!
    disown "$DAEMON_PID" 2>/dev/null || true
    echo "$DAEMON_PID" > "$PID_FILE"
fi
