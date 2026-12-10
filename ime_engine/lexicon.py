"""
lexicon.py -- Precompilable Lexicon and TOCFL WordTrie for fast IME startup.
"""

import json
import math
import os
import pickle
import re
from collections import Counter, defaultdict

from .keyboard import (
    P_SPACE_DROP,
    P_TONE_DROP,
    to_keys,
)

CJK = re.compile(r"[\u4e00-\u9fff]")

# High-frequency modal particles: users routinely type Space (1st tone) instead of 7 (neutral tone)
PARTICLE_NEUTRAL_BODIES = frozenset({
    "a8",  # ㄇㄚ (嗎、嘛)
    "sk",  # ㄋㄜ (呢)
    "18",  # ㄅㄚ (吧)
    "8",   # ㄚ (啊)
    "x8",  # ㄌㄚ (啦)
    "ak",  # ㄇㄜ (麼)
})
PARTICLE_NEUTRAL_PENALTY = 0.8

# High-frequency Taiwanese colloquial interjections (1st tone Space)
CUSTOM_INTERJECTIONS = [
    ("o", " ", "欸", -0.05),   # ㄟˉ -> 欸
    ("p", " ", "嗯", -0.05),   # ㄣˉ -> 嗯
    ("c8", " ", "蛤", -0.05),  # ㄏㄚˉ -> 蛤
    ("i", " ", "喔", -0.05),   # ㄛˉ -> 喔
    ("i", " ", "哦", -0.15),   # ㄛˉ -> 哦
    ("c/", " ", "哼", -0.05),  # ㄏㄥˉ -> 哼
]


def _tone_cost(obs_tone, target_tone: str, target_body: str):
    """Return channel cost for matching obs_tone against target_tone, or None if disallowed."""
    if obs_tone is None:
        pd = P_SPACE_DROP if target_tone == " " else P_TONE_DROP
        return -math.log(pd)
    if target_tone == obs_tone:
        return 0.0
    if obs_tone == " " and target_tone == "7" and target_body in PARTICLE_NEUTRAL_BODIES:
        return PARTICLE_NEUTRAL_PENALTY
    return None


class WordTrieNode:
    __slots__ = ("children", "words")

    def __init__(self):
        self.children = {}  # (body, tone) -> WordTrieNode
        self.words = []     # [(word, log_prior)]


class WordTrie:
    def __init__(self, json_path=None):
        self.root = WordTrieNode()
        if json_path:
            with open(json_path, "r", encoding="utf-8") as f:
                words = json.load(f)
            for item in words:
                if len(item["word"]) < 2:
                    continue
                node = self.root
                for body, tone in item["syls"]:
                    node = node.children.setdefault((body, tone), WordTrieNode())
                node.words.append((item["word"], item.get("log_prior", -10.0)))

    def save(self, pkl_path: str):
        with open(pkl_path, "wb") as f:
            pickle.dump(self.root, f, protocol=pickle.HIGHEST_PROTOCOL)

    @classmethod
    def load(cls, pkl_path: str) -> "WordTrie":
        obj = cls(json_path=None)
        with open(pkl_path, "rb") as f:
            obj.root = pickle.load(f)
        return obj


