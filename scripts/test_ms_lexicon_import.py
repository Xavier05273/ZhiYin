"""
test_ms_lexicon_import.py -- Self-test for ime_engine/ms_lexicon_import.py.

No KenLM/models needed: exercises Big5 + UTF-8 text parsing (real
Microsoft export format incl. U+3000 padding), synthetic TCEUDP.UPT
binary parsing, denied auto-learn files, and sidecar import semantics
(pinned visibility, blocked words, stale pruning on re-import).

    python scripts/test_ms_lexicon_import.py
"""

import os
import pickle
import struct
import sys
import tempfile
import time

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from ime_engine.keyboard import to_keys
from ime_engine.ms_lexicon_import import load_phrase_file, parse_upt
from ime_engine.personalization import PersonalizationSidecar

INITIALS = ["", "ㄅ", "ㄆ", "ㄇ", "ㄈ", "ㄉ", "ㄊ", "ㄋ", "ㄌ", "ㄍ", "ㄎ", "ㄏ",
            "ㄐ", "ㄑ", "ㄒ", "ㄓ", "ㄔ", "ㄕ", "ㄖ", "ㄗ", "ㄘ", "ㄙ"]
MEDIALS = ["", "ㄧ", "ㄨ", "ㄩ"]
FINALS = ["", "ㄚ", "ㄛ", "ㄜ", "ㄝ", "ㄞ", "ㄟ", "ㄠ", "ㄡ", "ㄢ", "ㄣ", "ㄤ", "ㄥ", "ㄦ"]
TONES = {"ˉ": 1, "ˊ": 2, "ˇ": 3, "ˋ": 4, "˙": 5}


def encode_code(syl: str) -> int:
    tone = 1
    body = ""
    for ch in syl:
        if ch in TONES:
            tone = TONES[ch]
        else:
            body += ch
    ini = med = fin = 0
    if body and body[0] in INITIALS:
        ini = INITIALS.index(body[0])
        body = body[1:]
    if body and body[0] in MEDIALS:
        med = MEDIALS.index(body[0])
        body = body[1:]
    if body:
        assert len(body) == 1 and body[0] in FINALS, body
        fin = FINALS.index(body[0])
    return (ini << 11) | (med << 9) | (fin << 5) | (tone << 2)


