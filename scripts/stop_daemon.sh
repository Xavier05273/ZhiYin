#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_ROOT="$(dirname "$SCRIPT_DIR")"
PID_FILE="/tmp/neural_bopomofo_ime.pid"

if [ -f "$PID_FILE" ]; then
    PID="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
        kill "$PID"
        echo "Stopped Neural Bopomofo daemon (PID $PID)."
    fi
    rm -f "$PID_FILE"
else
    PIDS="$(pgrep -f "$PKG_ROOT/ime_engine/server.py" || true)"
    if [ -n "$PIDS" ]; then
        echo "$PIDS" | xargs kill
        echo "Stopped Neural Bopomofo daemon (PID $PIDS)."
    else
        echo "Neural Bopomofo daemon is not running."
    fi
fi
