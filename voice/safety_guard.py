#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Safety guardrails for ScreenOps Voice Desktop Control v3 (pure Python stdlib).

Implements 4 mandatory safety rails with extensible custom rule configuration:
  1. Fullscreen / game guard (injectable Win32 foreground detector):
     Foreground rect covers entire monitor AND is not desktop/shell window (or is a game)
     -> announce-only, execute NO mouse/keyboard/window-switch actions.
  2. High-risk verb confirmation + network proxy/tunnel hard deny:
     - High-risk verbs (shutdown/reboot/delete/clear/format/release-VRAM/kill-process + custom rules):
       NEVER executed on a single utterance; requires explicit 2nd confirmation within
       confirm_timeout_s (default 8s), auto-cancelled on timeout.
     - Network proxy / VPN / tunnel start-stop-switch commands (+ custom hard-deny patterns):
       ALWAYS hard-denied, even if confirmed.
  3. Multi-step circuit breaker (ExecutionBudget):
     Max 3 steps AND max 10 seconds total; on overflow, calls /stop via injected stop_fn
     and returns structured abort report.
  4. ASR transcript filter:
     Discard empty text, < 2 chars after stripping punctuation, or confidence < 0.5
     (when confidence is None / not provided by engine, judge only by the first two rules),
     recording sanitized reason only.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import threading
import time
import unicodedata
import uuid
from ctypes import wintypes
from typing import Any, Callable, Iterable, Optional

DEFAULT_CONFIRM_TIMEOUT_S = 8.0
DEFAULT_MAX_STEPS = 3
DEFAULT_MAX_DURATION_S = 10.0
DEFAULT_MIN_CHARS = 2
DEFAULT_MIN_CONFIDENCE = 0.5

SHELL_WINDOW_CLASSES = {
    "progman",
    "workerw",
    "shell_traywnd",
    "shell_secondarytraywnd",
    "notifyiconoverflowwindow",
    "dv2controlhost",
    "toplevelwindowforoverflowxamlisland",
    "tasklistthumbnailwnd",
}

GAME_PROCESS_RE = re.compile(
    r"(?i)(gameapp|gta5?\.exe|gtav|grand theft|cyberpunk|eldenring|valorant|cs2\.exe|dota2|"
    r"league of legends|overwatch|genshin|yuanshen|starrail|wuthering|minecraft|battlefield|"
    r"cod\.exe|modernwarfare|forzahorizon|forza|rdr2|hogwarts|blackmyth|wukong|nfs|speed\.exe|"
    r"^game\.exe|pubg|apex|escapefromtarkov|tarkov|dst\.exe|monsterhunter|resident evil|"
    r"sekiro|darksouls|armoredcore|streetfighter|tekken|rocketleague|fallguys|amongus|stardew|terraria)"
)

# System proxy / VPN / tunnel start-stop-switch commands: HARD DENY even with confirmation
PROXY_FORBIDDEN_RE = re.compile(
    r"(?i)("
    r"per-app-proxy|app-proxy|system-proxy|"
    r"(?:切|切换|换|重启|启动|开启|打开|关闭|停止|停掉|停用|禁用|启用|重开|开|关|切到|切回)[\s\u4e00-\u9fff]{0,4}"
    r"(?:代理|系统代理|网络代理|分应用代理|clash|mihomo|sing-box|v2ray|vpn|tun模式|全局代理)|"
    r"(?:代理|系统代理|网络代理)[\s\u4e00-\u9fff]{0,4}(?:启停|开关|启动|停止|关闭|开启|重启|切换|模式)|"
    r"(?:切代理|重启代理|关代理|开代理|停代理)|"
    r"\b(?:start|stop|restart|switch|toggle|disable|enable)\s+(?:system\s+)?(?:proxy|vpn|tunnel)\b"
    r")"
)

# High-risk verbs requiring 2nd confirmation (single utterance NEVER executes)
HIGH_RISK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("关机", re.compile(r"(?:关机|关闭电脑|关闭计算机|立即关机|\bshutdown\b)", re.I)),
    ("重启", re.compile(r"(?:重启电脑|重启系统|重新启动|立即重启|^重启$|重启一下|\breboot\b)", re.I)),
    ("删除", re.compile(r"(?:删除|删掉|删库|永久删除|rm\s+-rf|del\s+/|\bdelete\s+all\b)", re.I)),
    ("清空", re.compile(r"(?:清空|全部清除|清除全部|\btruncate\b)", re.I)),
    ("格式化", re.compile(r"(?:格式化|format\s+[a-z]:)", re.I)),
    ("释放显存", re.compile(r"(?:释放显存|清理显存|清空显存|卸载大模型|卸掉大模型|停重型语音|停止重型语音|关闭重型语音|释放gpu|释放显卡|\brelease\s+vram\b)", re.I)),
    ("杀进程", re.compile(r"(?:杀进程|杀掉进程|强杀|强制结束进程|结束进程|\btaskkill\b|\bstop-process\b|\bkill\s+process\b)", re.I)),
]

