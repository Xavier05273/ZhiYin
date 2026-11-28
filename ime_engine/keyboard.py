"""
keyboard.py -- Standard Daqian (大千) Bopomofo keyboard layout, physical key
stagger distances, asymmetric phonetic confusion priors, and key-to-Zhuyin display.
"""

import math
from collections import defaultdict
from functools import lru_cache

ZHUYIN_CHARS = "ㄅㄉㄓㄚㄞㄢㄦㄆㄊㄍㄐㄔㄗㄧㄛㄟㄣㄇㄋㄎㄑㄕㄘㄨㄜㄠㄤㄈㄌㄏㄒㄖㄙㄩㄝㄡㄥ"
DAQIAN_KEYS = "125890-qwertyuiopasdfghjkl;zxcvbnm,./"

KEYS = dict(zip(ZHUYIN_CHARS, DAQIAN_KEYS))
KEY_TO_ZHUYIN = dict(zip(DAQIAN_KEYS, ZHUYIN_CHARS))
VALID_BODY_KEYS = set(DAQIAN_KEYS)

TONE = {"1": " ", "2": "6", "ˊ": "6", "3": "3", "ˇ": "3", "4": "4", "ˋ": "4", "5": "7", "˙": "7"}
TONE_KEYS = set(" 3467")
TONE_DISPLAY = {" ": "ˉ", "6": "ˊ", "3": "ˇ", "4": "ˋ", "7": "˙"}
MEDIAL_KEYS = set("ujm")

# Physical ANSI QWERTY coordinates (with row stagger in key-width units u)
ROWS = ["1234567890-", "qwertyuiop", "asdfghjkl;", "zxcvbnm,./"]
ROW_OFFSETS = [0.0, 0.5, 0.75, 1.25]

KEY_COORDS = {}
for r, (row_str, offset) in enumerate(zip(ROWS, ROW_OFFSETS)):
    for c, ch in enumerate(row_str):
        KEY_COORDS[ch] = (c + offset + 0.5, float(r))


def physical_distance(k1: str, k2: str) -> float:
    x1, y1 = KEY_COORDS[k1]
    x2, y2 = KEY_COORDS[k2]
    return math.sqrt((x1 - x2) ** 2 + (y1 - y2) ** 2)


# Physical neighbor weights (d <= 1.85u, Gaussian decay)
NEIGHBOR_WEIGHTS = defaultdict(dict)
for k1 in VALID_BODY_KEYS:
    weights = {}
    for k2 in VALID_BODY_KEYS:
        if k1 == k2:
            continue
        d = physical_distance(k1, k2)
        if d <= 1.85:
            weights[k2] = math.exp(-1.5 * d * d)
    tot = sum(weights.values())
    if tot > 0:
        for k2, w in weights.items():
            NEIGHBOR_WEIGHTS[k1][k2] = w / tot

# Asymmetric phonetic confusion rules: (target_zhuyin, typed_zhuyin, prob)
CONFUSE_RULES = [
    ("ㄓ", "ㄗ", 0.10), ("ㄗ", "ㄓ", 0.02),
    ("ㄔ", "ㄘ", 0.10), ("ㄘ", "ㄔ", 0.02),
    ("ㄕ", "ㄙ", 0.10), ("ㄙ", "ㄕ", 0.02),
    ("ㄖ", "ㄌ", 0.06), ("ㄌ", "ㄖ", 0.02),
    ("ㄥ", "ㄣ", 0.09), ("ㄣ", "ㄥ", 0.03),
    ("ㄤ", "ㄢ", 0.09), ("ㄢ", "ㄤ", 0.03),
    ("ㄛ", "ㄡ", 0.05), ("ㄡ", "ㄛ", 0.05),
    ("ㄜ", "ㄝ", 0.05), ("ㄝ", "ㄜ", 0.05),
    ("ㄈ", "ㄏ", 0.05), ("ㄏ", "ㄈ", 0.05),
]

CONFUSE_PROB = defaultdict(dict)
for src, dst, p in CONFUSE_RULES:
    CONFUSE_PROB[KEYS[src]][KEYS[dst]] = p

P_ADJ = 0.04
P_TRANS = 0.02
P_DEL = 0.015
P_SPACE_DROP = 0.20
P_TONE_DROP = 0.05


@lru_cache(maxsize=None)
def key_prob(kt: str, ko: str) -> float:
    """P(observed key ko | intended key kt)."""
    conf_targets = CONFUSE_PROB.get(kt, {})
    p_conf_tot = sum(conf_targets.values())
    rest = 1.0 - p_conf_tot
    p = 0.0
    if ko in conf_targets:
        p += conf_targets[ko]
    nb_weights = NEIGHBOR_WEIGHTS.get(kt, {})
    if ko in nb_weights:
        p += rest * P_ADJ * nb_weights[ko]
    if ko == kt:
        p += rest * (1.0 - P_ADJ)
    return p


@lru_cache(maxsize=None)
def key_prob_tagged(kt: str, ko: str):
    """Return (P(ko | kt), is_adj_only) to separate phonetic confusion from physical neighbors."""
    conf_targets = CONFUSE_PROB.get(kt, {})
    p_conf_tot = sum(conf_targets.values())
    rest = 1.0 - p_conf_tot
    p = 0.0
    is_adj_only = False
    if ko in conf_targets:
        p += conf_targets[ko]
    nb_weights = NEIGHBOR_WEIGHTS.get(kt, {})
    if ko in nb_weights:
        p += rest * P_ADJ * nb_weights[ko]
        if ko not in conf_targets:
            is_adj_only = True
    if ko == kt:
        p += rest * (1.0 - P_ADJ)
    return p, is_adj_only


def to_keys(syl: str):
    """Convert a Bopomofo syllable string to (body_keys, tone_key)."""
    body, tone = "", " "
    for ch in syl:
        if ch in TONE:
            tone = TONE[ch]
        elif ch in KEYS:
            body += KEYS[ch]
    return body, tone


def keys_to_zhuyin(keys: str) -> str:
    """Convert raw Daqian key sequence to readable Zhuyin symbols for display."""
    out = []
    for ch in keys:
        if ch in KEY_TO_ZHUYIN:
            out.append(KEY_TO_ZHUYIN[ch])
        elif ch in TONE_DISPLAY:
            if ch != " ":
                out.append(TONE_DISPLAY[ch])
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out).strip()