def build_upt(entries) -> bytes:
    records = b""
    for word, syls in entries:
        n = len(word)
        base = 2 + 4 * n + 4 + 2 * n
        rec_len = max(24, (base + 3) // 4 * 4 + 4)
        rec = bytearray(rec_len)
        struct.pack_into("<H", rec, 0, rec_len)
        for i, syl in enumerate(syls):
            struct.pack_into("<H", rec, 2 + 4 * i, encode_code(syl))
        rec[6 + 4 * n:6 + 4 * n + 2 * n] = word.encode("utf-16-le")
        records += bytes(rec)
    header = bytearray(128)
    header[:8] = b"USERDEFP"
    struct.pack_into("<I", header, 0x10, 128)
    struct.pack_into("<I", header, 0x14, 128 + len(records))
    struct.pack_into("<I", header, 0x18, 128 + len(records))
    struct.pack_into("<I", header, 0x1C, len(entries))
    return bytes(header) + records


def syl_tuple(*syls):
    return tuple(to_keys(s) for s in syls)


def main():
    tmp = tempfile.mkdtemp(prefix="zhiyin_ms_import_test_")

    # ---- 1. Big5 exported .txt (real MS export format) ----
    pad = "\u3000"
    lines = [
        "置中  ㄓ%s%sˋ ㄓㄨㄥˉ" % (pad, pad),      # ㄓˋ padded to fixed width
        "客服  ㄎ%sㄜˋ ㄈㄨ%sˊ" % (pad, pad),
        "巴龍 ㄅ%sㄚ%s ㄌㄨㄥˊ" % (pad, pad),       # first syllable: no tone mark
        "程式碼 ㄔㄥˊ ㄕ　ˋ ㄇㄚˇ",
        "只有詞彙沒有注音",                            # word-only line -> skipped
    ]
    txt_path = os.path.join(tmp, "phrase.txt")
    with open(txt_path, "wb") as f:
        f.write(("\r\n".join(lines) + "\r\n").encode("cp950"))
    entries, stats, _fp, source = load_phrase_file(txt_path)
    words = [w for w, _ in entries]
    assert "置中" in words and "客服" in words and "巴龍" in words and "程式碼" in words, words
    assert dict(entries)["置中"] == syl_tuple("ㄓˋ", "ㄓㄨㄥˉ"), dict(entries)["置中"]
    assert dict(entries)["巴龍"] == syl_tuple("ㄅㄚ", "ㄌㄨㄥˊ"), dict(entries)["巴龍"]
    assert stats.get("skipped_no_reading") == 1, stats
    print("PASS big5 text export:", stats)

    # ---- 2. UTF-8 text ----
    utf8_path = os.path.join(tmp, "phrase_utf8.txt")
    with open(utf8_path, "w", encoding="utf-8") as f:
        f.write("置中 ㄓˋ ㄓㄨㄥˉ\n")
    entries, _stats, _fp, _src = load_phrase_file(utf8_path)
    assert entries == [("置中", syl_tuple("ㄓˋ", "ㄓㄨㄥˉ"))], entries
    print("PASS utf-8 text export")

    # ---- 3. Synthetic TCEUDP.UPT ----
    upt_entries = [
        ("置中", ["ㄓˋ", "ㄓㄨㄥˉ"]),
        ("程式碼", ["ㄔㄥˊ", "ㄕˋ", "ㄇㄚˇ"]),
        ("測", ["ㄘㄜˋ"]),                                        # single char -> skipped
        ("一二三四五六七", ["ㄧˉ", "ㄦˋ", "ㄙㄢˉ", "ㄙˋ", "ㄨˇ", "ㄌㄧㄡˋ", "ㄑㄧˉ"]),  # >6 -> skipped
    ]
    upt_data = build_upt(upt_entries)
    entries, stats = parse_upt(upt_data)
    got = dict(entries)
    assert got.get("置中") == syl_tuple("ㄓˋ", "ㄓㄨㄥˉ"), got
    assert got.get("程式碼") == syl_tuple("ㄔㄥˊ", "ㄕˋ", "ㄇㄚˇ"), got
    assert stats["skipped_single_char"] == 1, stats
    assert stats["skipped_too_long"] == 1, stats
    print("PASS upt binary:", stats)

    # ---- 4. Empty-template UPT (no phrases created yet) ----
    empty = bytearray(128)
    empty[:8] = b"USERDEFP"
    struct.pack_into("<I", empty, 0x10, 128)
    struct.pack_into("<I", empty, 0x14, 128)
    struct.pack_into("<I", empty, 0x18, 128)
    entries, stats = parse_upt(bytes(empty))
    assert entries == [] and stats["total_records"] == 0, (entries, stats)
    print("PASS empty upt template")

    # ---- 5. Auto-learned stores are refused ----
    for name in ("TCHFTL.DAT", "TCLRN.IMD", "TCEUDPX.UPT"):
        bad = os.path.join(tmp, name)
        with open(bad, "wb") as f:
            f.write(b"x" * 200)
        try:
            load_phrase_file(bad)
            raise AssertionError(f"{name} should have been refused")
        except ValueError as e:
            assert "refusing" in str(e), e
    print("PASS denied auto-learn files refused")

    # ---- 6. Sidecar import semantics ----
    corrections_path = os.path.join(tmp, "corrections.pkl")
    with open(corrections_path, "wb") as f:
        pickle.dump({"lexicon": {}, "blocked": {"封鎖詞"}}, f)

    zhong_syls = syl_tuple("ㄓˋ", "ㄓㄨㄥˉ")
    code_syls = syl_tuple("ㄔㄥˊ", "ㄕˋ", "ㄇㄚˇ")
    blocked_syls = syl_tuple("ㄈㄥˉ", "ㄙㄨㄛˇ", "ㄘˊ")
    sidecar = PersonalizationSidecar(os.path.join(tmp, "user_memory.db"), corrections_path)

    res = sidecar.import_user_phrases(
        [("置中", zhong_syls), ("程式碼", code_syls), ("封鎖詞", blocked_syls)],
        source="ms-bopomofo",
    )
    assert res["imported"] == 2 and res["skipped_blocked"] == 1, res
    hits = dict(sidecar.lookup_user_words(zhong_syls))
    assert "置中" in hits and hits["置中"] > 0, hits
    _ver, user_words, _nt, _nc = sidecar.export_for_fast_decoder()
    assert any(w == "置中" for _sk, w, _b in user_words), user_words
    print("PASS sidecar import + lookup:", res)

    if hasattr(sidecar, "lex_last_used"):
        # Pinned/manual phrases must not time-decay away (learned words do).
        sidecar.lex_last_used[(zhong_syls, "置中")] = time.time() - 365 * 86400
        hits = dict(sidecar.lookup_user_words(zhong_syls))
        assert "置中" in hits, hits
        print("PASS pinned phrase exempt from time decay")

    # Re-import without 程式碼 -> stale entry from same source is pruned.
    res = sidecar.import_user_phrases([("置中", zhong_syls)], source="ms-bopomofo")
    assert res["removed_stale"] == 1, res
    assert dict(sidecar.lookup_user_words(code_syls)).get("程式碼") is None
    print("PASS stale pruning on re-import:", res)

    sidecar.set_meta("probe", "42")
    assert sidecar.get_meta("probe") == "42"
    print("PASS meta round-trip")
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
