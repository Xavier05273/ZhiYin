"""
reranker.py -- Pure NumPy + ONNX Runtime INT8 Neural Reranker Engine.
No PyTorch runtime dependency required.
"""

import re
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

EOS_ID = 3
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
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(onnx_path, opts, providers=["CPUExecutionProvider"])

    def score_candidate(self, ctx_ids_base, cand: str) -> float:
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

        neural_scores = [self.score_candidate(ctx_ids, c) for c in cands_to_rerank]
        combined = [k + alpha * r for k, r in zip(kenlm_scores, neural_scores)]

        ranked_pairs = sorted(zip(cands_to_rerank, combined), key=lambda x: -x[1])
        # Append remaining un-reranked candidates after top-K
        if len(candidates_with_scores) > rerank_k:
            ranked_pairs.extend(candidates_with_scores[rerank_k:])
        return ranked_pairs[0][0], False, ranked_pairs
