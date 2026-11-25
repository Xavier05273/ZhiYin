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
    MEDIAL_KEYS,
    P_DEL,
    P_SPACE_DROP,
    P_TONE_DROP,
    P_TRANS,
    key_prob,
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
    pd = P_SPACE_DROP if target_tone == " " else P_TONE_DROP
    if obs_tone is None:
        return -math.log(pd)
    if target_tone == obs_tone:
        return -math.log(1 - pd)
    if obs_tone == " " and target_tone == "7" and target_body in PARTICLE_NEUTRAL_BODIES:
        return -math.log(1 - P_SPACE_DROP) + PARTICLE_NEUTRAL_PENALTY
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

    @classmethod
    def build_from_corpus(cls, char_file, reading_file=None, tocfl_char_file=None, min_freq=2, pseudo=0.1):
        from pypinyin import Style, pinyin

        lex = cls()
        cnt = Counter()
        with open(char_file, encoding="utf-8") as f:
            for line in f:
                cnt.update(w for w in line.split() if CJK.fullmatch(w))
        total = sum(cnt.values())
        lex.uni = {c: math.log(n / total) for c, n in cnt.items() if n >= min_freq}

        reads = defaultdict(float)
        if reading_file and os.path.exists(reading_file):
            with open(reading_file, encoding="utf-8") as f:
                for line in f:
                    d = json.loads(line)
                    for seg in d["segments"]:
                        if seg["type"] != "zh":
                            continue
                        for ch, cs in zip(seg["text"], seg["clean_syls"]):
                            if ch in lex.uni:
                                reads[(cs[:-1], cs[-1], ch)] += 1

        if tocfl_char_file and os.path.exists(tocfl_char_file):
            with open(tocfl_char_file, "r", encoding="utf-8") as f:
                corrections = json.load(f)
            for ch, reading_list in corrections.items():
                if ch in lex.uni:
                    for r_item in reading_list:
                        reads[(r_item["body"], r_item["tone"], ch)] += r_item["count"]

        for ch in lex.uni:
            for rd in pinyin(ch, style=Style.BOPOMOFO, heteronym=True)[0]:
                body, tone = to_keys(rd)
                if body and (body, tone, ch) not in reads:
                    reads[(body, tone, ch)] = pseudo

        tot = Counter()
        for (_, _, ch), c in reads.items():
            tot[ch] += c

        for (b, t, ch), c in reads.items():
            lex.entries[b].append((t, ch, math.log(c / tot[ch])))
            lex.pairs.add((b, t, ch))

        for b in lex.entries:
            lex.by_len[len(b)].append(b)
        lex.max_len = max(lex.by_len) if lex.by_len else 0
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
        return lex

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
        best_body_costs = {}
        # 1. Equal-length substitution + transposition
        for tb in self.by_len.get(len(obs_body), ()):
            if len(tb) == 2 and tb[0] == obs_body[1] and tb[1] == obs_body[0]:
                c_trans = -math.log(P_TRANS)
                if tb not in best_body_costs or c_trans < best_body_costs[tb]:
                    best_body_costs[tb] = c_trans
                continue

            cost, errs, ok = 0.0, 0, True
            for kt, ko in zip(tb, obs_body):
                p = key_prob(kt, ko)
                if p == 0:
                    ok = False
                    break
                if kt != ko:
                    errs += 1
                    if errs > 2:
                        ok = False
                        break
                cost -= math.log(p)
            if ok and (tb not in best_body_costs or cost < best_body_costs[tb]):
                best_body_costs[tb] = cost

        # 2. Missing medial key (deletion)
        for tb in self.by_len.get(len(obs_body) + 1, ()):
            if len(tb) == 3 and tb[1] in MEDIAL_KEYS:
                if tb[0] == obs_body[0] and tb[2] == obs_body[1]:
                    c_del = -math.log(P_DEL)
                    if tb not in best_body_costs or c_del < best_body_costs[tb]:
                        best_body_costs[tb] = c_del

        return best_body_costs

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

    def all_costs(self, obs_body: str, obs_tone, fuzzy_penalty: float = 0.0):
        key = (obs_body, obs_tone, fuzzy_penalty)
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
                extra = fuzzy_penalty if (tb != obs_body or (obs_tone is not None and tone != obs_tone)) else 0.0
                c = cost + tc + extra - lp
                if ch not in best or c < best[ch]:
                    best[ch] = c
        self._all_cache[key] = best
        return best

    def cands(self, obs_body: str, obs_tone, topm: int, fuzzy_penalty: float = 0.0):
        key = (obs_body, obs_tone, fuzzy_penalty)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        best = self.all_costs(obs_body, obs_tone, fuzzy_penalty=fuzzy_penalty)
        ranked = sorted(best.items(), key=lambda kv: kv[1] - self.uni[kv[0]])[:topm]
        self._cache[key] = ranked
        return ranked
