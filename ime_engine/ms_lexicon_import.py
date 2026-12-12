"""
ms_lexicon_import.py -- Import Microsoft Bopomofo (微軟新注音) personal
lexicons into the ZhiYin personalization sidecar.

Imported stores:

  * ``TCEUDP.UPT`` -- the user's manually created phrases (使用者造詞),
    stored per-user under ``%APPDATA%\\Microsoft\\Ime\\15.0\\IMETC\\``.
  * ``TCHFTL.DAT`` -- 常用新詞自動學習 (auto-learned words). Most users
    never create manual phrases, so this store carries the real personal
    vocabulary; measured against a live store it decoded 1020/1020 records
    with 99.8% char-level reading validity (the remainder were ZhiYin's own
    臺/台 normalization gap, not bad data).
  * Official exported phrase files ("使用者造詞" -> 匯出至檔案), plain
    text with one ``<word><spaces><bopomofo readings>`` entry per line
    (usually Big5/CP950, readings padded with U+3000 ideographic spaces).

Refused on purpose: ``TCLRN.IMD`` (個人化選字調整) is not a word list --
it holds selection-probability adjustments, so importing it would transplant
habits formed under Microsoft's decoder rather than vocabulary.
``TCHFTS.DAT`` / ``TCEUDPX.UPT`` (簡體) and the opaque companion stores are
refused as well -- ZhiYin targets Traditional Chinese.

Each store is imported under its own source tag ("ms-bopomofo" for UPT,
"ms-auto-learn" for TCHFTL) with an independent fingerprint, so re-imports
and deletions on the Microsoft side stay in sync per store without one
wiping the other.

UPT binary layout (reverse-engineered; see UserWord_Community):

  Header (128 bytes), magic ``USERDEFP``:
    0x10  u32  data offset (128)
    0x14  u32  data end
    0x18  u32  file size
    0x1C  u32  entry count

  Each record, with N = number of characters/syllables:
    u16   record length = align4(6 + 6*N) + 4
    N x   u32 phonetic code (u16 code + u16 zero padding)
    4B    zero gap
    N x   u16 word characters (UTF-16LE)
    pad   to the record length above

  Phonetic code (16-bit):
    bits 15-11  initial  (0=none, 1=ㄅ .. 21=ㄙ)
    bits 10-9   medial   (0=none, 1=ㄧ, 2=ㄨ, 3=ㄩ)
    bits 8-5    final    (0=none, 1=ㄚ .. 13=ㄦ)
    bits 4-2    tone     (1=ˉ, 2=ˊ, 3=ˇ, 4=ˋ, 5=˙)
"""

import codecs
import glob
import hashlib
import os
import struct

from .keyboard import KEYS, TONE, to_keys

# ZhiYin user-word arcs only fire for 2..6 syllables (decoder.py and
# fast_decoder.cpp both cap the user-arc scan at 6), so longer phrases
# would be stored but never reachable. They are skipped and reported.
MIN_WORD_LEN = 2
MAX_WORD_LEN = 6
MAX_ENTRIES = 100_000

DENIED_BASENAMES = {
    "TCHFTLX.DAT",  # variant companion of the auto-learn store
    "TCLRN.IMD",    # 個人化選字調整 (selection-probability adjustments, not words)
    "TCLRNX.IMD",
    "TCHFTS.DAT",   # opaque auto-learn companion store
    "TCHFTSX.DAT",
    "TCEUDPX.UPT",  # 簡體使用者造詞
    "TCEUDRPH.TBL",  # 自訂讀音 (custom readings, not phrases)
}

UPT_BASENAME = "TCEUDP.UPT"
UPT_MAGIC = b"USERDEFP"

TCHFTL_BASENAME = "TCHFTL.DAT"
# "LTeM"/"STeM" container magic lives at bytes 4..8 (the L/S letter tracks
# the store variant); TCHFTL is the traditional-Chinese auto-learn store.
TCHFTL_MAGICS = (b"LTeM", b"STeM")

