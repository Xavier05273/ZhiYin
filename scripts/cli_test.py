"""
cli_test.py -- Smoke test and interactive CLI for the packaged Neural Bopomofo IME engine.
"""

import os
import sys
import time

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

from ime_engine.server import IMEEngine


def main():
    t0 = time.time()
    engine = IMEEngine()
    print(f"Loaded in {time.time() - t0:.2f}s")

    tests = [
        ("w96j0 ", "", "台灣 / 臺灣"),
        ("5p cl3", "今天天氣", "真好"),
        ("vu04y94g4ru32u03", "", "現在是幾點"),
        ("284ru8 yl30 ", "", "大家早安"),
        ("vu,4vu,4a87", "", "謝謝嗎"),
    ]
    for keys, ctx, desc in tests:
        t1 = time.time()
        res = engine.decode(keys, ctx_text=ctx, top_n=5)
        dt = (time.time() - t1) * 1000
        print(f"[{desc}] keys={keys!r} ctx={ctx!r} ({dt:.1f}ms) -> zhuyin={res['zhuyin']!r} cands={res['candidates']}")

    # Verify strict syllable validation (no fault tolerance)
    assert engine.is_valid_syl("w96")["valid"] is True
    assert engine.is_valid_syl("1q ")["valid"] is False  # ㄅㄆˉ invalid
    assert engine.decode("1q ", top_n=5)["candidates"] == []
    print("[Strict validation] Passed!")

    if "--interactive" in sys.argv:
        ctx = ""
        print("\nInteractive mode (type Daqian keys, or :clear / :quit):")
        while True:
            try:
                line = input(f"[ctx={ctx[-10:]!r}] > ")
            except EOFError:
                break
            if line.strip() == ":quit":
                break
            if line.strip() == ":clear":
                ctx = ""
                continue
            res = engine.decode(line, ctx_text=ctx, top_n=9)
            print("  Zhuyin:", res["zhuyin"])
            for i, c in enumerate(res["candidates"], 1):
                print(f"  {i}. {c}")
            if res["candidates"]:
                ctx += res["candidates"][0]


if __name__ == "__main__":
    main()
