#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_ROOT="$(dirname "$SCRIPT_DIR")"
VENV_DIR="$PKG_ROOT/.venv"
SKIP_MODELS=0

for arg in "$@"; do
    case "$arg" in
        --skip-models) SKIP_MODELS=1 ;;
    esac
done

echo "[1/3] Checking system prerequisites (macOS)..."
if [ "$(uname -s)" != "Darwin" ]; then
    echo "Warning: This script is intended for macOS (Darwin)."
fi

if ! xcode-select -p >/dev/null 2>&1; then
    echo "Error: Xcode Command Line Tools not found (needed to compile kenlm)." >&2
    echo "Run: xcode-select --install" >&2
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is not installed. Install via Homebrew: brew install python" >&2
    exit 1
fi

echo "[2/3] Creating Python virtual environment and installing dependencies..."
if [ ! -x "$VENV_DIR/bin/python" ]; then
    python3 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -r "$PKG_ROOT/requirements.txt"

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
echo "macOS setup complete!"
echo "  Test CLI:     $VENV_DIR/bin/python $SCRIPT_DIR/cli_test.py --interactive"
echo "  Start daemon: bash $SCRIPT_DIR/start_daemon.sh"
echo ""
echo "Note: On macOS the frontend host is fcitx5-macos: build the ZhiYin plugin with"
echo "  bash packaging/macos/build_fcitx5_plugin.sh --install"
echo "Without fcitx5-macos, the inference engine runs via TCP (127.0.0.1:18493) or cli_test.py."