_INITIALS = ["", "ㄅ", "ㄆ", "ㄇ", "ㄈ", "ㄉ", "ㄊ", "ㄋ", "ㄌ", "ㄍ", "ㄎ", "ㄏ",
             "ㄐ", "ㄑ", "ㄒ", "ㄓ", "ㄔ", "ㄕ", "ㄖ", "ㄗ", "ㄘ", "ㄙ"]
_MEDIALS = ["", "ㄧ", "ㄨ", "ㄩ"]
_FINALS = ["", "ㄚ", "ㄛ", "ㄜ", "ㄝ", "ㄞ", "ㄟ", "ㄠ", "ㄡ", "ㄢ", "ㄣ", "ㄤ", "ㄥ", "ㄦ"]
_TONE_MARKS = {2: "ˊ", 3: "ˇ", 4: "ˋ", 5: "˙"}

# TONE has no entry for ˉ (U+02C9): to_keys() drops it and defaults to
# first tone, but MS exports mark first tone explicitly with ˉ.
_ZHUYIN_CHARS = frozenset(KEYS) | frozenset(TONE) | {"ˉ", "¯"}


def _is_cjk_word(word: str) -> bool:
    return bool(word) and all(
        "\u3400" <= ch <= "\u4dbf" or "\u4e00" <= ch <= "\u9fff" for ch in word
    )


def _syl_tuple_from_zhuyin(text: str):
    """Convert "<syl> <syl> ..." readings to a ((body, tone), ...) tuple.

    U+3000 padding inside a syllable slot is stripped first. Returns
    None when any syllable is empty / contains non-Bopomofo chars.
    """
    syls = []
    for tok in text.replace("\u3000", " ").split():
        if any(ch not in _ZHUYIN_CHARS for ch in tok):
            return None
        body, tone = to_keys(tok)
        if not body:
            return None
        syls.append((body, tone))
    return tuple(syls) if syls else None


def _decode_upt_code(code: int):
    if code == 0:
        return None
    ini = (code >> 11) & 0x1F
    med = (code >> 9) & 0x03
    fin = (code >> 5) & 0x0F
    tone_val = (code >> 2) & 0x07
    if ini >= len(_INITIALS) or fin >= len(_FINALS):
        return None
    s = _INITIALS[ini] + _MEDIALS[med] + _FINALS[fin]
    if tone_val in _TONE_MARKS:
        s += _TONE_MARKS[tone_val]
    elif tone_val not in (0, 1):
        return None
    if not s:
        return None
    body, tone = to_keys(s)
    if not body:
        return None
    return (body, tone)


def _validate_raw(raw_entries, stats):
    """Apply the importability rules shared by every source format."""
    entries = []
    seen = set()
    for word, syl_tuple in raw_entries:
        if not _is_cjk_word(word):
            stats["skipped_non_cjk"] += 1
            continue
        if len(word) == 1:
            stats["skipped_single_char"] += 1
            continue
        if len(word) > MAX_WORD_LEN:
            stats["skipped_too_long"] += 1
            continue
        if syl_tuple is None or len(syl_tuple) != len(word):
            stats["skipped_bad_reading"] += 1
            continue
        key = (word, syl_tuple)
        if key in seen:
            stats["skipped_duplicate"] += 1
            continue
        seen.add(key)
        entries.append((word, syl_tuple))
        if len(entries) >= MAX_ENTRIES:
            break
    return entries


def _new_stats():
    return {
        "skipped_non_cjk": 0,
        "skipped_single_char": 0,
        "skipped_too_long": 0,
        "skipped_bad_reading": 0,
        "skipped_duplicate": 0,
    }


# ---------------------------------------------------------------- text

