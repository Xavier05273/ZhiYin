"""
download_models.py -- Download large model weights into models/ from GitHub Releases or Hugging Face.
"""

import argparse
import os
import sys
import urllib.request

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(PKG_ROOT, "models")

DEFAULT_BASE_URL = "https://huggingface.co/datasets/Ada0220/ZhiYin/resolve/main"

MODEL_FILES = [
    "lm4_133m_0013_quant.bin",
    "reranker_full_kv_int8.onnx",
]


def _progress(block_num, block_size, total_size):
    if total_size <= 0:
        return
    downloaded = min(block_num * block_size, total_size)
    pct = downloaded * 100.0 / total_size
    mb_done = downloaded / (1024 * 1024)
    mb_tot = total_size / (1024 * 1024)
    sys.stdout.write(f"\r  {pct:5.1f}% ({mb_done:.1f} / {mb_tot:.1f} MB)")
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description="Download Neural Bopomofo IME model files.")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("NEURAL_IME_MODEL_URL", DEFAULT_BASE_URL),
        help=f"Base URL hosting the model files (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument("--force", action="store_true", help="Re-download even if files already exist.")
    args = parser.parse_args()

    if not args.base_url:
        parser.error("Please provide --base-url or set NEURAL_IME_MODEL_URL.")

    base = args.base_url.rstrip("/")
    os.makedirs(MODELS_DIR, exist_ok=True)

    for fname in MODEL_FILES:
        dest = os.path.join(MODELS_DIR, fname)
        if os.path.exists(dest) and not args.force:
            print(f"[SKIP] {fname} already exists at {dest}")
            continue
        url = f"{base}/{fname}"
        print(f"[GET]  {url} -> {dest}")
        urllib.request.urlretrieve(url, dest, reporthook=_progress)
        print()
        print(f"[OK]   Saved {fname}")


if __name__ == "__main__":
    main()
