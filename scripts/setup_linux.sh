#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_ROOT="$(dirname "$SCRIPT_DIR")"
VENV_DIR="$PKG_ROOT/.venv"
SKIP_MODELS=0

# Prebuilt wheels bundled with the release tarball (see packaging/build_release.py).
# When present, dependencies install offline with zero compilation.
WHEELHOUSE="$PKG_ROOT/wheelhouse"
HAVE_WHEELS=0
if compgen -G "$WHEELHOUSE/*.whl" >/dev/null 2>&1; then
    HAVE_WHEELS=1
fi

for arg in "$@"; do
    case "$arg" in
        --skip-models) SKIP_MODELS=1 ;;
    esac
done

echo "[1/3] Checking system prerequisites (Linux)..."
if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is not installed." >&2
    exit 1
fi
if [ "$HAVE_WHEELS" -eq 0 ] && ! command -v g++ >/dev/null 2>&1 && ! command -v gcc >/dev/null 2>&1; then
    echo "Warning: C++ compiler (g++/gcc) not found; kenlm installation may fail."
    echo "  Debian/Ubuntu: sudo apt-get install -y build-essential python3-venv python3-dev zlib1g-dev libbz2-dev liblzma-dev"
    echo "  Fedora/RHEL:   sudo dnf install -y gcc-c++ python3-devel zlib-devel bzip2-devel xz-devel"
    echo "  Arch:          sudo pacman -S --needed base-devel python zlib bzip2 xz"
fi

echo "[2/3] Creating Python virtual environment and installing dependencies..."
if [ ! -x "$VENV_DIR/bin/python" ]; then
    python3 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/pip" install --upgrade pip || echo "  Warning: pip upgrade failed (offline?); continuing with the bundled pip."

# requirements.txt minus the kenlm source-URL pin. kenlm is installed separately
# (from wheelhouse when a matching wheel exists) so that --no-index installs
# never fall back to compiling it from source.
req_no_kenlm() { grep -Ev '^[[:space:]]*kenlm[[:space:]]*@' "$PKG_ROOT/requirements.txt"; }

if [ "$HAVE_WHEELS" -eq 1 ]; then
    echo "      wheelhouse/ detected; trying offline install first (no compilation)..."
    if "$VENV_DIR/bin/pip" install --no-index --find-links "$WHEELHOUSE" \
            -r <(req_no_kenlm) kenlm; then
        echo "      Offline install from wheelhouse succeeded."
    else
        echo "      Wheelhouse incomplete for this environment; falling back to network install."
        "$VENV_DIR/bin/pip" install -r <(req_no_kenlm)
        if ! "$VENV_DIR/bin/pip" install --no-index --find-links "$WHEELHOUSE" kenlm; then
            echo "      No bundled kenlm wheel for this Python version; installing from source URL (will compile)."
            "$VENV_DIR/bin/pip" install -r "$PKG_ROOT/requirements.txt"
        fi
    fi
else
    "$VENV_DIR/bin/pip" install -r "$PKG_ROOT/requirements.txt"
fi

echo "[3/3] Checking model files..."
HAS_LM=0
if [ -f "$PKG_ROOT/models/lm4_133m_0013_quant.bin" ] || [ -f "$PKG_ROOT/models/lm5_133m_quant.bin" ]; then
    HAS_LM=1
fi

MISSING=0
if [ "$HAS_LM" -eq 0 ]; then
    echo "  [MISSING] models/lm4_133m_0013_quant.bin"
    MISSING=1
else
    echo "  [OK]      models/lm4_133m_0013_quant.bin"
fi

for f in tokenizer.json lexicon.pkl word_trie.pkl; do
    if [ ! -f "$PKG_ROOT/models/$f" ]; then
        echo "  [MISSING] models/$f"
        MISSING=1
    else
        echo "  [OK]      models/$f"
    fi
done

# Reranker: server.py prefers reranker_full_kv_int8.onnx (the file that
# download_models.py fetches) and falls back to the legacy name. Accept either.
if [ -f "$PKG_ROOT/models/reranker_full_kv_int8.onnx" ] || [ -f "$PKG_ROOT/models/reranker_full_int8.onnx" ]; then
    echo "  [OK]      models/reranker_full_kv_int8.onnx (or legacy reranker_full_int8.onnx)"
else
    echo "  [MISSING] models/reranker_full_kv_int8.onnx"
    MISSING=1
fi

if [ "$MISSING" -eq 1 ] && [ "$SKIP_MODELS" -eq 0 ]; then
    echo "Downloading missing model weights..."
    "$VENV_DIR/bin/python" "$SCRIPT_DIR/download_models.py"
fi

echo ""
echo "Linux setup complete!"
echo "  Test CLI:     $VENV_DIR/bin/python $SCRIPT_DIR/cli_test.py --interactive"
echo "  Start daemon: bash $SCRIPT_DIR/start_daemon.sh"
