"""
test_rerank_long_guard.py -- Self-test for the reranker token-length guard
and exception backstops (ime_engine/reranker.py + ime_engine/server.py).

Covers:
  1. Pre-check: candidates tokenizing beyond the KV graph's 128 positions
     skip neural scoring (returns KenLM order, skipped=True) instead of
     raising ONNX BroadcastIterator Fail in session.run.
  2. Below-limit candidates still go through real neural reranking.
  3. Executor backstop: if reranker.rerank raises, _run_rerank_and_cache
     falls back to KenLM candidates and caches them (poll_rerank ready).
  4. decode() is async: it returns KenLM candidates immediately
     (rerank_pending=True) and never waits on the rerank future, so a
     failing background rerank cannot propagate to the TCP handler
     (plugins clear candidates on ok=False) or poison poll_rerank.
  5. End-to-end: decode() with token-heavy candidates returns KenLM top-1
     via the pre-check, no exception, no empty candidates.

    .venv/bin/python scripts/test_rerank_long_guard.py
"""

import os
import shutil
import sys
import tempfile
import time

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def make_temp_models_dir():
    src = os.path.join(PKG_ROOT, "models")
    dst = tempfile.mkdtemp(prefix="rerank_guard_test_")
    for name in ["lexicon.pkl", "word_trie.pkl", "tokenizer.json",
                 "reranker_full_kv_int8.onnx", "corrections.pkl",
                 "lm4_133m_0013_quant.bin"]:
        os.symlink(os.path.join(src, name), os.path.join(dst, name))
    return dst


def main():
    # Keep the test hermetic: fresh sidecar, no MS phrase auto-import.
    try:
        import ime_engine.ms_lexicon_import as msmod
        msmod.auto_import_ms_phrases = lambda sidecar: {"status": "not_found"}
    except Exception:
        pass

    from ime_engine.server import IMEEngine

    models_dir = make_temp_models_dir()
    try:
        engine = IMEEngine(models_dir=models_dir)
        rr = engine.reranker

        # --- 1. Pre-check: >128 positions skips scoring, KenLM order kept ---
        heavy_top = "𠅗" * 40          # 4 tok/char -> 160 tokens
        heavy_2nd = "龘" * 40          # 2 tok/char -> 80 tokens
        assert len(rr.tokenizer.encode(heavy_top).ids) > 128
        cands = [(heavy_top, -10.0), (heavy_2nd, -11.0), ("的" * 40, -12.0)]
        top, skipped, ranked = rr.rerank(cands, ctx_text="", alpha=0.15,
                                         rerank_k=8, gating_theta=3.5)
        assert skipped is True, (top, skipped)
        assert top == heavy_top, top[:10]
        assert ranked == cands, ranked
        print("PASS pre-check skips >128-token candidates, KenLM order kept")

        # With a long ctx the limit must account for ctx tokens too.
        ctx = "這是一個用來測試上下文的中文句子內容超過三十五個字元。" * 3
        top, skipped, _ = rr.rerank(cands, ctx_text=ctx, alpha=0.15,
                                    rerank_k=8, gating_theta=3.5)
        assert skipped is True and top == heavy_top
        print("PASS pre-check accounts for ctx token length")

        # --- 2. Below limit: real reranking still runs ---
        cands2 = [("我知道這不容易不過你一定得記著我們是一對", -10.0),
                  ("我知道這不犉意不過你一定得記著我們是一對", -10.5)]
        top, skipped, ranked = rr.rerank(cands2, ctx_text="", alpha=0.15,
                                         rerank_k=8, gating_theta=3.5)
        assert skipped is False, (top, skipped)
        assert top in ("我知道這不容易不過你一定得記著我們是一對",
                       "我知道這不犉意不過你一定得記著我們是一對")
        print("PASS below-limit candidates still reranked:", top[:12])

        # --- 3. Executor backstop: rerank raises -> KenLM fallback cached ---
        orig_rerank = rr.rerank

        def boom_rerank(*a, **k):
            raise RuntimeError("synthetic onnx fail")

        rr.rerank = boom_rerank
        try:
            cache_key = ("", "testkeys", engine.sidecar.version)
            raw = [("甲", -1.0), ("乙", -2.0)]
            out = engine._run_rerank_and_cache(cache_key, raw, "", 9, 3.5)
        finally:
            if "rerank" in rr.__dict__:
                del rr.__dict__["rerank"]
        assert out == ["甲", "乙"], out  # _dedup_candidates returns plain texts
        assert cache_key in engine.rerank_cache
        polled = engine.poll_rerank("testkeys", "")
        assert polled.get("ready") and polled["candidates"][0] == "甲", polled
        print("PASS executor fallback caches KenLM candidates on rerank failure")

        # --- 4. decode() async: future raises -> KenLM returned now, no raise ---
        orig_decode_all = engine.decoder.decode_all
        orig_run = engine._run_rerank_and_cache

        def stub_decode_all(ctx_tokens, keys):
            return [("這", -10.0), ("者", -10.4)]  # margin 0.4 < gating theta

        def boom_run(*a, **k):
            raise RuntimeError("synthetic rerank future fail")

        engine.decoder.decode_all = stub_decode_all
        engine._run_rerank_and_cache = boom_run
        try:
            resp = engine.decode("5k4", ctx_text="", top_n=1)
        finally:
            engine.decoder.decode_all = orig_decode_all
            if "_run_rerank_and_cache" in engine.__dict__:
                del engine.__dict__["_run_rerank_and_cache"]
        assert resp.get("ok") is True, resp
        assert resp["candidates"] and resp["candidates"][0] == "這", resp
        assert resp["rerank_pending"] is True, resp
        print("PASS decode() returns KenLM immediately (async), no raise from future")
        time.sleep(0.3)  # let the failing future settle in the worker
        polled = engine.poll_rerank("5k4", "")
        assert polled.get("ready") is False, polled
        print("PASS failed background rerank does not poison poll_rerank cache")

        # --- 5. End-to-end: token-heavy candidates via real rerank() guard ---
        def stub_heavy(ctx_tokens, keys):
            return [(heavy_top, -10.0), (heavy_2nd, -10.4)]

        engine.decoder.decode_all = stub_heavy
        engine.rerank_cache.clear()  # Test-4 decode cached under "5k4"
        try:
            resp = engine.decode("5k4g.3ek", ctx_text="", top_n=1)
        finally:
            engine.decoder.decode_all = orig_decode_all
        assert resp.get("ok") is True, resp
        assert resp["candidates"] and resp["candidates"][0] == heavy_top, resp
        assert resp["rerank_pending"] is False, resp  # >MAX_RERANK_CHARS length gate
        print("PASS decode() with >128-token candidates: KenLM top-1, no crash/clear")

        print("\nALL PASS")
        return 0
    finally:
        shutil.rmtree(models_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