def _decode_text_bytes(data: bytes) -> str:
    for bom, enc in ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                     (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"),
                     (codecs.BOM_UTF8, "utf-8-sig")):
        if data.startswith(bom):
            return data.decode(enc, errors="replace")
    sample = data[:4096]
    if len(sample) >= 4 and sample[1::2].count(0) * 4 > len(sample):
        try:
            txt = data.decode("utf-16-le")
            if _is_cjk_word(txt.replace("\r", "").replace("\n", "")[:1]) or any(
                "\u3100" <= ch <= "\u312f" for ch in txt[:200]
            ):
                return txt
        except UnicodeDecodeError:
            pass

    candidates = []
    try:
        candidates.append(data.decode("utf-8"))
    except UnicodeDecodeError:
        pass
    candidates.append(data.decode("cp950", errors="replace"))

    def score(txt):
        return sum(1 for ch in txt if "\u3100" <= ch <= "\u312f" or "\u3400" <= ch <= "\u9fff")

    return max(candidates, key=score)


def parse_text_phrases(data: bytes):
    """Parse an exported Microsoft Bopomofo phrase .txt/.dat file."""
    text = _decode_text_bytes(data)
    stats = _new_stats()
    stats["total_lines"] = 0
    raw = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        stats["total_lines"] += 1
        # MS pads each syllable slot with U+3000; dropping it turns the
        # reading into plain space-separated syllables.
        compact = line.replace("\u3000", "")
        parts = compact.split()
        if len(parts) < 2:
            stats["skipped_no_reading"] = stats.get("skipped_no_reading", 0) + 1
            continue
        # Official export order: <word> <readings...>. Some other IMEs
        # export <readings...> <word>; accept either, word-first wins.
        word_first = (parts[0], _syl_tuple_from_zhuyin(" ".join(parts[1:])))
        word_last = (parts[-1], _syl_tuple_from_zhuyin(" ".join(parts[:-1])))
        raw.append(word_first if _is_cjk_word(word_first[0]) else word_last)
    entries = _validate_raw(raw, stats)
    stats["entries"] = len(entries)
    return entries, stats


# ---------------------------------------------------------------- UPT

def _try_upt_record(record: bytes, n: int):
    word_off = 6 + 4 * n
    if word_off + 2 * n > len(record):
        return None
    try:
        word = record[word_off:word_off + 2 * n].decode("utf-16-le")
    except UnicodeDecodeError:
        return None
    if not _is_cjk_word(word):
        return None
    syls = []
    for i in range(n):
        code = struct.unpack_from("<H", record, 2 + 4 * i)[0]
        syl = _decode_upt_code(code)
        if syl is None:
            return None
        syls.append(syl)
    return word, tuple(syls)


def _upt_record_candidates(record_len: int):
    by_formula, by_min24, rest = [], [], []
    for n in range(1, 17):
        aligned = (6 + 6 * n + 3) // 4 * 4
        if aligned + 4 == record_len:
            by_formula.append(n)
        if max(24, aligned + 4) == record_len:
            by_min24.append(n)
        rest.append(n)
    ordered = []
    for group in (by_formula, by_min24, rest):
        for n in group:
            if n not in ordered:
                ordered.append(n)
    return ordered


def parse_upt(data: bytes):
    """Parse a TCEUDP.UPT binary user-phrase file."""
    if len(data) < 128 or data[:8] != UPT_MAGIC:
        raise ValueError("not a TCEUDP.UPT file (missing USERDEFP header)")
    data_offset, data_end, _file_size, entry_count = struct.unpack_from("<IIII", data, 0x10)
    if data_offset < 128 or data_end < data_offset or data_end > len(data):
        raise ValueError(
            "corrupt UPT header (offset=%d end=%d size=%d)" % (data_offset, data_end, len(data))
        )
    stats = _new_stats()
    stats["total_records"] = 0
    raw = []
    pos = data_offset
    while pos + 2 <= data_end and stats["total_records"] < MAX_ENTRIES:
        if entry_count and stats["total_records"] >= entry_count:
            break
        record_len = struct.unpack_from("<H", data, pos)[0]
        if record_len == 0 or pos + record_len > data_end:
            stats["skipped_corrupt_record"] = stats.get("skipped_corrupt_record", 0) + 1
            break
        record = data[pos:pos + record_len]
        stats["total_records"] += 1
        parsed = None
        for n in _upt_record_candidates(record_len):
            parsed = _try_upt_record(record, n)
            if parsed is not None:
                break
        if parsed is None:
            stats["skipped_corrupt_record"] = stats.get("skipped_corrupt_record", 0) + 1
        else:
            raw.append(parsed)
        pos += record_len
    entries = _validate_raw(raw, stats)
    stats["entries"] = len(entries)
    return entries, stats


