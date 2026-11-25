"""
decoder.py -- Lattice + WordArcs + KenLM 5-gram decoder for Taiwanese Bopomofo IME.
"""

import math
import re
import kenlm

from .keyboard import TONE_KEYS, VALID_BODY_KEYS, keys_to_zhuyin

LN10 = math.log(10)
TOK = re.compile(r"<E>|.")


class Decoder:
    def __init__(
        self,
        lm,
        lex,
        word_trie=None,
        sidecar=None,
        beam=32,
        topm=40,
        lm_weight=1.0,
        word_weight=0.12,
        word_len_bonus=0.4,
        top_words=15,
    ):
        self.lm = lm
        self.lex = lex
        self.word_trie = word_trie
        self.sidecar = sidecar
        self.beam = beam
        self.topm = topm
        self.w = lm_weight
        self.word_weight = word_weight
        self.word_len_bonus = word_len_bonus
        self.top_words = top_words
        self.nctx = lm.order - 1

    def _blended_lm_logprob(self, st, hist, ch: str, out_state) -> float:
        lp_nat = self.lm.BaseScore(st, ch, out_state) * LN10
        if self.sidecar is not None:
            p_user, lam = self.sidecar.user_lm_prob(hist, ch)
            if p_user is not None:
                return math.log((1.0 - lam) * math.exp(lp_nat) + lam * p_user)
        return lp_nat

    def init_state(self, ctx):
        s = kenlm.State()
        self.lm.BeginSentenceWrite(s)
        a, b = s, kenlm.State()
        for w in ctx:
            self.lm.BaseScore(a, w, b)
            a, b = b, a
        return a

    def find_word_arcs(self, obs, start_idx, max_word_len=4):
        if self.word_trie is None:
            return []
        N = len(obs)
        results = []

        def dfs(curr_idx, curr_node, total_cost, word_depth):
            if word_depth >= max_word_len or curr_idx >= N:
                return
            for L in range(1, self.lex.max_len + 1):
                if curr_idx + L > N or obs[curr_idx + L - 1] not in VALID_BODY_KEYS:
                    break
                nxt = obs[curr_idx + L] if curr_idx + L < N else None
                if nxt is not None and nxt in TONE_KEYS:
                    tone, end = nxt, curr_idx + L + 1
                else:
                    tone, end = None, curr_idx + L

                obs_body = obs[curr_idx : curr_idx + L]
                cands = self.lex.get_syl_candidates(obs_body, tone)
                for tb, t, c in cands:
                    child = curr_node.children.get((tb, t))
                    if child is not None:
                        if child.words:
                            for word, log_prior in child.words:
                                if len(word) == word_depth + 1:
                                    results.append((end, word, total_cost + c, log_prior))
                        dfs(end, child, total_cost + c, word_depth + 1)

        dfs(start_idx, self.word_trie.root, 0.0, 0)
        if len(results) > self.top_words:
            results.sort(key=lambda item: item[2] - self.word_weight * item[3])
            results = results[: self.top_words]
        return results

    def _exact_single_syl_chars(self, obs: str):
        """If obs is a single syllable, return exact-keystroke chars sorted by prior."""
        if not obs:
            return None
        if obs[-1] in TONE_KEYS:
            body, tone = obs[:-1], obs[-1]
        else:
            body, tone = obs, None
        if not body or any(ch not in VALID_BODY_KEYS for ch in body):
            return None
        if body not in self.lex.entries:
            return []
        matches = [
            (self.lex.uni.get(ch, -12.0) + lp, ch)
            for t, ch, lp in self.lex.entries[body]
            if tone is None or t == tone
        ]
        matches.sort(reverse=True)
        return [ch for _s, ch in matches]

    def decode_all(self, ctx, obs):
        N = len(obs)
        if N == 0:
            return []
        exact_chars = self._exact_single_syl_chars(obs)
        is_single_syl = exact_chars is not None
        fuzzy_penalty = 4.5 if is_single_syl else 0.0

        hist0 = (("<s>",) + tuple(ctx))[-self.nctx :]
        beams = [dict() for _ in range(N + 1)]
        beams[0][hist0] = (0.0, "", self.init_state(ctx))

        for i in range(N):
            if not beams[i]:
                continue
            hyps = sorted(beams[i].items(), key=lambda kv: -kv[1][0])[: self.beam]

            # 0. Skip stray tone keys (e.g. accidental double space/tone) so beam never stalls
            if obs[i] in TONE_KEYS:
                tgt = beams[i + 1]
                for hist, (score, text, st) in hyps:
                    s = score - 5.0
                    old = tgt.get(hist)
                    if old is None or s > old[0]:
                        tgt[hist] = (s, text, st)
                continue

            # 1. Single-character arcs
            for L in range(1, self.lex.max_len + 1):
                if i + L > N or obs[i + L - 1] not in VALID_BODY_KEYS:
                    break
                nxt = obs[i + L] if i + L < N else None
                if nxt is not None and nxt in TONE_KEYS:
                    tone, end = nxt, i + L + 1
                else:
                    tone, end = None, i + L
                cands = self.lex.cands(obs[i : i + L], tone, self.topm, fuzzy_penalty=fuzzy_penalty)
                if not cands:
                    continue
                tgt = beams[end]
                for hist, (score, text, st) in hyps:
                    for ch, cost in cands:
                        out = kenlm.State()
                        lp_nat = self._blended_lm_logprob(st, hist, ch, out)
                        s = score - cost + self.w * lp_nat
                        h2 = (hist + (ch,))[-self.nctx :]
                        old = tgt.get(h2)
                        if old is None or s > old[0]:
                            tgt[h2] = (s, text + ch, out)

            # 2. Multi-character TOCFL word arcs
            if self.word_trie is not None:
                word_arcs = self.find_word_arcs(obs, i)
                for end, word, channel_cost, log_prior in word_arcs:
                    tgt = beams[end]
                    word_chars = list(word)
                    word_bonus = self.word_weight * (log_prior + 12.0) + self.word_len_bonus * (len(word) - 1)

                    for hist, (score, text, st) in hyps:
                        cur_st = st
                        total_lm_lp = 0.0
                        for ch in word_chars:
                            nxt_st = kenlm.State()
                            total_lm_lp += self.lm.BaseScore(cur_st, ch, nxt_st)
                            cur_st = nxt_st

                        s = score - channel_cost + word_bonus + self.w * total_lm_lp * LN10
                        h2 = (hist + tuple(word_chars))[-self.nctx :]
                        old = tgt.get(h2)
                        if old is None or s > old[0]:
                            tgt[h2] = (s, text + word, cur_st)

            # 3. User-learned lexicon arcs (Sidecar)
            if self.sidecar is not None and self.sidecar.user_lexicon:
                # Parse exact syllable boundaries starting at i
                cur_pos = i
                syl_acc = []
                while cur_pos < N and len(syl_acc) < 6:
                    b_start = cur_pos
                    while cur_pos < N and obs[cur_pos] in VALID_BODY_KEYS:
                        cur_pos += 1
                    if cur_pos == b_start:
                        break
                    body = obs[b_start:cur_pos]
                    if cur_pos < N and obs[cur_pos] in TONE_KEYS:
                        tone = obs[cur_pos]
                        cur_pos += 1
                    else:
                        tone = " "
                    syl_acc.append((body, tone))
                    if len(syl_acc) >= 2:
                        u_words = self.sidecar.lookup_user_words(tuple(syl_acc))
                        if u_words:
                            tgt = beams[cur_pos]
                            for word, bonus in u_words:
                                word_chars = list(word)
                                for hist, (score, text, st) in hyps:
                                    cur_st = st
                                    total_lp = 0.0
                                    for ch in word_chars:
                                        nxt_st = kenlm.State()
                                        total_lp += self.lm.BaseScore(cur_st, ch, nxt_st)
                                        cur_st = nxt_st
                                    s = score + bonus + self.w * total_lp * LN10
                                    h2 = (hist + tuple(word_chars))[-self.nctx :]
                                    old = tgt.get(h2)
                                    if old is None or s > old[0]:
                                        tgt[h2] = (s, text + word, cur_st)

        finals = sorted(beams[N].values(), key=lambda v: -v[0])
        if finals:
            results = [(v[1], v[0]) for v in finals]
            # Exact-Keystroke Pinning: ensure at least one exact-reading char is in Top-2 for single syllable
            if exact_chars:
                exact_set = set(exact_chars)
                if not any(text in exact_set for text, _ in results[:2]):
                    pinned = next(((text, sc) for text, sc in results if text in exact_set), None)
                    if pinned is None:
                        pinned_text = exact_chars[0]
                        pinned_sc = results[0][1] - 0.01
                    else:
                        pinned_text, _ = pinned
                        pinned_sc = results[0][1] - 0.01
                        results = [r for r in results if r[0] != pinned_text]
                    results.insert(min(1, len(results)), (pinned_text, pinned_sc))
            return results

        # Fallback: preserve longest decoded prefix + show trailing unmatched keys as Zhuyin
        for k in range(N - 1, 0, -1):
            if beams[k]:
                tail_zh = keys_to_zhuyin(obs[k:])
                partial = sorted(beams[k].values(), key=lambda v: -v[0])
                return [(v[1] + tail_zh, v[0]) for v in partial]
        return []