class Lexicon:
    """Character-reading lexicon with error-tolerant syllable matching."""

    def __init__(self):
        self.uni = {}
        self.entries = defaultdict(list)
        self.pairs = set()
        self.by_len = defaultdict(list)
        self.max_len = 0
        self._all_cache = {}
        self._cache = {}
        self._syl_cache = {}
        self._tagged_cache = {}
        self.valid_syl_tones = None

    @classmethod
    def build_from_corpus(
        cls,
        char_file,
        reading_file=None,
        tocfl_char_file=None,
        moe_dir=None,
        text_corpus_file=None,
        max_text_lines=500000,
        g2pw_lines=30000,
        min_freq=2,
        alpha=0.1,
    ):
        import ctypes
        import glob
        import sys
        import jieba
        from pypinyin import Style, pinyin

        lex = cls()
        cnt = Counter()
        with open(char_file, encoding="utf-8") as f:
            for line in f:
                cnt.update(w for w in line.split() if CJK.fullmatch(w))
        total = sum(cnt.values())
        lex.uni = {c: math.log(n / total) for c, n in cnt.items() if n >= min_freq}

        # 1. Load Taiwan MOE whitelist (MONOPHONIC_CHARS.txt + POLYPHONIC_CHARS.txt)
        moe_whitelist = defaultdict(set)
        if moe_dir and os.path.isdir(moe_dir):
            for fname in ("MONOPHONIC_CHARS.txt", "POLYPHONIC_CHARS.txt"):
                fpath = os.path.join(moe_dir, fname)
                if os.path.exists(fpath):
                    with open(fpath, encoding="utf-8") as f:
                        for line in f:
                            parts = line.strip().split("\t")
                            if len(parts) != 2:
                                continue
                            ch, zh = parts
                            if not CJK.fullmatch(ch):
                                continue
                            # G2PW format uses 1..5 at end; convert 1 -> ' ' (or no mark) for to_keys
                            if zh and zh[-1] in "12345":
                                zh_norm = zh[:-1] + ("1" if zh[-1] == "1" else zh[-1])
                            else:
                                zh_norm = zh
                            body, tone = to_keys(zh_norm)
                            if body:
                                moe_whitelist[ch].add((body, tone))

        reads = defaultdict(float)

        # 2. Corpus reading statistics for real P(reading | char): prefer G2PW inference when available
        used_g2pw = False
        if text_corpus_file and os.path.exists(text_corpus_file) and moe_dir and os.path.exists(os.path.join(moe_dir, "g2pw.onnx")):
            try:
                for so_path in sorted(glob.glob(os.path.join(sys.prefix, "lib", "python*", "site-packages", "nvidia", "*", "lib", "*.so*"))):
                    try:
                        ctypes.CDLL(so_path, mode=ctypes.RTLD_GLOBAL)
                    except OSError:
                        pass
                import onnxruntime as ort
                from g2pw import G2PWConverter

                use_cuda = "CUDAExecutionProvider" in ort.get_available_providers()
                conv = G2PWConverter(
                    model_dir=moe_dir,
                    style="bopomofo",
                    enable_non_tradional_chinese=True,
                    use_cuda=use_cuda,
                    batch_size=256,
                )
                used_g2pw = True
                limit = g2pw_lines if g2pw_lines else max_text_lines
                batch = []
                processed = 0
                with open(text_corpus_file, encoding="utf-8") as f:
                    for idx, line in enumerate(f):
                        if limit and idx >= limit:
                            break
                        s = line.strip()
                        if not s:
                            continue
                        batch.append(s)
                        if len(batch) >= 2000:
                            for sent, zh_list in zip(batch, conv(batch)):
                                for ch, zh in zip(sent, zh_list):
                                    if zh and ch in lex.uni:
                                        body, tone = to_keys(zh)
                                        if body and (not moe_whitelist or ch not in moe_whitelist or (body, tone) in moe_whitelist[ch]):
                                            reads[(body, tone, ch)] += 1.0
                            processed += len(batch)
                            batch.clear()
                            if processed % 10000 == 0:
                                print(f"  [G2PW] processed {processed} lines...", flush=True)
                    if batch:
                        for sent, zh_list in zip(batch, conv(batch)):
                            for ch, zh in zip(sent, zh_list):
                                if zh and ch in lex.uni:
                                    body, tone = to_keys(zh)
                                    if body and (not moe_whitelist or ch not in moe_whitelist or (body, tone) in moe_whitelist[ch]):
                                        reads[(body, tone, ch)] += 1.0
                        processed += len(batch)
                print(f"  [G2PW] finished {processed} lines (use_cuda={use_cuda})", flush=True)
            except Exception as exc:
                print(f"  [G2PW] unavailable ({exc}), falling back to jieba+pypinyin", flush=True)
                used_g2pw = False

        if not used_g2pw and text_corpus_file and os.path.exists(text_corpus_file):
            with open(text_corpus_file, encoding="utf-8") as f:
                for idx, line in enumerate(f):
                    if max_text_lines and idx >= max_text_lines:
                        break
                    line = line.strip()
                    if not line:
                        continue
                    for word in jieba.cut(line):
                        if not any(CJK.fullmatch(c) for c in word):
                            continue
                        pys = pinyin(word, style=Style.BOPOMOFO, heteronym=False, errors="ignore")
                        if len(pys) != len(word):
                            continue
                        for ch, py_item in zip(word, pys):
                            if ch not in lex.uni or not py_item:
                                continue
                            body, tone = to_keys(py_item[0])
                            if not body:
                                continue
                            if moe_whitelist and ch in moe_whitelist and (body, tone) not in moe_whitelist[ch]:
                                continue
                            reads[(body, tone, ch)] += 1.0
        elif not used_g2pw and reading_file and os.path.exists(reading_file):
            with open(reading_file, encoding="utf-8") as f:
                for line in f:
                    d = json.loads(line)
                    for seg in d["segments"]:
                        if seg["type"] != "zh":
                            continue
                        for ch, cs in zip(seg["text"], seg["clean_syls"]):
                            if ch in lex.uni:
                                reads[(cs[:-1], cs[-1], ch)] += 1.0

        # Ensure all valid MOE readings (or pypinyin fallback for chars outside MOE) exist
        char_valid_readings = defaultdict(set)
        for (b, t, ch) in reads:
            char_valid_readings[ch].add((b, t))
        for ch in lex.uni:
            if moe_whitelist and ch in moe_whitelist:
                for b, t in moe_whitelist[ch]:
                    char_valid_readings[ch].add((b, t))
            elif not char_valid_readings[ch]:
                for rd in pinyin(ch, style=Style.BOPOMOFO, heteronym=True)[0]:
                    body, tone = to_keys(rd)
                    if body:
                        char_valid_readings[ch].add((body, tone))

        tot = Counter()
        for (_b, _t, ch), c in reads.items():
            tot[ch] += c

        for ch, valid_set in char_valid_readings.items():
            v_cnt = len(valid_set)
            if v_cnt == 0:
                continue
            denom = tot[ch] + alpha * v_cnt
            for b, t in valid_set:
                c = reads.get((b, t, ch), 0.0)
                lp = math.log((c + alpha) / denom)
                lex.entries[b].append((t, ch, lp))
                lex.pairs.add((b, t, ch))

        for b in lex.entries:
            lex.by_len[len(b)].append(b)
        lex.max_len = max(lex.by_len) if lex.by_len else 0
        lex._apply_custom_interjections()
        lex._calibrate_reading_priors()
        return lex

    def save(self, pkl_path: str):
        data = {
            "uni": self.uni,
            "entries": dict(self.entries),
            "pairs": self.pairs,
            "by_len": dict(self.by_len),
            "max_len": self.max_len,
        }
        with open(pkl_path, "wb") as f:
            pickle.dump(data, f, protocol=pickle.HIGHEST_PROTOCOL)

    @classmethod
    def load(cls, pkl_path: str) -> "Lexicon":
        with open(pkl_path, "rb") as f:
            data = pickle.load(f)
        lex = cls()
        lex.uni = data["uni"]
        lex.entries = defaultdict(list, data["entries"])
        lex.pairs = data["pairs"]
        lex.by_len = defaultdict(list, data["by_len"])
        lex.max_len = data["max_len"]
        lex._apply_custom_interjections()
        lex._calibrate_reading_priors()
        return lex

    def _calibrate_reading_priors(self):
        """Penalize ultra-rare/dialect chars with inflated single-reading priors."""
        for body, lst in self.entries.items():
            self.entries[body] = [
                (
                    t,
                    ch,
                    (lp - 3.0) if self.uni.get(ch, -20.0) < -11.5 else lp,
                )
                for t, ch, lp in lst
            ]

    def _apply_custom_interjections(self):
        for body, tone, ch, lp in CUSTOM_INTERJECTIONS:
            if ch not in self.uni:
                self.uni[ch] = -7.5
            entries = self.entries[body]
            self.entries[body] = [(t, c, p) for t, c, p in entries if not (t == tone and c == ch)]
            self.entries[body].append((tone, ch, lp))
            self.pairs.add((body, tone, ch))
            if body not in self.by_len[len(body)]:
                self.by_len[len(body)].append(body)
                self.max_len = max(self.max_len, len(body))

    def _match_body_costs(self, obs_body: str):
        if obs_body in self.entries:
            return {obs_body: 0.0}
        return {}

    def get_syl_candidates(self, obs_body: str, obs_tone):
        key = (obs_body, obs_tone)
        hit = self._syl_cache.get(key)
        if hit is not None:
            return hit
        res = []
        best_body_costs = self._match_body_costs(obs_body)
        for tb, cost in best_body_costs.items():
            tones = {t for t, _, _ in self.entries[tb]}
            for tone in tones:
                tc = _tone_cost(obs_tone, tone, tb)
                if tc is None:
                    continue
                res.append((tb, tone, cost + tc))
        self._syl_cache[key] = res
        return res

    def all_costs(self, obs_body: str, obs_tone):
        key = (obs_body, obs_tone)
        hit = self._all_cache.get(key)
        if hit is not None:
            return hit
        best = {}
        best_body_costs = self._match_body_costs(obs_body)
        for tb, cost in best_body_costs.items():
            for tone, ch, lp in self.entries[tb]:
                tc = _tone_cost(obs_tone, tone, tb)
                if tc is None:
                    continue
                c = cost + tc - lp
                if ch not in best or c < best[ch]:
                    best[ch] = c
        self._all_cache[key] = best
        return best

    def cands(self, obs_body: str, obs_tone, topm: int):
        key = (obs_body, obs_tone)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        best = self.all_costs(obs_body, obs_tone)
        ranked = sorted(best.items(), key=lambda kv: kv[1] - self.uni[kv[0]])[:topm]
        self._cache[key] = ranked
        return ranked

    def _ensure_vgd_index(self):
        if getattr(self, "valid_syl_tones", None) is None:
            self.valid_syl_tones = {(b, t) for b, items in self.entries.items() for t, _, _ in items}
            for b in PARTICLE_NEUTRAL_BODIES:
                self.valid_syl_tones.add((b, " "))
            self._tagged_cache = {}

    def is_exact_valid(self, obs_body: str, obs_tone) -> bool:
        self._ensure_vgd_index()
        if obs_tone is not None:
            return (obs_body, obs_tone) in self.valid_syl_tones
        return obs_body in self.entries

    def tagged_cands(self, obs_body: str, obs_tone, topm: int):
        """Return exact-match candidates as (core, [], [])."""
        self._ensure_vgd_index()
        key = (obs_body, obs_tone, topm)
        hit = self._tagged_cache.get(key)
        if hit is not None:
            return hit

        best = {}
        if obs_body in self.entries:
            for tone, ch, lp in self.entries[obs_body]:
                tc = _tone_cost(obs_tone, tone, obs_body)
                if tc is None:
                    continue
                c = tc - lp
                if ch not in best or c < best[ch]:
                    best[ch] = c

        core = sorted(best.items(), key=lambda kv: kv[1] - self.uni[kv[0]])[:topm]
        res = (core, [], [])
        self._tagged_cache[key] = res
        return res