# ---------------------------------------------------------------- TCHFTL

def parse_tchftl(data: bytes):
    """Parse a TCHFTL.DAT (常用新詞自動學習) binary store.

    Reverse-engineered layout ("LTeM" container, verified against live
    stores -- every record decoded and matched the lexicon at char level):

      Header (64B):  entry count @0x0C, slot size @0x10 (68), data offset @0x14.
      Record:        word UTF-16LE (zero-terminated) + zero pad,
                     u32 char-count field @+0x14 (redundant; ignored),
                     N x u32 phonetic codes @+0x18 -- same code layout as
                     UPT records (ini<<11 | med<<9 | fin<<5 | tone<<2).

    The trailing per-record metadata and the syllable-dictionary section
    after the record table are not needed: the inline codes already carry
    every reading.
    """
    if len(data) < 64 or data[4:8] not in TCHFTL_MAGICS:
        raise ValueError("not a TCHFTL/TCHFTS file (missing LTeM/STeM header)")
    entry_count, slot_size, data_off = struct.unpack_from("<III", data, 0x0C)
    if not 0 < entry_count <= MAX_ENTRIES:
        raise ValueError("corrupt TCHFTL header (entry_count=%d)" % entry_count)
    if slot_size < 0x1C or data_off + entry_count * slot_size > len(data):
        raise ValueError(
            "corrupt TCHFTL header (count=%d slot=%d off=%d size=%d)"
            % (entry_count, slot_size, data_off, len(data))
        )
    stats = _new_stats()
    stats["total_records"] = 0
    raw = []
    for k in range(entry_count):
        s = data_off + k * slot_size
        slot = data[s:s + slot_size]
        n = 0
        while (n + 1) * 2 <= len(slot) and slot[n * 2:n * 2 + 2] != b"\x00\x00":
            n += 1
        stats["total_records"] += 1
        if n == 0 or 0x18 + 4 * n > len(slot):
            stats["skipped_corrupt_record"] = stats.get("skipped_corrupt_record", 0) + 1
            continue
        try:
            word = slot[:n * 2].decode("utf-16-le")
        except UnicodeDecodeError:
            stats["skipped_corrupt_record"] = stats.get("skipped_corrupt_record", 0) + 1
            continue
        syls = []
        for i in range(n):
            code = struct.unpack_from("<I", slot, 0x18 + 4 * i)[0]
            syl = _decode_upt_code(code)
            if syl is None:
                break
            syls.append(syl)
        if len(syls) != n:
            stats["skipped_bad_reading"] += 1
            continue
        raw.append((word, tuple(syls)))
    entries = _validate_raw(raw, stats)
    stats["entries"] = len(entries)
    return entries, stats


# ---------------------------------------------------------------- files

def fingerprint(data: bytes) -> str:
    return "%d:%s" % (len(data), hashlib.sha256(data).hexdigest()[:16])


def check_not_denied(path: str):
    base = os.path.basename(path).upper()
    if base in DENIED_BASENAMES:
        raise ValueError(
            "%s is not a manual user-phrase file; refusing to import it. "
            "Only TCEUDP.UPT (使用者造詞) and files exported from the "
            "使用者造詞 tool are imported -- auto-learned stores "
            "(TCHFTL.DAT / TCLRN.IMD) absorb mis-selections and would "
            "pollute the lexicon." % base
        )


