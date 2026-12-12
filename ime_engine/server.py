"""
server.py -- Persistent TCP JSON-line inference server for Neural Bopomofo IME.
Listens on 0.0.0.0:18493. Decode never blocks on neural reranking:
  - KenLM candidates are returned immediately (rerank_pending=True when a
    background rerank was queued); the single rerank worker is latest-wins
    via a generation counter so stale keystrokes never burn ONNX time.
  - Plugins fetch the finished rerank via poll_rerank.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import socket
import socketserver
import sys
import threading
import time

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

import kenlm
from ime_engine.decoder import Decoder, TOK
from ime_engine.keyboard import keys_to_zhuyin
from ime_engine.lexicon import Lexicon, WordTrie
from ime_engine.personalization import PersonalizationSidecar
from ime_engine.reranker import RerankerEngine

MODELS_DIR = os.path.join(PKG_ROOT, "models")
HOST = os.environ.get(
    "NEURAL_IME_HOST",
    "127.0.0.1" if (os.name == "nt" or sys.platform == "darwin") else "0.0.0.0",
)
PORT = 18493
# Sidecar theta is adaptive (2.8-3.5 by override rate); cap it server-side so
# long compositions do not trigger rerank on any near-tie anywhere in the span.
GATING_THETA_MAX = 2.0
# Compositions longer than this skip neural rerank: scoring cost exceeds
# ~100ms there and the result is stale by the next keystroke anyway.
MAX_RERANK_CHARS = 20


def _dedup_candidates(scored_list, top_n: int):
    seen = set()
    deduped = []
    for text, _score in scored_list:
        if text and text not in seen:
            seen.add(text)
            deduped.append(text)
            if len(deduped) >= top_n:
                break
    return deduped


def _top_margin(raw_cands):
    """Score gap between the best hypothesis and the best *distinct* alternative.

    Large margin => decoder is confident; plugins use this for high-confidence
    prefix auto-commit. Single-hypothesis results report 99.0 (no ambiguity).
    """
    first = None
    for text, sc in raw_cands:
        if first is None:
            first = (text, sc)
        elif text != first[0]:
            return round(first[1] - sc, 4)
    return 99.0


class IMEEngine:
    def __init__(self, models_dir: str = MODELS_DIR):
        t0 = time.time()
        lm_path = os.path.join(models_dir, "lm4_133m_0013_quant.bin")
        if not os.path.exists(lm_path):
            lm_path = os.path.join(models_dir, "lm5_133m_quant.bin")
        lex_path = os.path.join(models_dir, "lexicon.pkl")
        trie_path = os.path.join(models_dir, "word_trie.pkl")
        onnx_kv_path = os.path.join(models_dir, "reranker_full_kv_int8.onnx")
        onnx_path = onnx_kv_path if os.path.exists(onnx_kv_path) else os.path.join(models_dir, "reranker_full_int8.onnx")
        tok_path = os.path.join(models_dir, "tokenizer.json")

        print(f"[IME] Loading Lexicon: {lex_path}", flush=True)
        self.lex = Lexicon.load(lex_path)
        print(f"[IME] Loading WordTrie: {trie_path}", flush=True)
        self.trie = WordTrie.load(trie_path)
        db_path = os.path.join(models_dir, "user_memory.db")
        print(f"[IME] Loading Personalization Sidecar: {db_path}", flush=True)
        self.sidecar = PersonalizationSidecar(db_path)
        try:
            from ime_engine.ms_lexicon_import import auto_import_ms_phrases

            auto_res = auto_import_ms_phrases(self.sidecar)
            if auto_res.get("status") != "not_found":
                print(f"[IME] MS phrase auto-import: {auto_res}", flush=True)
        except Exception as e:
            print(f"[IME] MS phrase auto-import failed (continuing): {e}", flush=True)
        print(f"[IME] Loading KenLM Decoder: {lm_path}", flush=True)
        self.decoder = Decoder(
            None, self.lex, word_trie=self.trie, sidecar=self.sidecar,
            beam=64, topm=40, lm_weight=1.0, lm_path=lm_path,
        )
        self.lm = self.decoder._lm
        print(f"[IME] Loading ONNX INT8 Reranker: {onnx_path}", flush=True)
        # 2 threads: rerank runs in background; 4 starves the decode/TCP path.
        self.reranker = RerankerEngine(onnx_path, tok_path, num_threads=2)
        self.decode_lock = threading.Lock()
        self.rerank_lock = threading.Lock()
        self.rerank_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rerank")
        self.rerank_cache = {}  # (ctx_text, keys) -> (list[str] candidates, float margin)
        self._rerank_gen = 0
        self._rerank_gen_lock = threading.Lock()
        print(f"[IME] Engine ready in {time.time() - t0:.2f}s", flush=True)

    def _run_rerank_and_cache(self, cache_key, raw_cands, ctx_text: str, top_n: int, gating_theta: float, gen=None):
        with self.rerank_lock:
            # Latest-wins: a newer keystroke superseded this job while it
            # queued behind the previous rerank. Skip the ONNX call entirely.
            # (fut.cancel() cannot stop a running inference; gen=None is the
            # direct-call path used by tests.)
            if gen is not None and gen != self._rerank_gen:
                return None
            rerank_k = 8 if self.reranker.use_kv_cache else 4
            try:
                _, _, reranked = self.reranker.rerank(
                    raw_cands,
                    ctx_text=ctx_text,
                    alpha=0.15,
                    rerank_k=rerank_k,
                    gating_theta=gating_theta,
                )
            except Exception as e:
                print(f"[IME] rerank failed, falling back to KenLM candidates: {e}", flush=True)
                reranked = [(t, s) for t, s in raw_cands]
        deduped = _dedup_candidates(reranked, top_n)
        if gen is not None and gen != self._rerank_gen:
            return deduped  # stale: do not cache for a dead composition
        margin = _top_margin(raw_cands)
        if len(self.rerank_cache) > 256:
            self.rerank_cache.clear()
        self.rerank_cache[cache_key] = (deduped, margin)
        return deduped

    def poll_rerank(self, keys: str, ctx_text: str = ""):
        cached = self.rerank_cache.get((ctx_text, keys, self.sidecar.version))
        if cached is not None:
            return {"ok": True, "ready": True, "candidates": cached[0]}
        return {"ok": True, "ready": False, "candidates": []}

    def import_ms_lexicon(self, path=None, dry_run=False):
        """Import Microsoft Bopomofo stores (TCEUDP.UPT manual phrases and/or
        TCHFTL.DAT auto-learned words; exported .txt/.dat also accepted).

        With no path, every default-location store is imported. dry_run
        parses and reports without touching the DB.
        """
        from ime_engine.ms_lexicon_import import find_default_phrase_stores, load_phrase_file

        if not path:
            found = find_default_phrase_stores()
            if not found:
                return {"ok": False, "error": "no TCEUDP.UPT or TCHFTL.DAT found in default locations", "candidates": []}
        else:
            found = [path]
        results = []
        for p in found:
            entries, stats, fp, source = load_phrase_file(p)
            sample = [
                [w, keys_to_zhuyin("".join(b + t for b, t in syls))]
                for w, syls in entries[:5]
            ]
            if dry_run:
                results.append({"ok": True, "dry_run": True, "path": p, "stats": stats, "sample": sample})
                continue
            with self.decode_lock:
                result = self.sidecar.import_user_phrases(entries, source=source)
            self.sidecar.set_meta("ms_import_fp:" + source, fp)
            results.append({"ok": True, "path": p, "stats": stats, "result": result, "sample": sample})
        if not dry_run:
            self.rerank_cache.clear()
        # Single-store case keeps the historical response shape; multi-store
        # callers get an explicit list.
        return results[0] if len(results) == 1 else {"ok": all(r.get("ok") for r in results), "results": results}

    def is_valid_syl(self, syl: str):
        if not syl or len(syl) < 2:
            return {"ok": True, "valid": False}
        body, tone = syl[:-1], syl[-1]
        return {"ok": True, "valid": self.lex.is_exact_valid(body, tone)}

    def valid_syls(self):
        self.lex._ensure_vgd_index()
        return {"ok": True, "syls": [b + t for b, t in self.lex.valid_syl_tones]}

    def char_cands(self, syl: str, ctx_text: str = "", suffix_text: str = "", top_n: int = 36):
        if not syl:
            return {"ok": True, "candidates": []}
        ctx_tokens = TOK.findall(ctx_text)[-12:] if ctx_text else []
        suf_tokens = list(suffix_text[:2]) if suffix_text else []
        with self.decode_lock:
            cands = self.decoder.char_candidates(ctx_tokens, syl, suffix_chars=suf_tokens, top_n=top_n)
        return {"ok": True, "candidates": cands}

    def decode(self, keys: str, ctx_text: str = "", top_n: int = 9):
        if not keys:
            return {"ok": True, "zhuyin": "", "candidates": [], "rerank_pending": False, "margin": 0.0}

        cache_key = (ctx_text, keys, self.sidecar.version)
        cached = self.rerank_cache.get(cache_key)
        if cached is not None:
            return {
                "ok": True,
                "zhuyin": keys_to_zhuyin(keys),
                "candidates": cached[0][:top_n],
                "rerank_pending": False,
                "margin": cached[1],
            }

        ctx_tokens = TOK.findall(ctx_text)[-12:] if ctx_text else []
        with self.decode_lock:
            raw_cands = self.decoder.decode_all(ctx_tokens, keys)

        if not raw_cands:
            return {"ok": True, "zhuyin": keys_to_zhuyin(keys), "candidates": [], "rerank_pending": False, "margin": 0.0}

        margin = _top_margin(raw_cands)
        gating_theta = min(self.sidecar.get_gating_theta(), GATING_THETA_MAX)
        # Fast-path: single candidate, Confidence Gating, or over-long span.
        if (
            len(raw_cands) == 1
            or (raw_cands[0][1] - raw_cands[1][1]) >= gating_theta
            or len(raw_cands[0][0]) > MAX_RERANK_CHARS
        ):
            deduped = _dedup_candidates(raw_cands, max(top_n, 27))
            if len(self.rerank_cache) > 256:
                self.rerank_cache.clear()
            self.rerank_cache[cache_key] = (deduped, margin)
            return {
                "ok": True,
                "zhuyin": keys_to_zhuyin(keys),
                "candidates": deduped[:top_n],
                "rerank_pending": False,
                "margin": margin,
            }

        # Async rerank (latest-wins): bump generation so any queued job is
        # superseded, queue this one, and return KenLM candidates now.
        # Blocking on fut.result() burned the full budget on every
        # low-margin keystroke for a result the next keystroke discards;
        # a fut.done() check right after submit() would be dead code, and
        # the cache-hit fast path above already returned before submit.
        # Worker-side failures are caught in _run_rerank_and_cache
        # (KenLM fallback + log), so nothing here can leak into the
        # TCP handler (plugins clear candidates on ok=False).
        with self._rerank_gen_lock:
            self._rerank_gen += 1
            gen = self._rerank_gen
        self.rerank_executor.submit(
            self._run_rerank_and_cache, cache_key, raw_cands, ctx_text, max(top_n, 27), gating_theta, gen
        )
        fast_cands = _dedup_candidates(raw_cands, top_n)
        return {
            "ok": True,
            "zhuyin": keys_to_zhuyin(keys),
            "candidates": fast_cands,
            "rerank_pending": True,
            "margin": margin,
        }


ENGINE = None


class IMETCPHandler(socketserver.StreamRequestHandler):
    def setup(self):
        super().setup()
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass

    def handle(self):
        while True:
            line = self.rfile.readline()
            if not line:
                break
            try:
                req = json.loads(line.decode("utf-8"))
                cmd = req.get("cmd")
                if cmd == "ping":
                    resp = {"ok": True}
                elif cmd == "decode":
                    resp = ENGINE.decode(
                        keys=req.get("keys", ""),
                        ctx_text=req.get("ctx", ""),
                        top_n=int(req.get("top_n", 9)),
                    )
                elif cmd == "poll_rerank":
                    resp = ENGINE.poll_rerank(
                        keys=req.get("keys", ""),
                        ctx_text=req.get("ctx", ""),
                    )
                elif cmd == "is_valid_syl":
                    resp = ENGINE.is_valid_syl(syl=req.get("syl", ""))
                elif cmd == "valid_syls":
                    resp = ENGINE.valid_syls()
                elif cmd == "char_cands":
                    resp = ENGINE.char_cands(
                        syl=req.get("syl", ""),
                        ctx_text=req.get("ctx", ""),
                        suffix_text=req.get("suffix", ""),
                        top_n=int(req.get("top_n", 36)),
                    )
                elif cmd == "import_ms_lexicon":
                    resp = ENGINE.import_ms_lexicon(
                        path=req.get("path") or None,
                        dry_run=bool(req.get("dry_run", False)),
                    )
                elif cmd == "learn_commit":
                    ENGINE.sidecar.record_commit(
                        keys=req.get("keys", ""),
                        text=req.get("text", ""),
                        ctx_text=req.get("ctx", ""),
                        was_override=bool(req.get("was_override", False)),
                    )
                    ENGINE.rerank_cache.clear()
                    resp = {"ok": True}
                else:
                    resp = {"ok": False, "error": f"unknown cmd: {cmd}"}
            except Exception as e:
                resp = {"ok": False, "error": str(e)}

            out = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
            self.wfile.write(out)
            self.wfile.flush()


class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    global ENGINE
    ENGINE = IMEEngine()
    port = int(os.environ.get("NEURAL_IME_PORT", PORT))
    with ThreadedTCPServer((HOST, port), IMETCPHandler) as srv:
        print(f"[IME] Listening on {HOST}:{port}", flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    main()
