"""
decoder.py -- Lattice + WordArcs + KenLM 5-gram decoder for Taiwanese Bopomofo IME.
"""

import math
import re
import kenlm

from .keyboard import TONE_KEYS, VALID_BODY_KEYS, keys_to_zhuyin
from .lexicon import PARTICLE_NEUTRAL_BODIES

LN10 = math.log(10)
TOK = re.compile(r"<E>|.")


class Decoder:
    def __init__(
        self,
        lm,
        lex,
        word_trie=None,
        sidecar=None,
        beam=16,
        topm=40,
        lm_weight=1.0,
        word_weight=0.12,
        word_len_bonus=0.4,
        top_words=15,
        t3_lp=-1.0,
        t2_pen=0.0,
        t3_pen=1.5,
        skip_t3_far=True,
        lm_path=None,
    ):
        self._lm = lm
        self.lm_path = lm_path
        self.lex = lex
        self.word_trie = word_trie
        self.sidecar = sidecar
        self.beam = beam
        self.topm = topm
        self.w = lm_weight
        self.word_weight = word_weight
        self.word_len_bonus = word_len_bonus
        self.top_words = top_words
        self.t3_lp = t3_lp
        self.t2_pen = t2_pen
        self.t3_pen = t3_pen
        self.skip_t3_far = skip_t3_far
        self.nctx = (lm.order - 1) if lm is not None else 4
        self._fast = None
        if lm_path is not None:
            try:
                from .fast_decoder import FastDecoder
                self._fast = FastDecoder(
                    lm_path,
                    self.lex,
                    self.word_trie,
                    beam=self.beam,
                    topm=self.topm,
                    lm_weight=self.w,
                    word_weight=self.word_weight,
                    word_len_bonus=self.word_len_bonus,
                    top_words=self.top_words,
                    t3_lp=self.t3_lp,
                    t2_pen=self.t2_pen,
                    t3_pen=self.t3_pen,
                    skip_t3_far=self.skip_t3_far,
                )
            except ImportError:
                pass
        if self._fast is None and self._lm is None and lm_path is not None:
            self._lm = kenlm.Model(lm_path)
            self.nctx = self._lm.order - 1

    @property
    def lm(self):
        if self._lm is None and self.lm_path is not None:
            self._lm = kenlm.Model(self.lm_path)
            self.nctx = self._lm.order - 1
        return self._lm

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

        if self._fast is not None:
            if self.sidecar is not None and self._fast.cached_version() != self.sidecar.version:
                ver, u_words, ng_tot, ng_cnt = self.sidecar.export_for_fast_decoder()
                self._fast.update_personalization(ver, u_words, ng_tot, ng_cnt)
            results, matched_k = self._fast.decode_all_with_fallback(ctx, obs)
            if matched_k == 0:
                return []
            if matched_k < N:
                tail_zh = keys_to_zhuyin(obs[matched_k:])
                return [(text + tail_zh, sc) for text, sc in results]
            return results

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
                cands = self.lex.cands(obs[i : i + L], tone, self.topm)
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

            # 3. User-learned lexicon & corrections.pkl arcs (Sidecar)
            if self.sidecar is not None and (self.sidecar.user_lexicon or self.sidecar.corrections_lexicon):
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
            return [(v[1], v[0]) for v in finals]

        # Fallback: preserve longest decoded prefix + show trailing unmatched keys as Zhuyin
        for k in range(N - 1, 0, -1):
            if beams[k]:
                tail_zh = keys_to_zhuyin(obs[k:])
                partial = sorted(beams[k].values(), key=lambda v: -v[0])
                return [(v[1] + tail_zh, v[0]) for v in partial]
        return []

    def char_candidates(self, ctx, target_syl: str, suffix_chars=None, top_n: int = 36):
        """
        Return single-character candidates for target_syl ranked by KenLM (left + right context)
        + reading prior + PersonalizationSidecar.
        """
        if not target_syl:
            return []
        if target_syl[-1] in TONE_KEYS:
            body, tone = target_syl[:-1], target_syl[-1]
        else:
            body, tone = target_syl, None

        exact_best = {}  # ch -> reading_lp
        if body in self.lex.entries:
            for t, ch, lp in self.lex.entries[body]:
                if tone is None or t == tone or (tone == " " and t == "7" and body in PARTICLE_NEUTRAL_BODIES):
                    if ch not in exact_best or lp > exact_best[ch]:
                        exact_best[ch] = lp

        st = self.init_state(ctx)
        hist = (("<s>",) + tuple(ctx))[-self.nctx :]
        suf = list(suffix_chars) if suffix_chars else []

        scored = []
        for ch, lp_read in exact_best.items():
            out = kenlm.State()
            lm_score = self._blended_lm_logprob(st, hist, ch, out)
            cur_st = out
            for sch in suf:
                nxt = kenlm.State()
                lm_score += self.lm.BaseScore(cur_st, sch, nxt) * LN10
                cur_st = nxt
            total = lm_score + 0.5 * lp_read
            scored.append((total, ch))

        scored.sort(key=lambda x: -x[0])
        return [ch for _sc, ch in scored[:top_n]]
