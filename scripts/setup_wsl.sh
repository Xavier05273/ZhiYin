#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_ROOT="$(dirname "$SCRIPT_DIR")"
VENV_DIR="$PKG_ROOT/.venv"

echo "[1/3] Creating Python virtual environment at $VENV_DIR..."
python3 -m venv "$VENV_DIR"

echo "[2/3] Installing Python dependencies..."
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -r "$PKG_ROOT/requirements.txt"

echo "[3/3] Checking model files..."
MISSING=0
for f in lm5_133m_quant.bin reranker_full_int8.onnx tokenizer.json lexicon.pkl word_trie.pkl; do
    if [ ! -f "$PKG_ROOT/models/$f" ]; then
        echo "  [MISSING] models/$f"
        MISSING=1
    else
        echo "  [OK]      models/$f"
    fi
done

if [ "$MISSING" -eq 1 ]; then
    echo ""
    echo "Some large model files are missing. Download them via:"
    echo "  $VENV_DIR/bin/python $SCRIPT_DIR/download_models.py --base-url <YOUR_RELEASE_OR_HF_URL>"
    echo "Or copy them manually into $PKG_ROOT/models/"
else
    echo ""
    echo "WSL2 setup complete! Run windows_installer\\install.bat from Windows as Administrator."
fi