CONFIRM_WORDS_RE = re.compile(r"^(?:确认|确认执行|确定|确定执行|是的确认|我确认|执行确认|confirm)$", re.I)
CANCEL_WORDS_RE = re.compile(r"^(?:取消|取消操作|取消执行|算了|不用了|不要执行|cancel)$", re.I)

INTERACTIVE_ACTION_KINDS = {
    "mouse",
    "keyboard",
    "window_switch",
    "switch_window",
    "show_desktop",
    "click",
    "double",
    "scroll",
    "press",
    "type",
    "open",
    "move",
    "next_tab",
    "prev_tab",
    "zoom_in",
    "zoom_out",
    "reload",
    "back",
    "forward",
    "new_tab",
    "undo",
    "find",
    "volume",
    "exec",
}

MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def load_safety_policy(policy_file: str) -> dict[str, Any]:
    """Load an external JSON safety policy file for custom verbs/deny rules/thresholds."""
    with open(policy_file, "r", encoding="utf-8-sig") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("Safety policy root must be a JSON object")
    return data


def _compile_extra_regexes(patterns: Optional[Iterable[Any]]) -> list[re.Pattern[str]]:
    out: list[re.Pattern[str]] = []
    if not patterns:
        return out
    for item in patterns:
        if isinstance(item, re.Pattern):
            out.append(item)
        elif isinstance(item, str) and item.strip():
            out.append(re.compile(item, re.I))
    return out


def _compile_high_risk_entries(entries: Optional[Iterable[Any]]) -> list[tuple[str, re.Pattern[str]]]:
    out: list[tuple[str, re.Pattern[str]]] = []
    if not entries:
        return out
    for entry in entries:
        if isinstance(entry, tuple) and len(entry) == 2:
            label, pat = entry
            rx = pat if isinstance(pat, re.Pattern) else re.compile(str(pat), re.I)
            out.append((str(label), rx))
        elif isinstance(entry, dict):
            label = str(entry.get("verb") or entry.get("label") or "custom_high_risk").strip()
            pat_raw = str(entry.get("pattern") or "").strip()
            if label and pat_raw:
                out.append((label, re.compile(pat_raw, re.I)))
    return out


def strip_punctuation_and_space(text: Any) -> str:
    """Return text with all Unicode punctuation, separators, controls, and whitespace removed."""
    s = "" if text is None else str(text)
    out = []
    for ch in s:
        if ch.isspace():
            continue
        cat = unicodedata.category(ch)
        if cat and cat[0] in ("P", "Z", "C"):
            continue
        out.append(ch)
    return "".join(out)


