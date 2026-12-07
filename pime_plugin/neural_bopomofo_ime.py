#! python3
"""
neural_bopomofo_ime.py -- PIME TextService for Neural Bopomofo IME.
Features:
  - 30ms latency budget: KenLM Top-1 appears immediately; neural rerank updates on next key/poll.
  - Real-time Zhuyin display for unfinished syllables + decoded Chinese for completed syllables.
  - Smart Backspace: deletes 1 Zhuyin key if unfinished, or 1 whole character if completed.
  - English support: Shift tap toggles Mid/Eng, CapsLock & Shift+A-Z always type English.
  - Ctrl + punctuation: Ctrl+, (，), Ctrl+. (。), Ctrl+; (；), Ctrl+' (、), Ctrl+/ (？).
"""

import json
import os
import queue
import socket
import subprocess
import threading
import time
try:
    import winsound
except ImportError:
    winsound = None

from keycodes import (
    VK_BACK,
    VK_CAPITAL,
    VK_CONTROL,
    VK_DELETE,
    VK_DIVIDE,
    VK_DOWN,
    VK_END,
    VK_ESCAPE,
    VK_HOME,
    VK_LEFT,
    VK_LSHIFT,
    VK_MENU,
    VK_NEXT,
    VK_NUMPAD0,
    VK_OEM_1,
    VK_OEM_2,
    VK_OEM_7,
    VK_OEM_COMMA,
    VK_OEM_PERIOD,
    VK_PRIOR,
    VK_RETURN,
    VK_RIGHT,
    VK_RSHIFT,
    VK_SHIFT,
    VK_SPACE,
    VK_TAB,
    VK_UP,
)
from textService import TextService

DAEMON_HOST = "127.0.0.1"
DAEMON_PORT = 18493
CANDS_PER_PAGE = 9

BODY_KEYS = set("125890-qwertyuiopasdfghjkl;zxcvbnm,./")
INITIAL_KEYS = set("1qaz2wsxedcrfv5tgbyhn")
STANDALONE_INITIALS = set("5tgbyhn")  # ㄓㄔㄕㄖㄗㄘㄙ (can form a syllable with empty rhyme)
MEDIAL_KEYS = set("ujm")
FINAL_KEYS = set("8ik,9ol.0p;/-")
TONE_KEYS = set(" 3467")
ALL_IME_KEYS = BODY_KEYS | TONE_KEYS

KEY_TO_ZHUYIN = dict(
    zip(
        "125890-qwertyuiopasdfghjkl;zxcvbnm,./",
        "ㄅㄉㄓㄚㄞㄢㄦㄆㄊㄍㄐㄔㄗㄧㄛㄟㄣㄇㄋㄎㄑㄕㄘㄨㄜㄠㄤㄈㄌㄏㄒㄖㄙㄩㄝㄡㄥ",
    )
)
TONE_DISPLAY = {" ": "", "6": "ˊ", "3": "ˇ", "4": "ˋ", "7": "˙"}

# Ctrl + key full-width Chinese punctuation
CTRL_PUNCT = {
    VK_OEM_COMMA: "，",   # Ctrl + ,
    VK_OEM_PERIOD: "。",  # Ctrl + .
    VK_OEM_1: "；",       # Ctrl + ;
    VK_OEM_7: "、",       # Ctrl + '
    VK_OEM_2: "？",       # Ctrl + /
}


def keys_to_zhuyin(keys: str) -> str:
    out = []
    for ch in keys:
        if ch in KEY_TO_ZHUYIN:
            out.append(KEY_TO_ZHUYIN[ch])
        elif ch in TONE_DISPLAY:
            out.append(TONE_DISPLAY[ch])
    return "".join(out)


def split_key_buf(key_buf: str):
    """Split key_buf into (completed_keys_ending_with_tone, pending_body_keys)."""
    last_tone_idx = -1
    for i, ch in enumerate(key_buf):
        if ch in TONE_KEYS:
            last_tone_idx = i
    if last_tone_idx == -1:
        return "", key_buf
    return key_buf[: last_tone_idx + 1], key_buf[last_tone_idx + 1 :]