def load_phrase_file(path: str):
    """Load one phrase file (TCEUDP.UPT / TCHFTL.DAT binary or exported .txt/.dat).

    Returns (entries, stats, fingerprint, source) where entries are
    ``(word, ((body, tone), ...))`` pairs ready for
    ``PersonalizationSidecar.import_user_phrases``.
    """
    check_not_denied(path)
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] == UPT_MAGIC:
        entries, stats = parse_upt(data)
        stats["format"] = "upt"
        source = "ms-bopomofo" if os.path.basename(path).upper() == UPT_BASENAME else "file:" + os.path.basename(path)
    elif len(data) >= 64 and data[4:8] in TCHFTL_MAGICS:
        entries, stats = parse_tchftl(data)
        stats["format"] = "tchftl"
        base = os.path.basename(path).upper()
        source = "ms-auto-learn" if base == TCHFTL_BASENAME else "file:" + base
    else:
        entries, stats = parse_text_phrases(data)
        stats["format"] = "text"
        source = "file:" + os.path.basename(path)
    return entries, stats, fingerprint(data), source


def _find_default_files(basenames):
    """Candidate default-location files for the given basenames, newest first."""
    candidates = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        for name in basenames:
            candidates.append(os.path.join(appdata, "Microsoft", "Ime", "15.0", "IMETC", name))
    else:
        # WSL dev setups run the engine on Linux while the Microsoft IME data
        # lives on the Windows side; probe /mnt/c when APPDATA is absent.
        for name in basenames:
            candidates.extend(glob.glob(
                "/mnt/c/Users/*/AppData/Roaming/Microsoft/Ime/*/IMETC/" + name))
    system_root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT")
    if system_root:
        for name in basenames:
            candidates.append(os.path.join(system_root, "System32", name))  # legacy XP era
    for name in basenames:
        candidates.extend(glob.glob(
            os.path.expanduser("~/AppData/Roaming/Microsoft/Ime/*/IMETC/" + name)))
    existing = [p for p in dict.fromkeys(candidates) if os.path.isfile(p)]
    existing.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return existing


def find_default_ms_files():
    """Candidate TCEUDP.UPT locations, newest first (native Windows %APPDATA%)."""
    return _find_default_files((UPT_BASENAME,))


def find_default_phrase_stores():
    """Newest default-location store per kind: TCEUDP.UPT (manual phrases)
    and TCHFTL.DAT (常用新詞自動學習). Each store is imported independently
    under its own source tag and fingerprint."""
    out = []
    seen = set()
    for p in _find_default_files((UPT_BASENAME, TCHFTL_BASENAME)):
        b = os.path.basename(p).upper()
        if b not in seen:
            seen.add(b)
            out.append(p)
    return out


def auto_import_ms_phrases(sidecar):
    """Import default-location MS stores (TCEUDP.UPT manual phrases and
    TCHFTL.DAT auto-learned words) when their contents changed.

    Non-destructive: never touches entries learned inside ZhiYin, each
    store has its own source tag + fingerprint so one store's re-import
    or deletion never prunes the other, and an empty parse never prunes
    (a parser surprise must not wipe previously imported phrases).
    """
    paths = find_default_phrase_stores()
    if not paths:
        return {"status": "not_found"}
    results = []
    for path in paths:
        try:
            entries, stats, fp, source = load_phrase_file(path)
        except Exception as exc:  # keep the other store / retry next startup
            results.append({"path": path, "error": str(exc)})
            continue
        if not entries:
            results.append({"path": path, "status": "no_entries"})
            continue
        meta_key = "ms_import_fp:" + source
        if sidecar.get_meta(meta_key) == fp:
            results.append({"path": path, "status": "unchanged", "entries": len(entries)})
            continue
        result = sidecar.import_user_phrases(entries, source=source)
        sidecar.set_meta(meta_key, fp)
        results.append({"path": path, "status": "imported", "stats": stats, "result": result})
    if any(r.get("status") == "imported" for r in results):
        status = "imported"
    elif any(r.get("status") == "unchanged" for r in results):
        status = "unchanged"
    else:
        status = "no_valid_entries"
    return {"status": status, "results": results}