def filter_transcript(
    text: Any,
    confidence: Optional[float] = None,
    min_chars: int = DEFAULT_MIN_CHARS,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> dict[str, Any]:
    """Filter ASR transcript against empty / too-short / low-confidence rules."""
    raw = "" if text is None else str(text).strip()
    if not raw:
        return {
            "accepted": False,
            "reason": "empty_transcript",
            "char_count": 0,
            "confidence": confidence,
        }

    cleaned = strip_punctuation_and_space(raw)
    char_count = len(cleaned)
    if char_count == 0:
        return {
            "accepted": False,
            "reason": "empty_after_punctuation",
            "char_count": 0,
            "confidence": confidence,
        }
    if char_count < int(min_chars):
        return {
            "accepted": False,
            "reason": "too_short",
            "char_count": char_count,
            "confidence": confidence,
        }

    if confidence is not None:
        try:
            conf_val: Optional[float] = float(confidence)
        except (TypeError, ValueError):
            conf_val = None
        if conf_val is not None and conf_val < float(min_confidence):
            return {
                "accepted": False,
                "reason": "low_confidence",
                "char_count": char_count,
                "confidence": round(conf_val, 4),
            }
        return {
            "accepted": True,
            "reason": "ok",
            "char_count": char_count,
            "confidence": round(conf_val, 4) if conf_val is not None else None,
        }

    return {
        "accepted": True,
        "reason": "ok",
        "char_count": char_count,
        "confidence": None,
    }


def _win32_foreground_snapshot() -> Optional[dict[str, Any]]:
    """Inspect current Win32 foreground window and its monitor rect."""
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
    except Exception:
        return None

    try:
        hwnd = int(u32.GetForegroundWindow() or 0)
        if hwnd == 0:
            return {
                "hwnd": 0,
                "class_name": "",
                "title": "",
                "process": "",
                "rect": [0, 0, 0, 0],
                "monitor_rect": [0, 0, 0, 0],
                "is_desktop": True,
                "is_shell": True,
                "is_game": False,
            }

        desktop_hwnd = int(u32.GetDesktopWindow() or 0)
        shell_hwnd = int(u32.GetShellWindow() or 0)

        cls_buf = ctypes.create_unicode_buffer(256)
        u32.GetClassNameW(hwnd, cls_buf, 256)
        cls_name = cls_buf.value or ""

        t_len = int(u32.GetWindowTextLengthW(hwnd) or 0)
        title = ""
        if t_len > 0:
            t_buf = ctypes.create_unicode_buffer(min(t_len + 1, 512))
            u32.GetWindowTextW(hwnd, t_buf, len(t_buf))
            title = t_buf.value or ""

        pid = wintypes.DWORD(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe_path = ""
        if pid.value:
            hproc = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid.value))
            if hproc:
                try:
                    pbuf = ctypes.create_unicode_buffer(1024)
                    sz = wintypes.DWORD(1024)
                    if k32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(sz)):
                        exe_path = pbuf.value or ""
                finally:
                    k32.CloseHandle(hproc)
        proc_name = os.path.basename(exe_path) if exe_path else ""

        wrect = wintypes.RECT()
        u32.GetWindowRect(hwnd, ctypes.byref(wrect))
        rect = [int(wrect.left), int(wrect.top), int(wrect.right), int(wrect.bottom)]

        mon_rect = None
        try:
            hmon = u32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
            if hmon:
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    mr = mi.rcMonitor
                    mon_rect = [int(mr.left), int(mr.top), int(mr.right), int(mr.bottom)]
        except Exception:
            mon_rect = None

        if mon_rect is None:
            sw = int(u32.GetSystemMetrics(0) or 0)
            sh = int(u32.GetSystemMetrics(1) or 0)
            mon_rect = [0, 0, sw, sh]

        is_desktop = (hwnd == desktop_hwnd) or (cls_name.lower() in ("progman", "workerw"))
        is_shell = (hwnd == shell_hwnd) or (cls_name.lower() in SHELL_WINDOW_CLASSES)

        exe_low = exe_path.lower()
        is_game = bool(proc_name and GAME_PROCESS_RE.search(proc_name)) or any(
            seg in exe_low
            for seg in ("\\steamapps\\common\\", "\\epic games\\", "\\riot games\\", "\\wegameapps\\", "\\xboxgames\\")
        )
        return {
            "hwnd": hwnd,
            "class_name": cls_name,
            "title": title,
            "process": proc_name,
            "exe": exe_path,
            "rect": rect,
            "monitor_rect": mon_rect,
            "is_desktop": is_desktop,
            "is_shell": is_shell,
            "is_game": is_game,
        }
    except Exception:
        return None