def pop_last_syllable(completed_keys: str) -> str:
    """Remove the last completed syllable (body + tone) from completed_keys."""
    if not completed_keys:
        return ""
    s = completed_keys[:-1]
    while s and s[-1] not in TONE_KEYS:
        s = s[:-1]
    return s


def apply_body_key(pending_keys: str, ch: str):
    """
    Standard Bopomofo slot replacement in canonical order (聲母 -> 介音 -> 韻母),
    matching Microsoft Bopomofo behavior.
    """
    init = med = fin = ""
    for k in pending_keys:
        if k in INITIAL_KEYS:
            init = k
        elif k in MEDIAL_KEYS:
            med = k
        elif k in FINAL_KEYS:
            fin = k
    if ch in INITIAL_KEYS:
        init = ch
    elif ch in MEDIAL_KEYS:
        med = ch
    elif ch in FINAL_KEYS:
        fin = ch
    return None, init + med + fin


class DaemonClient:
    def __init__(self, host=DAEMON_HOST, port=DAEMON_PORT, io_timeout=0.5):
        self.host = host
        self.port = port
        self.io_timeout = io_timeout
        self.sock = None
        self.rfile = None
        self._last_launch_try = 0.0
        self._io_lock = threading.Lock()
        self._reconnect_lock = threading.Lock()
        self._reconnecting = False

    def _connect(self, timeout=0.3):
        s = socket.create_connection((self.host, self.port), timeout=timeout)
        try:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass
        s.settimeout(self.io_timeout)
        self.sock = s
        self.rfile = s.makefile("r", encoding="utf-8")

    def _close(self):
        try:
            if self.rfile:
                self.rfile.close()
        except Exception:
            pass
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass
        self.sock = None
        self.rfile = None

    def _load_daemon_config(self):
        cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "daemon_config.json")
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _ensure_daemon_started(self):
        now = time.time()
        if now - self._last_launch_try < 5.0:
            return
        self._last_launch_try = now
        cfg = self._load_daemon_config()

        windows_python = cfg.get("windows_python", "").strip()
        server_path = cfg.get("server_path", "").strip()
        if cfg.get("mode") == "windows" or (windows_python and server_path):
            if not (windows_python and server_path and os.path.exists(windows_python) and os.path.exists(server_path)):
                return
            log_path = cfg.get("log_path", "").strip()
            log_file = None
            try:
                if log_path:
                    os.makedirs(os.path.dirname(log_path), exist_ok=True)
                    log_file = open(log_path, "a", encoding="utf-8")
                subprocess.Popen(
                    [windows_python, server_path],
                    cwd=os.path.dirname(os.path.dirname(server_path)),
                    creationflags=0x08000000 | 0x00000008,  # CREATE_NO_WINDOW | DETACHED_PROCESS
                    stdin=subprocess.DEVNULL,
                    stdout=log_file if log_file else subprocess.DEVNULL,
                    stderr=subprocess.STDOUT if log_file else subprocess.DEVNULL,
                    close_fds=True,
                )
            except Exception:
                pass
            finally:
                if log_file is not None:
                    try:
                        log_file.close()
                    except Exception:
                        pass
            return

        distro = cfg.get("wsl_distro", "").strip()
        script_path = cfg.get("start_daemon_path", "").strip()

        cmd = ["wsl.exe"]
        if distro:
            cmd.extend(["-d", distro])
        if script_path:
            cmd.extend(["--", script_path])
        else:
            cmd.extend(["--", "bash", "-lc", "~/neural_bopomofo_ime/scripts/start_daemon.sh"])

        try:
            subprocess.Popen(
                cmd,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

    def ensure_alive_async(self):
        with self._reconnect_lock:
            if self._reconnecting:
                return
            self._reconnecting = True

        def _worker():
            try:
                if not self._io_lock.acquire(blocking=False):
                    return
                try:
                    if self.sock is None:
                        try:
                            self._connect(timeout=0.3)
                        except Exception:
                            self._close()
                    if self.sock is not None:
                        try:
                            self.sock.sendall(b'{"cmd":"ping"}\n')
                            line = self.rfile.readline()
                            if line:
                                return
                        except Exception:
                            self._close()
                finally:
                    self._io_lock.release()

                self._ensure_daemon_started()
                for _ in range(25):
                    time.sleep(0.2)
                    with self._io_lock:
                        if self.sock is not None:
                            return
                        try:
                            self._connect(timeout=0.3)
                            return
                        except Exception:
                            self._close()
            finally:
                with self._reconnect_lock:
                    self._reconnecting = False

        threading.Thread(target=_worker, daemon=True).start()

    def request(self, payload: dict) -> dict:
        msg = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._io_lock:
            was_connected = self.sock is not None
            for attempt in range(2):
                try:
                    if self.sock is None:
                        self._connect(timeout=0.25)
                    self.sock.sendall(msg)
                    line = self.rfile.readline()
                    if not line:
                        raise ConnectionResetError("EOF from daemon")
                    return json.loads(line)
                except Exception:
                    self._close()
                    # Only retry immediately once if we had a stale socket from sleep/idle
                    if attempt == 0 and was_connected:
                        was_connected = False
                        continue
                    break
        # Daemon is down or still starting: wake it in background without blocking typing
        self.ensure_alive_async()
        return {"ok": False, "candidates": []}


_CLIENT = DaemonClient()
_LEARN_CLIENT = DaemonClient()
_LEARN_QUEUE: queue.Queue = queue.Queue()
_VALID_SYLS = None


def _beep():
    if winsound is not None:
        try:
            winsound.MessageBeep()
        except Exception:
            pass


def _is_valid_syllable(body: str, tone: str) -> bool:
    global _VALID_SYLS
    if not body or tone not in TONE_KEYS:
        return False
    if _VALID_SYLS is None:
        resp = _CLIENT.request({"cmd": "valid_syls"})
        syls = resp.get("syls")
        if resp.get("ok") and isinstance(syls, list):
            _VALID_SYLS = set(syls)
    if _VALID_SYLS is not None:
        return (body + tone) in _VALID_SYLS
    resp = _CLIENT.request({"cmd": "is_valid_syl", "syl": body + tone})
    if resp.get("ok"):
        return bool(resp.get("valid", False))
    return True

_DEBUG_TRACE = False
_TRACE_LOG_PATH = "C:/temp/ime_trace.log"


def _debug_log(msg: str):
    if not _DEBUG_TRACE:
        return
    try:
        os.makedirs("C:/temp", exist_ok=True)
        with open(_TRACE_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{time.perf_counter():.6f} | {msg}\n")
    except Exception:
        pass


def _learn_worker():
    while True:
        payload = _LEARN_QUEUE.get()
        try:
            _LEARN_CLIENT.request(payload)
        except Exception:
            pass
        finally:
            _LEARN_QUEUE.task_done()


threading.Thread(target=_learn_worker, daemon=True).start()


class NeuralBopomofoTextService(TextService):
    def __init__(self, client):
        super().__init__(client)
        self.chinese_mode = True
        self.syl_list = []
        self.syl_cursor = 0
        self.pending_keys = ""
        self.ctx_text = ""
        self.candidates = []
        self.cand_items = []
        self._cand_target_idx = 0
        self.pinned_chars = {}
        self._last_completed_keys = ""
        self._rerank_pending = False
        self.selecting = False
        self.cand_page = 0
        self.cand_cursor = 0
        self._shift_pressed_alone = False
        self._pending_learn = None  # (monotonic_ts, keys, text, prev_ctx, was_override)

    def onActivate(self):
        super().onActivate()
        _debug_log(f"onActivate chinese_mode={self.chinese_mode} keyboardOpen={self.keyboardOpen}")
        self.customizeUI(candFontName="Microsoft JhengHei", candFontSize=14, candPerRow=1, candUseCursor=True)
        self.setKeyboardOpen(self.chinese_mode)
        self.setSelKeys("123456789")
        _CLIENT.ensure_alive_async()

    def onKeyboardStatusChanged(self, opened):
        super().onKeyboardStatusChanged(opened)
        _debug_log(f"onKeyboardStatusChanged opened={opened}")
        self.keyboardOpen = opened

    def _has_comp(self) -> bool:
        return bool(self.syl_list or self.pending_keys)

    def _completed_keys(self) -> str:
        return "".join(self.syl_list)

    def _clear_local_state(self):
        self.syl_list = []
        self.syl_cursor = 0
        self.pending_keys = ""
        self.candidates = []
        self.cand_items = []
        self._cand_target_idx = 0
        self.pinned_chars = {}
        self._last_completed_keys = ""
        self._rerank_pending = False
        self.selecting = False
        self.cand_page = 0
        self.cand_cursor = 0
        self._shift_pressed_alone = False
        self._pending_learn = None  # (monotonic_ts, keys, text, prev_ctx, was_override)
        self.compositionString = ""
        self.commitString = ""
        self.candidateList = []
        self.showCandidates = False

    def onDeactivate(self):
        # Never send compositionString/showCandidates updates during TSF Deactivate
        self._clear_local_state()
        super().onDeactivate()

    def onCompositionTerminated(self, forced):
        super().onCompositionTerminated(forced)
        if forced:
            if self.showCandidates:
                self.setShowCandidates(False)
            self._clear_local_state()

    def _reset_comp(self):
        self.syl_list = []
        self.syl_cursor = 0
        self.pending_keys = ""
        self.candidates = []
        self.cand_items = []
        self._cand_target_idx = 0
        self.pinned_chars = {}
        self._last_completed_keys = ""
        self._rerank_pending = False
        self.selecting = False
        self.cand_page = 0
        self.cand_cursor = 0
        self.setShowCandidates(False)
        self.setCompositionString("")

    def _apply_pinned_to_text(self, text: str) -> str:
        if not self.pinned_chars or not text:
            return text
        chars = list(text)
        for idx, ch in self.pinned_chars.items():
            if 0 <= idx < len(chars):
                chars[idx] = ch
        return "".join(chars)

    def _shift_pinned_insert(self, pos: int):
        if not self.pinned_chars:
            return
        self.pinned_chars = {(k + 1 if k >= pos else k): v for k, v in self.pinned_chars.items()}

    def _shift_pinned_delete(self, pos: int):
        if not self.pinned_chars:
            return
        new_p = {}
        for k, v in self.pinned_chars.items():
            if k < pos:
                new_p[k] = v
            elif k > pos:
                new_p[k - 1] = v
        self.pinned_chars = new_p

    def _current_comp_and_cursor(self):
        if self.syl_list:
            base = self.candidates[0] if self.candidates else keys_to_zhuyin(self._completed_keys())
            completed_display = self._apply_pinned_to_text(base)
        else:
            completed_display = ""
        pending_zh = keys_to_zhuyin(self.pending_keys)
        split_idx = min(self.syl_cursor, len(completed_display))
        comp_str = completed_display[:split_idx] + pending_zh + completed_display[split_idx:]
        return comp_str, split_idx + len(pending_zh)

    def _current_comp_text(self) -> str:
        return self._current_comp_and_cursor()[0]

    def _flush_pending_learn(self):
        if not self._pending_learn:
            return
        ts, keys, text, prev_ctx, was_override = self._pending_learn
        if time.monotonic() - ts >= 2.0:
            self._pending_learn = None
            if keys and text:
                try:
                    _LEARN_QUEUE.put_nowait({
                        "cmd": "learn_commit",
                        "keys": keys,
                        "text": text,
                        "ctx": prev_ctx,
                        "was_override": was_override,
                    })
                except Exception:
                    pass

    def _commit(self, text: str, was_override: bool = False):
        self._flush_pending_learn()
        if text:
            prev_ctx = self.ctx_text
            keys = self._completed_keys()
            self.setCommitString(text)
            self.ctx_text = (self.ctx_text + text)[-40:]
            if keys:
                self._pending_learn = (time.monotonic(), keys, text, prev_ctx, was_override)
        self._reset_comp()

    def _maybe_apply_pending_rerank(self):
        if not self._rerank_pending or not self._last_completed_keys:
            return
        resp = _CLIENT.request({
            "cmd": "poll_rerank",
            "keys": self._last_completed_keys,
            "ctx": self.ctx_text,
        })
        if resp.get("ready") and resp.get("candidates"):
            self.candidates = resp["candidates"]
            self._rerank_pending = False
            comp_str, cur_pos = self._current_comp_and_cursor()
            self.setCompositionString(comp_str)
            self.setCompositionCursor(cur_pos)

    def _update_candidates(self):
        if not self._has_comp():
            self._reset_comp()
            return

        # Apply any finished background rerank from previous keystroke
        self._maybe_apply_pending_rerank()

        completed_keys = self._completed_keys()
        if completed_keys != self._last_completed_keys:
            self._last_completed_keys = completed_keys
            self._rerank_pending = False
            if completed_keys:
                resp = _CLIENT.request({
                    "cmd": "decode",
                    "keys": completed_keys,
                    "ctx": self.ctx_text,
                    "top_n": 27,
                })
                self.candidates = resp.get("candidates") or []
                self._rerank_pending = bool(resp.get("rerank_pending", False))
            else:
                self.candidates = []

        comp_str, cur_pos = self._current_comp_and_cursor()
        self.setCompositionString(comp_str)
        self.setCompositionCursor(cur_pos)

        if self.selecting:
            self._refresh_cand_window()

    def _open_candidate_menu(self):
        self._maybe_apply_pending_rerank()
        if not self.syl_list:
            return
        target_idx = (self.syl_cursor - 1) if self.syl_cursor > 0 else 0
        target_idx = min(target_idx, len(self.syl_list) - 1)
        base = self.candidates[0] if self.candidates else ""
        comp_text = self._apply_pinned_to_text(base)
        left_ctx = (self.ctx_text + comp_text[:target_idx])[-20:]
        right_ctx = comp_text[target_idx + 1 : target_idx + 3]

        resp = _CLIENT.request({
            "cmd": "char_cands",
            "syl": self.syl_list[target_idx],
            "ctx": left_ctx,
            "suffix": right_ctx,
            "top_n": 36,
        })
        cands = resp.get("candidates") or []
        if not cands:
            cands = self.candidates
        if not cands:
            return
        self.cand_items = cands
        self._cand_target_idx = target_idx
        self.selecting = True
        self.cand_page = 0
        self.cand_cursor = 0
        self._refresh_cand_window()

    def _apply_selected_char(self, chosen: str):
        self.pinned_chars[self._cand_target_idx] = chosen
        self.selecting = False
        self.setShowCandidates(False)
        comp_str, cur_pos = self._current_comp_and_cursor()
        self.setCompositionString(comp_str)
        self.setCompositionCursor(cur_pos)

    def _refresh_cand_window(self):
        items = self.cand_items if self.cand_items else self.candidates
        if not items:
            self.selecting = False
            self.setShowCandidates(False)
            return
        start = self.cand_page * CANDS_PER_PAGE
        page_cands = items[start : start + CANDS_PER_PAGE]
        if not page_cands:
            self.cand_page = 0
            page_cands = items[:CANDS_PER_PAGE]
        self.cand_cursor = min(self.cand_cursor, len(page_cands) - 1)
        self.setCandidateList(page_cands)
        self.setCandidateCursor(self.cand_cursor)
        self.setShowCandidates(True)

    def filterKeyDown(self, keyEvent):
        ret = self._filterKeyDown_impl(keyEvent)
        _debug_log(
            f"filterKeyDown kc={keyEvent.keyCode:#x} char={keyEvent.charCode} "
            f"cm={self.chinese_mode} ko={self.keyboardOpen} "
            f"alt={keyEvent.isKeyDown(VK_MENU)} ctrl={keyEvent.isKeyDown(VK_CONTROL)} "
            f"shift={keyEvent.isKeyDown(VK_SHIFT)} caps={keyEvent.isKeyToggled(VK_CAPITAL)} -> {ret}"
        )
        return ret

    def _filterKeyDown_impl(self, keyEvent):
        kc = keyEvent.keyCode

        if self.chinese_mode and not self.keyboardOpen:
            self.setKeyboardOpen(True)

        # 2-second anti-pollution filter: Backspace right after commit cancels learning
        if kc == VK_BACK and not self._has_comp():
            self._pending_learn = None

        # Track Shift tap for Chinese/English toggle
        if kc in (VK_SHIFT, VK_LSHIFT, VK_RSHIFT):
            self._shift_pressed_alone = True
            return False
        else:
            self._shift_pressed_alone = False

        # Ignore Alt combinations
        if keyEvent.isKeyDown(VK_MENU):
            return False

        # Ctrl combinations: only intercept Ctrl + Chinese punctuation in Chinese mode
        if keyEvent.isKeyDown(VK_CONTROL):
            if self.chinese_mode and not keyEvent.isKeyDown(VK_SHIFT) and kc in CTRL_PUNCT:
                return True
            return False

        # CapsLock or English mode: pass through directly
        if not self.chinese_mode or keyEvent.isKeyToggled(VK_CAPITAL):
            return False

        # Never intercept Numpad keys (0-9, *, +, -, ., /)
        if VK_NUMPAD0 <= kc <= VK_DIVIDE:
            return False

        if self.selecting:
            return True

        # Shift + key = uppercase English / shifted symbols (if composing, commit Chinese first)
        if keyEvent.isKeyDown(VK_SHIFT):
            if self._has_comp() and keyEvent.isPrintableChar():
                return True
            return False

        if self._has_comp():
            if kc in (VK_BACK, VK_DELETE, VK_ESCAPE, VK_RETURN, VK_DOWN, VK_LEFT, VK_RIGHT, VK_HOME, VK_END, VK_SPACE, VK_TAB):
                return True

        if keyEvent.isPrintableChar():
            ch = chr(keyEvent.charCode).lower()
            if ch in ALL_IME_KEYS:
                if ch in TONE_KEYS and not self._has_comp():
                    return False
                return True

        return False

    def filterKeyUp(self, keyEvent):
        kc = keyEvent.keyCode
        if kc in (VK_SHIFT, VK_LSHIFT, VK_RSHIFT) and self._shift_pressed_alone:
            return True
        return False

    def onKeyUp(self, keyEvent):
        kc = keyEvent.keyCode
        if kc in (VK_SHIFT, VK_LSHIFT, VK_RSHIFT) and self._shift_pressed_alone:
            self._shift_pressed_alone = False
            if self._has_comp():
                self._commit(self._current_comp_text())
            self.chinese_mode = not self.chinese_mode
            self.showMessage("中" if self.chinese_mode else "英", duration=1)
            return True
        return False

    def onKeyDown(self, keyEvent):
        kc = keyEvent.keyCode
        self._flush_pending_learn()

        # Ctrl + Chinese punctuation
        if keyEvent.isKeyDown(VK_CONTROL) and not keyEvent.isKeyDown(VK_SHIFT) and kc in CTRL_PUNCT:
            punct = CTRL_PUNCT[kc]
            if self._has_comp():
                self._commit(self._current_comp_text() + punct)
            else:
                self._commit(punct)
            return True

        # Candidate selection mode
        if self.selecting:
            items = self.cand_items if self.cand_items else self.candidates
            start = self.cand_page * CANDS_PER_PAGE
            page_cands = items[start : start + CANDS_PER_PAGE]
            if kc == VK_ESCAPE:
                self.selecting = False
                self.setShowCandidates(False)
                return True
            if kc == VK_RETURN:
                if page_cands:
                    self._apply_selected_char(page_cands[self.cand_cursor])
                return True
            if kc in (VK_DOWN, VK_RIGHT):
                if self.cand_cursor + 1 < len(page_cands):
                    self.cand_cursor += 1
                elif start + CANDS_PER_PAGE < len(items):
                    self.cand_page += 1
                    self.cand_cursor = 0
                self._refresh_cand_window()
                return True
            if kc in (VK_UP, VK_LEFT):
                if self.cand_cursor > 0:
                    self.cand_cursor -= 1
                elif self.cand_page > 0:
                    self.cand_page -= 1
                    self.cand_cursor = CANDS_PER_PAGE - 1
                self._refresh_cand_window()
                return True
            if kc == VK_SPACE:
                if start + CANDS_PER_PAGE < len(items):
                    self.cand_page += 1
                else:
                    self.cand_page = 0
                self.cand_cursor = 0
                self._refresh_cand_window()
                return True
            if kc == VK_NEXT:
                if start + CANDS_PER_PAGE < len(items):
                    self.cand_page += 1
                    self.cand_cursor = 0
                    self._refresh_cand_window()
                return True
            if kc == VK_PRIOR:
                if self.cand_page > 0:
                    self.cand_page -= 1
                    self.cand_cursor = 0
                    self._refresh_cand_window()
                return True
            if keyEvent.isPrintableChar():
                ch = chr(keyEvent.charCode)
                if ch in "123456789":
                    idx = int(ch) - 1
                    if idx < len(page_cands):
                        self._apply_selected_char(page_cands[idx])
                        return True
            return True

        # Shift + key while composing: commit Chinese then append uppercase English / symbol
        if keyEvent.isKeyDown(VK_SHIFT) and self._has_comp() and keyEvent.isPrintableChar():
            self._commit(self._current_comp_text() + chr(keyEvent.charCode))
            return True

        # Composition keys
        if self._has_comp():
            if kc == VK_ESCAPE:
                self._reset_comp()
                return True
            if kc == VK_LEFT:
                if not self.pending_keys and self.syl_cursor > 0:
                    self.syl_cursor -= 1
                    self._update_candidates()
                return True
            if kc == VK_RIGHT:
                if not self.pending_keys and self.syl_cursor < len(self.syl_list):
                    self.syl_cursor += 1
                    self._update_candidates()
                return True
            if kc == VK_HOME:
                if not self.pending_keys:
                    self.syl_cursor = 0
                    self._update_candidates()
                return True
            if kc == VK_END:
                if not self.pending_keys:
                    self.syl_cursor = len(self.syl_list)
                    self._update_candidates()
                return True
            if kc == VK_BACK:
                if self.pending_keys:
                    self.pending_keys = self.pending_keys[:-1]
                elif self.syl_cursor > 0:
                    del self.syl_list[self.syl_cursor - 1]
                    self._shift_pinned_delete(self.syl_cursor - 1)
                    self.syl_cursor -= 1
                self._update_candidates()
                return True
            if kc == VK_DELETE:
                if not self.pending_keys and self.syl_cursor < len(self.syl_list):
                    del self.syl_list[self.syl_cursor]
                    self._shift_pinned_delete(self.syl_cursor)
                    self._update_candidates()
                return True
            if kc == VK_RETURN:
                self._commit(self._current_comp_text(), was_override=bool(self.pinned_chars))
                return True
            if kc in (VK_DOWN, VK_TAB):
                self._open_candidate_menu()
                return True

        if keyEvent.isPrintableChar():
            ch = chr(keyEvent.charCode).lower()
            if ch in ALL_IME_KEYS:
                if ch in TONE_KEYS:
                    if not self._has_comp():
                        return False
                    if self.pending_keys:
                        if not _is_valid_syllable(self.pending_keys, ch):
                            _beep()
                            return True
                        self.syl_list.insert(self.syl_cursor, self.pending_keys + ch)
                        self._shift_pinned_insert(self.syl_cursor)
                        self.syl_cursor += 1
                        self.pending_keys = ""
                        self._update_candidates()
                        return True
                    # Cursor is right after a completed syllable (no pending Zhuyin)
                    if ch == " ":
                        self._open_candidate_menu()
                        return True
                    if self.syl_cursor > 0:
                        # Replace tone of the syllable immediately before cursor
                        prev = self.syl_list[self.syl_cursor - 1]
                        if not _is_valid_syllable(prev[:-1], ch):
                            _beep()
                            return True
                        self.syl_list[self.syl_cursor - 1] = prev[:-1] + ch
                        self.pinned_chars.pop(self.syl_cursor - 1, None)
                        self._update_candidates()
                    return True

                auto_syl, new_pending = apply_body_key(self.pending_keys, ch)
                if auto_syl is not None:
                    self.syl_list.insert(self.syl_cursor, auto_syl)
                    self._shift_pinned_insert(self.syl_cursor)
                    self.syl_cursor += 1
                self.pending_keys = new_pending
                self._update_candidates()
                return True

        return False
