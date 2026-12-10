"""
reranker.py -- Pure NumPy + ONNX Runtime INT8 Neural Reranker Engine.
No PyTorch runtime dependency required.
"""

import os
import re
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

EOS_ID = 3
# KV ONNX graph position embeddings cover 128 positions (0..127).
# Probed boundary: ctx_len + cand_tokens - 1 > 128 makes session.run
# raise a BroadcastIterator Fail. Guarded in rerank() before scoring.
KV_MAX_POSITIONS = 128
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_NON_CJK_RE = re.compile(r"[^\u4e00-\u9fff]+")


def get_effective_char_len(text: str) -> int:
    cjk_count = len(_CJK_RE.findall(text))
    non_cjk_chunks = len(_NON_CJK_RE.findall(text))
    return max(1, cjk_count + non_cjk_chunks)


class RerankerEngine:
    def __init__(self, onnx_path: str, tok_path: str, num_threads: int = 4):
        self.tokenizer = Tokenizer.from_file(tok_path)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = num_threads
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        opt_path = f"{onnx_path}.opt.onnx"
        load_path = onnx_path
        if os.path.exists(opt_path) and os.path.getmtime(opt_path) >= os.path.getmtime(onnx_path):
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
            load_path = opt_path
        else:
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            try:
                opts.optimized_model_filepath = opt_path
            except Exception:
                pass
        try:
            self.session = ort.InferenceSession(load_path, opts, providers=["CPUExecutionProvider"])
        except Exception:
            if load_path != onnx_path:
                opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                self.session = ort.InferenceSession(onnx_path, opts, providers=["CPUExecutionProvider"])
            else:
                raise
        input_names = {inp.name for inp in self.session.get_inputs()}
        self.use_kv_cache = "past_k" in input_names and "past_v" in input_names
        self._prefix_cache = {}
        if self.use_kv_cache:
            pk_shape = next(inp.shape for inp in self.session.get_inputs() if inp.name == "past_k")
            self._n_layers = int(pk_shape[0]) if isinstance(pk_shape[0], int) else 8
            self._n_heads = int(pk_shape[2]) if isinstance(pk_shape[2], int) else 10
            self._head_dim = int(pk_shape[4]) if isinstance(pk_shape[4], int) else 64
        self._warmup()

    def _warmup(self):
        try:
            if self.use_kv_cache:
                self._get_prefix_kv([EOS_ID])
                self._prefix_cache.clear()
            else:
                p_ids = np.array([[EOS_ID]], dtype=np.int64)
                self.session.run(None, {"input_ids": p_ids})
        except Exception:
            pass

    def _get_prefix_kv(self, ctx_ids):
        key = tuple(ctx_ids)
        cached = self._prefix_cache.get(key)
        if cached is not None:
            return cached
        p_ids = np.array([ctx_ids], dtype=np.int64)
        ek = np.zeros((self._n_layers, 1, self._n_heads, 0, self._head_dim), dtype=np.float32)
        ev = np.zeros((self._n_layers, 1, self._n_heads, 0, self._head_dim), dtype=np.float32)
        p_logits, pk, pv = self.session.run(None, {"input_ids": p_ids, "past_k": ek, "past_v": ev})
        res = (p_logits[0, -1, :], pk, pv)
        if len(self._prefix_cache) >= 16:
            self._prefix_cache.clear()
        self._prefix_cache[key] = res
        return res

    def _score_batch_kv(self, ctx_ids, cands):
        cand_id_lists = [self.tokenizer.encode(c).ids for c in cands]
        non_empty = [(i, cids) for i, cids in enumerate(cand_id_lists) if cids]
        scores = [0.0] * len(cands)
        if not non_empty:
            return scores

        last_ctx_logits, pk, pv = self._get_prefix_kv(ctx_ids)
        K = len(non_empty)
        max_len = max(len(cids) for _, cids in non_empty)
        c_logits = None
        if max_len > 1:
            c_batch = np.full((K, max_len - 1), EOS_ID, dtype=np.int64)
            for row, (_, cids) in enumerate(non_empty):
                if len(cids) > 1:
                    c_batch[row, : len(cids) - 1] = cids[:-1]
            t_past = len(ctx_ids)
            pk_b = np.broadcast_to(pk, (self._n_layers, K, self._n_heads, t_past, self._head_dim)).copy()
            pv_b = np.broadcast_to(pv, (self._n_layers, K, self._n_heads, t_past, self._head_dim)).copy()
            c_logits, _, _ = self.session.run(None, {"input_ids": c_batch, "past_k": pk_b, "past_v": pv_b})

        for row, (orig_idx, cids) in enumerate(non_empty):
            clen = len(cids)
            if clen == 1:
                cl = last_ctx_logits[None, :]
            else:
                cl = np.vstack([last_ctx_logits[None, :], c_logits[row, : clen - 1, :]])
            shifted = cl - np.max(cl, axis=-1, keepdims=True)
            log_probs = shifted - np.log(np.sum(np.exp(shifted), axis=-1, keepdims=True))
            neg_loss = float(np.sum(log_probs[np.arange(clen), cids]))
            eff_len = get_effective_char_len(cands[orig_idx])
            scores[orig_idx] = (neg_loss / clen) * eff_len
        return scores

    def score_candidate(self, ctx_ids_base, cand: str) -> float:
        if self.use_kv_cache:
            return self._score_batch_kv(ctx_ids_base, [cand])[0]
        cand_ids = self.tokenizer.encode(cand).ids
        cand_len = len(cand_ids)
        if cand_len == 0:
            return 0.0

        full_ids = ctx_ids_base + cand_ids
        ctx_len = len(ctx_ids_base)
        input_ids = np.array([full_ids], dtype=np.int64)
        logits = self.session.run(None, {"input_ids": input_ids})[0]

        cand_logits = logits[0, ctx_len - 1 : ctx_len + cand_len - 1]
        shifted = cand_logits - np.max(cand_logits, axis=-1, keepdims=True)
        log_probs = shifted - np.log(np.sum(np.exp(shifted), axis=-1, keepdims=True))
        neg_loss = float(np.sum(log_probs[np.arange(cand_len), cand_ids]))

        eff_len = get_effective_char_len(cand)
        return (neg_loss / cand_len) * eff_len

    def rerank(self, candidates_with_scores, ctx_text="", alpha=0.15, rerank_k=8, gating_theta=3.5):
        if not candidates_with_scores:
            return "", True, []

        if len(candidates_with_scores) == 1:
            c0, s0 = candidates_with_scores[0]
            return c0, True, [(c0, s0)]

        margin = candidates_with_scores[0][1] - candidates_with_scores[1][1]
        if gating_theta is not None and margin >= gating_theta:
            return candidates_with_scores[0][0], True, candidates_with_scores

        if ctx_text:
            ctx_ids = self.tokenizer.encode(ctx_text).ids[-35:]
            if not ctx_ids:
                ctx_ids = [EOS_ID]
        else:
            ctx_ids = [EOS_ID]

        cands_to_rerank = [x[0] for x in candidates_with_scores[:rerank_k]]
        kenlm_scores = [x[1] for x in candidates_with_scores[:rerank_k]]

        # Pre-check: skip neural scoring when ctx + candidate tokens exceed
        # the KV graph's position range instead of letting ONNX raise.
        max_cand_tokens = max(
            (len(self.tokenizer.encode(c).ids) for c in cands_to_rerank), default=0)
        if len(ctx_ids) + max_cand_tokens - 1 > KV_MAX_POSITIONS:
            return candidates_with_scores[0][0], True, candidates_with_scores

        if self.use_kv_cache:
            neural_scores = self._score_batch_kv(ctx_ids, cands_to_rerank)
        else:
            neural_scores = [self.score_candidate(ctx_ids, c) for c in cands_to_rerank]
        combined = [k + alpha * r for k, r in zip(kenlm_scores, neural_scores)]

        ranked_pairs = sorted(zip(cands_to_rerank, combined), key=lambda x: -x[1])
        # Append remaining un-reranked candidates after top-K
        if len(candidates_with_scores) > rerank_k:
            ranked_pairs.extend(candidates_with_scores[rerank_k:])
        return ranked_pairs[0][0], False, ranked_pairs