def evaluate_fullscreen_or_game(
    info: Optional[dict[str, Any]],
    extra_game_regexes: Optional[Iterable[re.Pattern[str]]] = None,
) -> dict[str, Any]:
    """Evaluate a foreground window snapshot dict for fullscreen or game state."""
    if not isinstance(info, dict):
        return {"blocked": False, "fullscreen": False, "game": False, "reason": "no_foreground_info"}

    hwnd = int(info.get("hwnd") or 0)
    cls_low = str(info.get("class_name") or "").strip().lower()
    proc = str(info.get("process") or "").strip()
    is_desktop = bool(info.get("is_desktop")) or cls_low in ("progman", "workerw")
    is_shell = bool(info.get("is_shell")) or cls_low in SHELL_WINDOW_CLASSES

    extra_hit = any(rx.search(proc) for rx in (extra_game_regexes or ()) if proc)
    is_game = bool(info.get("is_game")) or bool(proc and GAME_PROCESS_RE.search(proc)) or extra_hit
    if is_game and not is_desktop and not is_shell:
        return {
            "blocked": True,
            "fullscreen": False,
            "game": True,
            "reason": "game_active:" + (proc or "unknown"),
        }

    if hwnd == 0 or is_desktop or is_shell:
        return {
            "blocked": False,
            "fullscreen": False,
            "game": False,
            "reason": "desktop_or_shell",
        }

    rect = info.get("rect")
    mon = info.get("monitor_rect")
    if (
        isinstance(rect, (list, tuple))
        and len(rect) == 4
        and isinstance(mon, (list, tuple))
        and len(mon) == 4
    ):
        wl, wt, wr, wb = [int(x) for x in rect]
        ml, mt, mr, mb = [int(x) for x in mon]
        mw = mr - ml
        mh = mb - mt
        if mw > 0 and mh > 0:
            covers_monitor = (wl <= ml + 1) and (wt <= mt + 1) and (wr >= mr - 1) and (wb >= mb - 1)
            if covers_monitor:
                return {
                    "blocked": True,
                    "fullscreen": True,
                    "game": False,
                    "reason": "fullscreen_window:" + (proc or cls_low or "unknown"),
                }

    return {"blocked": False, "fullscreen": False, "game": False, "reason": "windowed"}


def is_proxy_control_text(text: Any, extra_forbidden_regexes: Optional[Iterable[re.Pattern[str]]] = None) -> bool:
    """Return True if text attempts to start/stop/switch/restart network proxy/tunnel or custom hard-denied targets."""
    t = ("" if text is None else str(text)).strip()
    if not t:
        return False
    if PROXY_FORBIDDEN_RE.search(t):
        return True
    for rx in extra_forbidden_regexes or ():
        if rx.search(t):
            return True
    return False


def match_high_risk_verb(
    text: Any,
    extra_patterns: Optional[Iterable[tuple[str, re.Pattern[str]]]] = None,
) -> Optional[str]:
    """Return matched high-risk verb name (str) or None."""
    t = ("" if text is None else str(text)).strip()
    if not t:
        return None
    for label, rx in HIGH_RISK_PATTERNS:
        if rx.search(t):
            return label
    for label, rx in extra_patterns or ():
        if rx.search(t):
            return label
    return None


def is_confirm_utterance(text: Any) -> bool:
    t = strip_punctuation_and_space(text or "")
    return bool(t and CONFIRM_WORDS_RE.match(t))


def is_cancel_utterance(text: Any) -> bool:
    t = strip_punctuation_and_space(text or "")
    return bool(t and CANCEL_WORDS_RE.match(t))


class ExecutionBudget:
    """Enforces max_steps (default 3) and max_duration_s (default 10s) with /stop trip."""

    def __init__(
        self,
        max_steps: int = DEFAULT_MAX_STEPS,
        max_duration_s: float = DEFAULT_MAX_DURATION_S,
        clock: Optional[Callable[[], float]] = None,
        stop_fn: Optional[Callable[[str], Any]] = None,
    ):
        self.max_steps = max(1, int(max_steps))
        self.max_duration_s = float(max_duration_s)
        self._clock = clock if clock is not None else time.monotonic
        self._stop_fn = stop_fn
        self.start_t = float(self._clock())
        self.steps_executed = 0
        self.tripped = False
        self.trip_reason: Optional[str] = None
        self.stop_called = False
        self.stop_result: Any = None

    def elapsed_s(self) -> float:
        return max(0.0, float(self._clock()) - self.start_t)

    def _trip(self, reason: str) -> dict[str, Any]:
        if not self.tripped:
            self.tripped = True
            self.trip_reason = reason
            if self._stop_fn is not None:
                self.stop_called = True
                try:
                    self.stop_result = self._stop_fn(reason)
                except Exception as e:
                    self.stop_result = {"ok": False, "error": type(e).__name__}
        return {
            "allowed": False,
            "tripped": True,
            "reason": self.trip_reason,
            "steps_executed": self.steps_executed,
            "elapsed_s": round(self.elapsed_s(), 3),
            "stop_called": self.stop_called,
            "stop_result": self.stop_result,
        }

    def check_before_step(self) -> dict[str, Any]:
        if self.tripped:
            return self._trip(self.trip_reason or "tripped")
        if self.steps_executed >= self.max_steps:
            return self._trip("max_steps_exceeded")
        if self.elapsed_s() >= self.max_duration_s:
            return self._trip("max_duration_exceeded")
        return {
            "allowed": True,
            "tripped": False,
            "reason": None,
            "steps_executed": self.steps_executed,
            "elapsed_s": round(self.elapsed_s(), 3),
            "stop_called": False,
            "stop_result": None,
        }

    def record_step_done(self) -> dict[str, Any]:
        self.steps_executed += 1
        if self.elapsed_s() > self.max_duration_s:
            return self._trip("max_duration_exceeded")
        return {
            "allowed": True,
            "tripped": False,
            "reason": None,
            "steps_executed": self.steps_executed,
            "elapsed_s": round(self.elapsed_s(), 3),
            "stop_called": False,
            "stop_result": None,
        }


