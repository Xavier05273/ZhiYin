"""
personalization.py -- Sidecar Personalization Engine (SQLite WAL + in-memory cache).
Modules:
  1. user_lexicon & user_ngrams (KenLM linear interpolation; time decay on both:
     n-grams via daily batch, lexicon via last_used half-life applied at lookup)
  2. key_confusion (implicit correction mining with EMA & sample_count >= 5 gate)
  3. session_stats (sliding-window override rate -> adaptive Confidence Gating theta)
"""

from collections import defaultdict, deque
import math
import os
import pickle
import queue
import sqlite3
import threading
import time

from .keyboard import TONE_KEYS, VALID_BODY_KEYS, to_keys


def _split_syl_keys(keys: str):
    """Split a raw Daqian key string into [(body, tone), ...]."""
    syls = []
    cur = []
    for ch in keys:
        if ch in VALID_BODY_KEYS:
            cur.append(ch)
        elif ch in TONE_KEYS:
            if cur:
                syls.append(("".join(cur), ch))
                cur = []
    if cur:
        syls.append(("".join(cur), " "))
    return syls


class PersonalizationSidecar:
    def __init__(self, db_path: str, corrections_path: str = None):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        if corrections_path is None:
            corrections_path = os.path.join(os.path.dirname(db_path), "corrections.pkl")
        self.corrections_path = corrections_path
        self.lock = threading.RLock()

        # In-memory caches
        self.user_lexicon = defaultdict(dict)  # tuple((body, tone), ...) -> {word: freq}
        self.pinned_words = set()  # (syl_tuple, word) manually imported; exempt from time decay
        self.word_sources = {}  # (syl_tuple, word) -> import source label ('' = learned in-app)
        self.corrections_lexicon = {}  # tuple((body, tone), ...) -> {word: bonus}
        self.blocked_words = set()
        self.ngrams = defaultdict(lambda: defaultdict(float))  # ctx_str -> {target_ch: count}
        self.ctx_totals = defaultdict(float)  # ctx_str -> total_count
        self.lex_last_used = {}  # (syl_tuple, word) -> last-used unix ts (time decay source)
        self.key_confusion = {}  # (typed_key, intended_key) -> [error_ema, sample_count]

        # Lexicon time-decay half-life in days; matches the ~34d half-life of the
        # daily n-gram batch decay (0.98/day). Words fade unless re-confirmed.
        self.lexicon_decay_half_life_days = 30.0

        # Session adaptive gating stats (in-memory only, resets to 3.5 on restart)
        self.override_window = deque(maxlen=200)
        self.current_theta = 3.5
        self.version = 0

        self._write_q = queue.Queue()
        self._init_db()
        self._load_all()
        self._load_corrections()
        self._maybe_daily_decay()

        self._writer_thread = threading.Thread(target=self._db_writer_loop, daemon=True)
        self._writer_thread.start()

    def _load_corrections(self):
        if not self.corrections_path or not os.path.exists(self.corrections_path):
            return
        try:
            with open(self.corrections_path, "rb") as f:
                data = pickle.load(f)
            if isinstance(data, dict):
                self.corrections_lexicon = dict(data.get("lexicon", {}))
                self.blocked_words = set(data.get("blocked", set()))
        except Exception:
            pass

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self):
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_lexicon (
                    word TEXT NOT NULL,
                    zhuyin_seq TEXT NOT NULL,
                    freq INTEGER NOT NULL DEFAULT 1,
                    last_used REAL NOT NULL,
                    PRIMARY KEY (word, zhuyin_seq)
                );
                CREATE TABLE IF NOT EXISTS user_ngrams (
                    context TEXT NOT NULL,
                    target_char TEXT NOT NULL,
                    count REAL NOT NULL DEFAULT 1.0,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (context, target_char)
                );
                CREATE TABLE IF NOT EXISTS key_confusion (
                    typed_key TEXT NOT NULL,
                    intended_key TEXT NOT NULL,
                    error_ema REAL NOT NULL DEFAULT 0.0,
                    sample_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (typed_key, intended_key)
                );
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            cols = {r[1] for r in conn.execute("PRAGMA table_info(user_lexicon)")}
            if "pinned" not in cols:
                conn.execute(
                    "ALTER TABLE user_lexicon ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0"
                )
            if "source" not in cols:
                conn.execute(
                    "ALTER TABLE user_lexicon ADD COLUMN source TEXT NOT NULL DEFAULT ''"
                )

    def _load_all(self):
        with self._connect() as conn:
            for word, zseq, freq, last_used, pinned, source in conn.execute(
                "SELECT word, zhuyin_seq, freq, last_used, pinned, source FROM user_lexicon"
            ):
                key = tuple(tuple(p.split(":")) for p in zseq.split("|") if ":" in p)
                if key:
                    self.user_lexicon[key][word] = freq
                    self.lex_last_used[(key, word)] = last_used
                    if pinned:
                        self.pinned_words.add((key, word))
                    if source:
                        self.word_sources[(key, word)] = source

            for ctx, ch, cnt in conn.execute("SELECT context, target_char, count FROM user_ngrams"):
                self.ngrams[ctx][ch] = cnt
                self.ctx_totals[ctx] += cnt

            for tk, ik, ema, sc in conn.execute(
                "SELECT typed_key, intended_key, error_ema, sample_count FROM key_confusion"
            ):
                self.key_confusion[(tk, ik)] = [ema, sc]

    def _lexicon_decay(self, last_used: float, now: float) -> float:
        """Multiplicative time-decay factor in (0, 1] based on days since last use."""
        if not last_used or last_used <= 0:
            return 0.0
        days = max(0.0, now - float(last_used)) / 86400.0
        return 0.5 ** (days / self.lexicon_decay_half_life_days)

    def _effective_freq(self, syl_tuple, word, freq, now) -> float:
        """Decay-adjusted freq at lookup. Pinned (manually imported)
        phrases are exempt: the user curated them deliberately, so they
        must not fade just because they were not typed recently."""
        if (syl_tuple, word) in self.pinned_words:
            return float(freq)
        return freq * self._lexicon_decay(self.lex_last_used.get((syl_tuple, word), 0.0), now)

    def _maybe_daily_decay(self):
        now = time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key='last_decay'").fetchone()
            last_decay = float(row[0]) if row else 0.0
            if now - last_decay >= 86400.0:
                conn.execute("UPDATE user_ngrams SET count = count * 0.98")
                conn.execute("DELETE FROM user_ngrams WHERE count < 0.05")

                # Prune user_lexicon rows whose decayed influence is negligible,
                # so the DB and in-memory cache stay bounded over time.
                stale = [
                    (word, zseq)
                    for word, zseq, freq, lu, pinned in conn.execute(
                        "SELECT word, zhuyin_seq, freq, last_used, pinned FROM user_lexicon"
                    )
                    if not pinned and freq * self._lexicon_decay(lu, now) < 0.25
                ]
                if stale:
                    conn.executemany(
                        "DELETE FROM user_lexicon WHERE word = ? AND zhuyin_seq = ?", stale
                    )

                conn.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES('last_decay', ?)",
                    (str(now),),
                )
                with self.lock:
                    for word, zseq in stale:
                        key = tuple(tuple(p.split(":")) for p in zseq.split("|") if ":" in p)
                        bucket = self.user_lexicon.get(key)
                        if bucket and word in bucket:
                            del bucket[word]
                        self.lex_last_used.pop((key, word), None)
                    self.ngrams.clear()
                    self.ctx_totals.clear()
                    for ctx, ch, cnt in conn.execute("SELECT context, target_char, count FROM user_ngrams"):
                        self.ngrams[ctx][ch] = cnt
                        self.ctx_totals[ctx] += cnt
                    self.version += 1

    def _db_writer_loop(self):
        while True:
            task = self._write_q.get()
            if task is None:
                break
            try:
                with self._connect() as conn:
                    for sql, params in task:
                        conn.execute(sql, params)
                    conn.commit()
            except Exception:
                pass

    def _enqueue(self, ops):
        if ops:
            self._write_q.put(ops)

    # ---- Module 1: User Lexicon & N-gram Cache LM ----

    def lookup_user_words(self, syl_tuple):
        """Return [(word, bonus_score)] from user_lexicon (freq >= 2, decay-aware) and corrections.pkl."""
        now = time.time()
        with self.lock:
            merged = {}
            bucket = self.user_lexicon.get(syl_tuple)
            if bucket:
                for w, freq in bucket.items():
                    if w in self.blocked_words:
                        continue
                    if freq < 2 and (syl_tuple, w) not in self.pinned_words:
                        continue
                    eff = self._effective_freq(syl_tuple, w, freq, now)
                    if eff < 1.0:
                        continue
                    merged[w] = 1.5 + min(4.0, math.log1p(eff))
            corr_bucket = self.corrections_lexicon.get(syl_tuple)
            if corr_bucket:
                for w, bonus in corr_bucket.items():
                    if w not in self.blocked_words:
                        merged[w] = max(merged.get(w, float("-inf")), float(bonus))
            return list(merged.items())

    def user_lm_prob(self, hist_tuple, ch: str):
        """Return (prob, lambda_weight) if user_ngrams has context/char signal, else (None, 0.0)."""
        with self.lock:
            if not self.ctx_totals:
                return None, 0.0
            for n in (2, 1):
                if len(hist_tuple) < n:
                    continue
                ctx = "".join(hist_tuple[-n:])
                tot = self.ctx_totals.get(ctx, 0.0)
                if tot > 0.0:
                    cnt = self.ngrams[ctx].get(ch, 0.0)
                    if cnt > 0.0:
                        # Add-k smoothed probability
                        p = (cnt + 0.1) / (tot + 5.0)
                        lam = min(0.30, 0.15 + 0.03 * min(5.0, tot))
                        return p, lam
            return None, 0.0

    # ---- Module 2: Personalized Key Confusion ----

    def key_cost_adjust(self, kt: str, ko: str, base_cost: float) -> float:
        """Blend base keyboard cost with personalized EMA confusion cost when sample_count >= 5."""
        if kt == ko:
            return base_cost
        with self.lock:
            rec = self.key_confusion.get((ko, kt))
            if not rec or rec[1] < 5:
                return base_cost
            ema, _sc = rec
            # Higher ema -> lower penalty (clamped between 0.35x and 1.0x base_cost)
            discount = max(0.35, 1.0 - min(0.65, ema * 0.8))
            return base_cost * discount

    # ---- Module 3: Adaptive Confidence Gating ----

    def get_gating_theta(self) -> float:
        with self.lock:
            return self.current_theta

    def export_for_fast_decoder(self):
        """Snapshot user lexicon, corrections, and n-grams under a single lock for C++ FastDecoder sync."""
        now = time.time()
        with self.lock:
            merged_words = {}  # (syl_key_str, word) -> bonus
            for syl_tuple, bucket in self.user_lexicon.items():
                if not bucket:
                    continue
                syl_key = "".join(f"{b}{t}" for b, t in syl_tuple)
                for w, freq in bucket.items():
                    if w in self.blocked_words:
                        continue
                    if freq < 2 and (syl_tuple, w) not in self.pinned_words:
                        continue
                    eff = self._effective_freq(syl_tuple, w, freq, now)
                    if eff < 1.0:
                        continue
                    bonus = 1.5 + min(4.0, math.log1p(eff))
                    k = (syl_key, w)
                    if k not in merged_words or bonus > merged_words[k]:
                        merged_words[k] = bonus
            for syl_tuple, bucket in self.corrections_lexicon.items():
                if not bucket:
                    continue
                syl_key = "".join(f"{b}{t}" for b, t in syl_tuple)
                for w, bonus in bucket.items():
                    if w not in self.blocked_words:
                        b_val = float(bonus)
                        k = (syl_key, w)
                        if k not in merged_words or b_val > merged_words[k]:
                            merged_words[k] = b_val
            user_words = [(sk, w, b) for (sk, w), b in merged_words.items()]
            ngram_totals = [(ctx, float(tot)) for ctx, tot in self.ctx_totals.items() if ctx and tot >= 2.0]
            ngram_counts = [
                (ctx, ch, float(cnt))
                for ctx, ch_map in self.ngrams.items()
                if ctx and self.ctx_totals.get(ctx, 0.0) >= 2.0
                for ch, cnt in ch_map.items()
                if cnt >= 1.5
            ]
            return self.version, user_words, ngram_totals, ngram_counts

    # ---- Manual phrase import (e.g. Microsoft Bopomofo 使用者造詞) ----

    IMPORT_BASE_FREQ = 3

    def get_meta(self, key: str):
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return row[0] if row else None

    def set_meta(self, key: str, value: str):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, value)
            )
            conn.commit()

    def import_user_phrases(self, entries, source="ms-bopomofo"):
        """Import manually curated (word, syl_tuple) phrases as pinned entries.

        Pinned entries are exempt from time decay / pruning and stay
        visible regardless of age; they are removed only when the same
        source is re-imported without them (mirroring deletions in the
        source IME). Entries learned in-app (source='') are never
        touched. Blocked words are skipped. Returns a stats dict.
        """
        now = time.time()
        norm = []
        seen = set()
        for word, syl_tuple in entries:
            key = (tuple(syl_tuple), word)
            if key not in seen:
                seen.add(key)
                norm.append(key)
        stats = {"seen": len(norm), "imported": 0, "removed_stale": 0, "skipped_blocked": 0}
        if not norm:
            return stats
        with self.lock:
            stale = [
                k for k, src in self.word_sources.items()
                if src == source and k not in seen
            ]
            ops = []
            for syl_tuple, word in stale:
                zseq = "|".join(f"{b}:{t}" for b, t in syl_tuple)
                ops.append(("DELETE FROM user_lexicon WHERE word = ? AND zhuyin_seq = ?", (word, zseq)))
                bucket = self.user_lexicon.get(syl_tuple)
                if bucket and word in bucket:
                    del bucket[word]
                self.pinned_words.discard((syl_tuple, word))
                self.word_sources.pop((syl_tuple, word), None)
                self.lex_last_used.pop((syl_tuple, word), None)
            stats["removed_stale"] = len(stale)
            for syl_tuple, word in norm:
                if word in self.blocked_words:
                    stats["skipped_blocked"] += 1
                    continue
                freq = max(self.user_lexicon.get(syl_tuple, {}).get(word, 0), self.IMPORT_BASE_FREQ)
                self.user_lexicon[syl_tuple][word] = freq
                self.lex_last_used[(syl_tuple, word)] = now
                self.pinned_words.add((syl_tuple, word))
                self.word_sources[(syl_tuple, word)] = source
                zseq = "|".join(f"{b}:{t}" for b, t in syl_tuple)
                ops.append((
                    """
                    INSERT INTO user_lexicon(word, zhuyin_seq, freq, last_used, pinned, source)
                    VALUES(?, ?, ?, ?, 1, ?)
                    ON CONFLICT(word, zhuyin_seq)
                    DO UPDATE SET freq = MAX(user_lexicon.freq, excluded.freq),
                                  last_used = excluded.last_used,
                                  pinned = 1,
                                  source = excluded.source
                    """,
                    (word, zseq, freq, now, source),
                ))
                stats["imported"] += 1
            self.version += 1
        with self._connect() as conn:
            for sql, params in ops:
                conn.execute(sql, params)
            conn.commit()
        return stats

    def _update_theta(self, was_override: bool):
        self.override_window.append(1 if was_override else 0)
        if len(self.override_window) >= 20:
            rate = sum(self.override_window) / len(self.override_window)
            if rate >= 0.25:
                self.current_theta = 2.8
            elif rate >= 0.12:
                self.current_theta = 3.1
            else:
                self.current_theta = 3.5

    # ---- Feedback Ingestion (called after 2s anti-pollution check) ----

    def record_commit(self, keys: str, text: str, ctx_text: str = "", was_override: bool = False):
        if not text:
            return
        now = time.time()
        ops = []

        with self.lock:
            self._update_theta(was_override)

            # 1. Update user_ngrams (0-gram, 1-gram, 2-gram)
            prev_chars = list(ctx_text[-2:]) if ctx_text else []
            for ch in text:
                for n in (0, 1, 2):
                    if n == 0:
                        c_str = ""
                    elif len(prev_chars) >= n:
                        c_str = "".join(prev_chars[-n:])
                    else:
                        continue
                    self.ngrams[c_str][ch] += 1.0
                    self.ctx_totals[c_str] += 1.0
                    ops.append((
                        """
                        INSERT INTO user_ngrams(context, target_char, count, updated_at)
                        VALUES(?, ?, 1.0, ?)
                        ON CONFLICT(context, target_char)
                        DO UPDATE SET count = count + 1.0, updated_at = excluded.updated_at
                        """,
                        (c_str, ch, now),
                    ))
                prev_chars.append(ch)

            # 2. Update user_lexicon for multi-char words (or manual selections)
            syls = _split_syl_keys(keys) if keys else []
            if len(syls) >= 2 and len(syls) == len(text):
                syl_tuple = tuple(syls)
                inc = 2 if was_override else 1
                self.user_lexicon[syl_tuple][text] = self.user_lexicon[syl_tuple].get(text, 0) + inc
                self.lex_last_used[(syl_tuple, text)] = now
                zseq = "|".join(f"{b}:{t}" for b, t in syl_tuple)
                ops.append((
                    """
                    INSERT INTO user_lexicon(word, zhuyin_seq, freq, last_used)
                    VALUES(?, ?, ?, ?)
                    ON CONFLICT(word, zhuyin_seq)
                    DO UPDATE SET freq = freq + ?, last_used = excluded.last_used
                    """,
                    (text, zseq, inc, now, inc),
                ))

            self.version += 1

        self._enqueue(ops)
