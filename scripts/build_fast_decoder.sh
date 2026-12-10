#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_ROOT="$(dirname "$SCRIPT_DIR")"
IME_DIR="$PKG_ROOT/ime_engine"

if [ -x "$PKG_ROOT/.venv/bin/python" ]; then
    PY="$PKG_ROOT/.venv/bin/python"
elif [ -n "${NEURAL_IME_VENV:-}" ] && [ -x "$NEURAL_IME_VENV/bin/python" ]; then
    # Explicit override for dev machines that keep the venv elsewhere.
    PY="$NEURAL_IME_VENV/bin/python"
else
    PY="$(command -v python3)"
fi

PY_INC=$("$PY" -m pybind11 --includes)
EXT_SUFFIX=$("$PY" -c "import sysconfig; print(sysconfig.get_config_var('EXT_SUFFIX'))")
KENLM_ROOT="${KENLM_ROOT:-/home/minch/kenlm}"

g++ -O3 -march=native -shared -std=c++17 -fPIC -fvisibility=hidden \
    -DKENLM_MAX_ORDER=6 \
    $PY_INC \
    -I"$KENLM_ROOT" \
    "$IME_DIR/fast_decoder.cpp" \
    "$KENLM_ROOT/build/lib/libkenlm.a" \
    "$KENLM_ROOT/build/lib/libkenlm_util.a" \
    -lz -lbz2 -llzma -pthread \
    -o "$IME_DIR/fast_decoder${EXT_SUFFIX}"

echo "Built: $IME_DIR/fast_decoder${EXT_SUFFIX}"