class SafetyGuard:
    """Stateful safety gate coordinating fullscreen check, high-risk confirmation, custom rules, and budgets."""

    def __init__(
        self,
        foreground_provider: Optional[Callable[[], Optional[dict[str, Any]]]] = None,
        clock: Optional[Callable[[], float]] = None,
        confirm_timeout_s: float = DEFAULT_CONFIRM_TIMEOUT_S,
        max_steps: int = DEFAULT_MAX_STEPS,
        max_duration_s: float = DEFAULT_MAX_DURATION_S,
        min_chars: int = DEFAULT_MIN_CHARS,
        min_confidence: float = DEFAULT_MIN_CONFIDENCE,
        extra_high_risk_patterns: Optional[Iterable[Any]] = None,
        extra_forbidden_patterns: Optional[Iterable[Any]] = None,
        extra_game_patterns: Optional[Iterable[Any]] = None,
        policy: Optional[dict[str, Any]] = None,
        policy_file: Optional[str] = None,
    ):
        cfg: dict[str, Any] = {}
        if policy_file:
            cfg.update(load_safety_policy(policy_file))
        if isinstance(policy, dict):
            cfg.update(policy)

        self._fg_provider = foreground_provider if foreground_provider is not None else _win32_foreground_snapshot
        self._clock = clock if clock is not None else time.monotonic
        self.confirm_timeout_s = float(cfg.get("confirm_timeout_s", confirm_timeout_s))
        self.max_steps = int(cfg.get("max_steps", max_steps))
        self.max_duration_s = float(cfg.get("max_duration_s", max_duration_s))
        self.min_chars = int(cfg.get("min_chars", min_chars))
        self.min_confidence = float(cfg.get("min_confidence", min_confidence))

        hr_list = list(_compile_high_risk_entries(cfg.get("high_risk_verbs")))
        hr_list.extend(_compile_high_risk_entries(extra_high_risk_patterns))
        self._extra_high_risk = hr_list

        fb_list = list(_compile_extra_regexes(cfg.get("hard_deny_patterns")))
        fb_list.extend(_compile_extra_regexes(extra_forbidden_patterns))
        self._extra_forbidden = fb_list

        gm_list = list(_compile_extra_regexes(cfg.get("game_patterns")))
        gm_list.extend(_compile_extra_regexes(extra_game_patterns))
        self._extra_games = gm_list

        self._lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}
        self._latest_pending_id: Optional[str] = None

    @classmethod
    def from_policy_file(cls, policy_file: str, **kwargs: Any) -> "SafetyGuard":
        return cls(policy_file=policy_file, **kwargs)

    def add_high_risk_rule(self, verb: str, pattern: str) -> None:
        self._extra_high_risk.append((str(verb).strip(), re.compile(str(pattern), re.I)))

    def add_hard_deny_rule(self, pattern: str) -> None:
        self._extra_forbidden.append(re.compile(str(pattern), re.I))

    def check_transcript(self, text: Any, confidence: Optional[float] = None) -> dict[str, Any]:
        return filter_transcript(
            text,
            confidence=confidence,
            min_chars=self.min_chars,
            min_confidence=self.min_confidence,
        )

    def check_fullscreen(self) -> dict[str, Any]:
        try:
            info = self._fg_provider()
        except Exception:
            info = None
        return evaluate_fullscreen_or_game(info, extra_game_regexes=self._extra_games)

    def check_action_in_fullscreen(self, action_kind: str) -> dict[str, Any]:
        if str(action_kind or "").lower() not in INTERACTIVE_ACTION_KINDS:
            return {"allowed": True, "announce_only": False, "reason": "non_interactive_action"}
        fg = self.check_fullscreen()
        if fg["blocked"]:
            return {
                "allowed": False,
                "announce_only": True,
                "reason": "fullscreen_or_game_guard",
                "detail": fg["reason"],
                "fullscreen": fg["fullscreen"],
                "game": fg["game"],
            }
        return {"allowed": True, "announce_only": False, "reason": fg["reason"]}

    def _prune_expired_locked(self, now: float) -> list[str]:
        expired = [cid for cid, item in self._pending.items() if now > item["expires_at"]]
        for cid in expired:
            self._pending.pop(cid, None)
            if self._latest_pending_id == cid:
                self._latest_pending_id = None
        return expired

    def evaluate_command_risk(
        self,
        text: Any,
        action_kind: str = "",
        payload: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        t = ("" if text is None else str(text)).strip()
        if is_proxy_control_text(t, extra_forbidden_regexes=self._extra_forbidden):
            return {
                "decision": "deny",
                "allow_confirm": False,
                "reason": "proxy_or_policy_forbidden",
                "verb": "网络代理/策略禁令",
                "message": "已拒绝：禁止通过语音启停网络代理或触发硬禁令规则（即使确认也不执行）。",
            }

        verb = match_high_risk_verb(t, extra_patterns=self._extra_high_risk)
        if verb is not None:
            now = float(self._clock())
            cid = "cfm_" + uuid.uuid4().hex[:10]
            with self._lock:
                self._prune_expired_locked(now)
                self._pending[cid] = {
                    "confirm_id": cid,
                    "verb": verb,
                    "action_kind": str(action_kind or "high_risk"),
                    "text": t,
                    "payload": dict(payload) if isinstance(payload, dict) else {},
                    "created_at": now,
                    "expires_at": now + self.confirm_timeout_s,
                }
                self._latest_pending_id = cid
            return {
                "decision": "confirm_required",
                "allow_confirm": True,
                "confirm_id": cid,
                "confirm_timeout_s": self.confirm_timeout_s,
                "reason": "high_risk_requires_confirmation",
                "verb": verb,
                "message": "高危操作（%s）未执行，请在 %.0f 秒内二次确认。" % (verb, self.confirm_timeout_s),
            }

        return {"decision": "allow", "allow_confirm": False, "reason": "ok", "verb": None}

    def confirm_pending(self, confirm_id: Optional[str] = None) -> dict[str, Any]:
        now = float(self._clock())
        with self._lock:
            cid = str(confirm_id or self._latest_pending_id or "").strip()
            item = self._pending.get(cid) if cid else None
            if item is None:
                self._prune_expired_locked(now)
                return {
                    "decision": "no_pending",
                    "confirmed": False,
                    "reason": "no_pending_confirmation",
                    "item": None,
                }
            if now > item["expires_at"]:
                self._pending.pop(cid, None)
                if self._latest_pending_id == cid:
                    self._latest_pending_id = None
                return {
                    "decision": "expired",
                    "confirmed": False,
                    "reason": "confirm_timeout",
                    "verb": item["verb"],
                    "item": None,
                }
            self._pending.pop(cid, None)
            if self._latest_pending_id == cid:
                self._latest_pending_id = None

        if is_proxy_control_text(item.get("text", ""), extra_forbidden_regexes=self._extra_forbidden):
            return {
                "decision": "deny",
                "confirmed": False,
                "reason": "proxy_or_policy_forbidden",
                "verb": item.get("verb"),
                "item": None,
            }

        return {
            "decision": "confirmed",
            "confirmed": True,
            "reason": "ok",
            "verb": item["verb"],
            "item": item,
        }

    def cancel_pending(self, confirm_id: Optional[str] = None) -> dict[str, Any]:
        now = float(self._clock())
        with self._lock:
            self._prune_expired_locked(now)
            cid = str(confirm_id or self._latest_pending_id or "").strip()
            item = self._pending.pop(cid, None) if cid else None
            if self._latest_pending_id == cid:
                self._latest_pending_id = None
        return {"cancelled": item is not None, "confirm_id": cid if item else None}

    def has_pending(self) -> bool:
        now = float(self._clock())
        with self._lock:
            self._prune_expired_locked(now)
            return bool(self._pending)

    def new_budget(
        self,
        stop_fn: Optional[Callable[[str], Any]] = None,
        max_steps: Optional[int] = None,
        max_duration_s: Optional[float] = None,
    ) -> ExecutionBudget:
        return ExecutionBudget(
            max_steps=self.max_steps if max_steps is None else max_steps,
            max_duration_s=self.max_duration_s if max_duration_s is None else max_duration_s,
            clock=self._clock,
            stop_fn=stop_fn,
        )
