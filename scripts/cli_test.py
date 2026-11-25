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
        ("w96u0 ", "", "台灣 / 臺灣"),
        ("ji393g4", "今天天氣", "真好"),
        ("c94g4vul3su3", "", "現在是幾點 (noisy)"),
        ("ej84ji3", "", "大家早安 / 大家好"),
    ]
    for keys, ctx, desc in tests:
        t1 = time.time()
        res = engine.decode(keys, ctx_text=ctx, top_n=5)
        dt = (time.time() - t1) * 1000
        print(f"[{desc}] keys={keys!r} ctx={ctx!r} ({dt:.1f}ms) -> zhuyin={res['zhuyin']!r} cands={res['candidates']}")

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
