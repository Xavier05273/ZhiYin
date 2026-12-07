"""
import_ms_lexicon.py -- Import Microsoft Bopomofo manual phrases into ZhiYin.

Imports only manually created phrases:
  * the default per-user TCEUDP.UPT (auto-detected), or
  * a phrase file exported from the 微軟注音「使用者造詞」tool (.txt/.dat).

Auto-learned stores (TCHFTL.DAT / TCLRN.IMD) are refused on purpose.

Usage -- run while the inference daemon is stopped, or use the
``import_ms_lexicon`` TCP command instead while it is running:

    python scripts/import_ms_lexicon.py                 # auto-detect TCEUDP.UPT
    python scripts/import_ms_lexicon.py --path C:\\path\\phrase.txt
    python scripts/import_ms_lexicon.py --dry-run       # parse/report only
"""

import argparse
import os
import sys

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from ime_engine.keyboard import keys_to_zhuyin
from ime_engine.ms_lexicon_import import find_default_ms_files, load_phrase_file
from ime_engine.personalization import PersonalizationSidecar


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--path", default=None, help="phrase file (.UPT/.txt/.dat); default: auto-detect TCEUDP.UPT")
    ap.add_argument("--dry-run", action="store_true", help="parse and report only, do not write the DB")
    ap.add_argument("--models-dir", default=os.path.join(PKG_ROOT, "models"))
    args = ap.parse_args()

    path = args.path
    if not path:
        found = find_default_ms_files()
        if not found:
            print("找不到微軟注音使用者造詞檔 (TCEUDP.UPT)。")
            print("請先在微軟新注音用「使用者造詞」造詞或匯出 .txt，再以 --path 指定匯入。")
            return 1
        path = found[0]

    try:
        entries, stats, fp, source = load_phrase_file(path)
    except (OSError, ValueError) as e:
        print(f"匯入失敗: {e}")
        return 1

    print(f"來源: {path} (format={stats.get('format')}, source={source})")
    print(f"解析: {stats}")
    for word, syls in entries[:5]:
        print(f"  範例: {word}  [{keys_to_zhuyin(''.join(b + t for b, t in syls))}]")
    if args.dry_run:
        print("dry-run 模式：未寫入資料庫。")
        return 0

    db_path = os.path.join(args.models_dir, "user_memory.db")
    sidecar = PersonalizationSidecar(db_path)
    result = sidecar.import_user_phrases(entries, source=source)
    sidecar.set_meta("ms_import_fp:" + source, fp)
    print(f"匯入完成 -> {db_path}: {result}")
    print("重新啟動推論 daemon 後生效（或 daemon 執行中改用 TCP import_ms_lexicon）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
