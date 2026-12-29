#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Pure Win32 (ctypes + GDI Layered Window) non-focusing auto-hide Fluent HUD for ScreenOps Voice v3.

Design invariants:
  - Zero tkinter / WebView2 / Chromium / third-party dependencies (runs cleanly under pythonw.exe).
  - Extended window styles strictly WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED.
    WS_EX_TOPMOST is explicitly forbidden.
  - Shown via SW_SHOWNOACTIVATE, hidden via SW_HIDE; WndProc returns MA_NOACTIVATE on WM_MOUSEACTIVATE
    so appearing or clicking never steals focus or triggers takeover self-abort.
  - Auto-hide state machine (--auto-hide default ON, --idle-hide-s 3.0s):
    * Hides via SW_HIDE after idle_hide_s seconds of continuous idle.
    * Immediately pops up via SW_SHOWNOACTIVATE on listening / executing / stopped / completion feedback.
    * Fullscreen gaming mode is hidden by default unless explicitly woken by voice, showing "游戏静默中"
      for 2.0 seconds before hiding again.
  - Bridge token priority: BRIDGE_TOKEN / UIA_BRIDGE_TOKEN env -> SCREENOPS_TOKEN_FILE env -> relative file.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import socket
import sys
import threading
import time
from typing import Any, Optional

# ---------------- Token Resolution (Env / Relative Path Only) ----------------
DEFAULT_BRIDGE_TOKEN_FILE = os.path.join("bridge", ".screenops_token")


def _resolve_token_candidates(token_file: Optional[str]) -> list[str]:
    if token_file is not None:
        return [str(token_file)] if str(token_file).strip() else []
    env_file = os.environ.get("SCREENOPS_TOKEN_FILE", "").strip()
    if env_file:
        return [env_file]
    here = os.path.dirname(os.path.abspath(__file__))
    repo_tok = os.path.normpath(os.path.join(here, "..", "bridge", ".screenops_token"))
    return [DEFAULT_BRIDGE_TOKEN_FILE, ".screenops_token", repo_tok]


def load_bridge_token(token_file: Optional[str] = None) -> str:
    """Read X-Bridge-Token from BRIDGE_TOKEN / UIA_BRIDGE_TOKEN env first, else token file. Never logs value."""
    for env_key in ("BRIDGE_TOKEN", "UIA_BRIDGE_TOKEN"):
        env_tok = os.environ.get(env_key, "").strip()
        if env_tok:
            return env_tok
    for path in _resolve_token_candidates(token_file):
        try:
            if path and os.path.isfile(path):
                with open(path, "r", encoding="utf-8-sig") as fh:
                    tok = fh.read().strip()
                    if tok:
                        return tok
        except OSError:
            continue
    return ""


def token_source_label(token_file: Optional[str] = None) -> str:
    if os.environ.get("BRIDGE_TOKEN", "").strip():
        return "env:BRIDGE_TOKEN"
    if os.environ.get("UIA_BRIDGE_TOKEN", "").strip():
        return "env:UIA_BRIDGE_TOKEN"
    env_file = os.environ.get("SCREENOPS_TOKEN_FILE", "").strip()
    for path in _resolve_token_candidates(token_file):
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8-sig") as fh:
                    if fh.read().strip():
                        if token_file is None and env_file and path == env_file:
                            return "env_file:SCREENOPS_TOKEN_FILE"
                        return f"file:{path}"
            except OSError:
                pass
    return "missing"


# ---------------- Win32 & Fluent Palette Constants ----------------
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008  # Explicitly forbidden; kept only for assertion checks.
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

HUD_EX_STYLE = WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED
HUD_STYLE = WS_POPUP

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
LWA_ALPHA = 0x00000002

WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_MOUSEACTIVATE = 0x0021
WM_TIMER = 0x0113
WM_APP_UPDATE = 0x8001
WM_APP_QUIT = 0x8002
HUD_TIMER_ID = 1
ERROR_ALREADY_EXISTS = 183

MA_NOACTIVATE = 3
TRANSPARENT = 1
DT_LEFT = 0x00000000
DT_SINGLELINE = 0x00000020
DT_VCENTER = 0x00000004
DT_END_ELLIPSIS = 0x00008000
PS_SOLID = 0
SPI_GETWORKAREA = 0x0030
CS_HREDRAW = 0x0002
CS_VREDRAW = 0x0001


def rgb_colorref(hex_color: str) -> int:
    s = hex_color.lstrip("#")
    r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    return r | (g << 8) | (b << 16)


HEX_BG = "#151923"
HEX_CARD = "#1C2230"
HEX_BORDER = "#2A3448"
HEX_TEXT = "#E8EEF7"
HEX_SUB = "#9BA7BE"
HEX_ACCENT = "#38BDF8"
HEX_OK = "#34D399"
HEX_WARN = "#FBBF24"
HEX_ERR = "#F87171"

STATE_META = {
    "idle": {"label": "待命", "hex": HEX_ACCENT, "detail": "语音控屏已就绪"},
    "listening": {"label": "录音中", "hex": "#5CCBFF", "detail": "正在采集语音指令"},
    "executing": {"label": "执行中", "hex": HEX_OK, "detail": "正在执行桌面动作"},
    "stopped": {"label": "已急停", "hex": HEX_ERR, "detail": "动作已中断，等待恢复"},
    "gaming": {"label": "全屏静默", "hex": HEX_WARN, "detail": "检测到全屏游戏，只播报不执行"},
}

DEFAULT_BRIDGE_PORT = 8799
DEFAULT_DAEMON_PORT = 8792
DEFAULT_IDLE_HIDE_S = 3.0
GAMING_WAKE_SHOW_S = 2.0
LISTENING_STALE_S = 15.0
HUD_WIDTH = 264
HUD_HEIGHT = 76
HUD_MARGIN = 18
HTTP_TIMEOUT = 0.25
HUD_MUTEX_NAME = "Local\\ScreenOps_VoiceHud_Singleton"


# ---------------- Loopback HTTP Polling Helper ----------------
import http.client  # noqa: E402


def http_get_json_local(
    port: int,
    path: str,
    headers: Optional[dict[str, str]] = None,
    timeout: float = HTTP_TIMEOUT,
) -> Optional[dict[str, Any]]:
    """Strict IPv4 loopback GET bypassing system proxy, DNS, and IPv6 fallback."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    conn = None
    try:
        sock.connect(("127.0.0.1", int(port)))
        conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=timeout)
        conn.sock = sock
        sock = None
        req_headers = {"Connection": "close"}
        if headers:
            req_headers.update(headers)
        conn.request("GET", path, headers=req_headers)
        resp = conn.getresponse()
        if resp.status != 200:
            return None
        data = json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def derive_hud_state(
    daemon_status: Optional[dict[str, Any]],
    bridge_state: Optional[dict[str, Any]],
    events: Optional[list[dict[str, Any]]] = None,
    mic_listening: bool = False,
    now: Optional[float] = None,
    idle_hide_s: float = DEFAULT_IDLE_HIDE_S,
) -> dict[str, Any]:
    """Map daemon /status + 8799 /state + /events into one of 5 UI states."""
    daemon = daemon_status or {}
    bridge = bridge_state or {}
    evs = events or []
    now_ts = time.time() if now is None else float(now)

    hud_ev = daemon.get("hud_event") if isinstance(daemon.get("hud_event"), dict) else None
    ev_seq = 0
    ev_phase = ""
    ev_text = ""
    ev_result = ""
    ev_ts = 0.0
    ev_age = 999999.0
    if hud_ev is not None:
        try:
            ev_seq = int(hud_ev.get("seq") or 0)
        except (TypeError, ValueError):
            ev_seq = 0
        ev_phase = str(hud_ev.get("phase") or "").strip().lower()
        ev_text = str(hud_ev.get("text") or "").strip()
        ev_result = str(hud_ev.get("result") or "").strip()
        try:
            ev_ts = float(hud_ev.get("ts") or 0.0)
        except (TypeError, ValueError):
            ev_ts = 0.0
        if ev_ts > 0.0:
            ev_age = max(0.0, now_ts - ev_ts)

    ev_meta = {
        "event_seq": ev_seq,
        "event_phase": ev_phase,
        "event_ts": ev_ts,
        "feedback": False,
        "gaming_woken": False,
    }

    if daemon.get("gaming"):
        reason = str(daemon.get("game_reason") or "").strip()
        woken = ev_phase in ("listening", "executing", "done", "stopped") and ev_age <= GAMING_WAKE_SHOW_S
        ev_meta["gaming_woken"] = woken
        if woken:
            detail = f"游戏静默中 ({reason})" if reason else "游戏静默中"
        else:
            detail = f"游戏静默 ({reason})" if reason else STATE_META["gaming"]["detail"]
        return _pack_state("gaming", detail, daemon_up=bool(daemon_status), bridge_up=bool(bridge_state), extra=ev_meta)

    tk = bridge.get("takeover") if isinstance(bridge.get("takeover"), dict) else {}
    stopped_flag = bool(tk.get("stopped")) or bool(tk.get("active")) or bool(tk.get("paused"))
    stop_reason = str(tk.get("reason") or "")
    last_ev_type = ""
    for ev in reversed(evs):
        t = str(ev.get("type") or "")
        if t in ("takeover_stop", "resume", "voice_resume", "voice_stop", "voice_listening", "voice_idle"):
            last_ev_type = t
            if t in ("takeover_stop", "voice_stop") and not stop_reason:
                data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
                stop_reason = str(data.get("reason") or "")
            break

    ev_stopped = ev_phase == "stopped" and ev_age <= max(float(idle_hide_s), DEFAULT_IDLE_HIDE_S)
    if stopped_flag or last_ev_type in ("takeover_stop", "voice_stop") or ev_stopped:
        r_txt = stop_reason or ev_text or ev_result
        detail = f"急停：{r_txt}" if r_txt else STATE_META["stopped"]["detail"]
        return _pack_state("stopped", detail, daemon_up=bool(daemon_status), bridge_up=bool(bridge_state), extra=ev_meta)

    if bridge.get("busy") or (ev_phase == "executing" and ev_age <= LISTENING_STALE_S):
        op = str(bridge.get("active_op") or "").strip() or ev_text
        detail = f"执行：{op}" if op else STATE_META["executing"]["detail"]
        return _pack_state("executing", detail, daemon_up=bool(daemon_status), bridge_up=bool(bridge_state), extra=ev_meta)

    d_state = str(daemon.get("state") or "")
    if mic_listening or last_ev_type == "voice_listening" or d_state == "listening" or (
        ev_phase == "listening" and ev_age <= LISTENING_STALE_S
    ):
        detail = ev_text if ev_text else STATE_META["listening"]["detail"]
        return _pack_state("listening", detail, daemon_up=bool(daemon_status), bridge_up=bool(bridge_state), extra=ev_meta)

    if ev_phase == "done" and ev_age <= max(0.5, float(idle_hide_s)):
        ev_meta["feedback"] = True
        fb_detail = f"完成：{ev_text}" if ev_text else (f"完成：{ev_result}" if ev_result else "指令已处理")
        return _pack_state(
            "idle",
            fb_detail,
            daemon_up=bool(daemon_status),
            bridge_up=bool(bridge_state),
            label_override="已完成",
            color_override=HEX_OK,
            extra=ev_meta,
        )

    if daemon_status is None and bridge_state is None:
        return _pack_state("idle", "等待 8792 / 8799 连接", daemon_up=False, bridge_up=False, extra=ev_meta)
    if d_state == "heavy":
        return _pack_state("idle", "重型语音就绪（待命）", daemon_up=bool(daemon_status), bridge_up=bool(bridge_state), extra=ev_meta)
    return _pack_state("idle", STATE_META["idle"]["detail"], daemon_up=bool(daemon_status), bridge_up=bool(bridge_state), extra=ev_meta)


def _pack_state(
    key: str,
    detail: str,
    daemon_up: bool,
    bridge_up: bool,
    label_override: Optional[str] = None,
    color_override: Optional[str] = None,
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    meta = STATE_META[key]
    out = {
        "key": key,
        "label": label_override or meta["label"],
        "color_hex": color_override or meta["hex"],
        "detail": detail,
        "daemon_up": daemon_up,
        "bridge_up": bridge_up,
    }
    if extra:
        out.update(extra)
    return out


class HudVisibilityController:
    """Deterministic auto-hide visibility state machine (pure Python, injectable clock)."""

    def __init__(
        self,
        auto_hide: bool = True,
        idle_hide_s: float = DEFAULT_IDLE_HIDE_S,
        gaming_wake_s: float = GAMING_WAKE_SHOW_S,
    ):
        self.auto_hide = bool(auto_hide)
        self.idle_hide_s = max(0.1, float(idle_hide_s))
        self.gaming_wake_s = max(0.2, float(gaming_wake_s))
        self.visible = False
        self._initialized = False
        self._idle_since: Optional[float] = None
        self._gaming_wake_until: float = 0.0
        self._last_event_seq: Optional[int] = None

    def _consume_fresh_voice_event(self, snap: dict[str, Any]) -> bool:
        ev_seq = int(snap.get("event_seq") or 0)
        ev_phase = str(snap.get("event_phase") or "").strip().lower()
        wake_phases = ("listening", "executing", "done", "stopped")
        if self._last_event_seq is None:
            self._last_event_seq = ev_seq
            if snap.get("key") == "gaming":
                return bool(snap.get("gaming_woken"))
            return bool(snap.get("feedback")) and ev_phase in wake_phases
        if ev_seq > self._last_event_seq:
            self._last_event_seq = ev_seq
            return ev_phase in wake_phases
        return False

    def step(self, snap: dict[str, Any], now: float) -> Optional[int]:
        now = float(now)
        first_step = not self._initialized
        self._initialized = True

        if not self.auto_hide:
            if not self.visible:
                self.visible = True
                return SW_SHOWNOACTIVATE
            return None

        key = str(snap.get("key") or "idle")
        fresh_event = self._consume_fresh_voice_event(snap)

        if key == "gaming":
            self._idle_since = None
            if fresh_event or (first_step and bool(snap.get("gaming_woken"))):
                self._gaming_wake_until = max(self._gaming_wake_until, now + self.gaming_wake_s)
            if now < self._gaming_wake_until:
                if not self.visible:
                    self.visible = True
                    return SW_SHOWNOACTIVATE
                return None
            if self.visible:
                self.visible = False
                return SW_HIDE
            return None

        self._gaming_wake_until = 0.0

        if key in ("listening", "executing", "stopped"):
            self._idle_since = None
            if not self.visible:
                self.visible = True
                return SW_SHOWNOACTIVATE
            return None

        if fresh_event or (first_step and bool(snap.get("feedback"))):
            self._idle_since = now
            if not self.visible:
                self.visible = True
                return SW_SHOWNOACTIVATE
            return None

        if first_step and self._idle_since is None:
            self._idle_since = now
            self.visible = True
            return SW_SHOWNOACTIVATE

        if self.visible:
            if self._idle_since is None:
                self._idle_since = now
                return None
            if (now - self._idle_since) >= self.idle_hide_s:
                self.visible = False
                return SW_HIDE
            return None

        return None


def validate_window_contract() -> dict[str, Any]:
    """Static verification helper for non-focusing & non-topmost invariants."""
    return {
        "ex_style": HUD_EX_STYLE,
        "has_noactivate": bool(HUD_EX_STYLE & WS_EX_NOACTIVATE),
        "has_toolwindow": bool(HUD_EX_STYLE & WS_EX_TOOLWINDOW),
        "has_layered": bool(HUD_EX_STYLE & WS_EX_LAYERED),
        "has_topmost": bool(HUD_EX_STYLE & WS_EX_TOPMOST),
        "show_cmd": SW_SHOWNOACTIVATE,
        "hide_cmd": SW_HIDE,
        "mouse_activate_return": MA_NOACTIVATE,
    }


class HudPoller:
    """Background polling loop reading 8799 /events + /state and 8792 /status."""

    def __init__(
        self,
        daemon_port: int = DEFAULT_DAEMON_PORT,
        bridge_port: int = DEFAULT_BRIDGE_PORT,
        token_file: Optional[str] = None,
        interval_s: float = 0.25,
        idle_hide_s: float = DEFAULT_IDLE_HIDE_S,
        on_update=None,
    ):
        self.daemon_port = int(daemon_port)
        self.bridge_port = int(bridge_port)
        self.token_file = token_file
        self.interval_s = float(interval_s)
        self.idle_hide_s = float(idle_hide_s)
        self.on_update = on_update
        self._stop = threading.Event()
        self._last_seq = 0
        self._recent_events: list[dict[str, Any]] = []
        self._last_snapshot = derive_hud_state(None, None, [], idle_hide_s=self.idle_hide_s)
        self._thread: Optional[threading.Thread] = None

    @property
    def snapshot(self) -> dict[str, Any]:
        return dict(self._last_snapshot)

    def poll_once(self) -> dict[str, Any]:
        token = load_bridge_token(self.token_file)
        headers = {"X-Bridge-Token": token} if token else {}

        daemon_status = http_get_json_local(self.daemon_port, "/status", timeout=HTTP_TIMEOUT)
        bridge_state = None
        if token:
            bridge_state = http_get_json_local(self.bridge_port, "/state", headers=headers, timeout=HTTP_TIMEOUT)
            ev_resp = http_get_json_local(
                self.bridge_port,
                f"/events?since={self._last_seq}&limit=50",
                headers=headers,
                timeout=HTTP_TIMEOUT,
            )
            if ev_resp and ev_resp.get("ok"):
                evs = ev_resp.get("events")
                if isinstance(evs, list) and evs:
                    self._recent_events.extend(evs)
                    if len(self._recent_events) > 80:
                        self._recent_events = self._recent_events[-80:]
                try:
                    self._last_seq = max(self._last_seq, int(ev_resp.get("last_seq") or 0))
                except (TypeError, ValueError):
                    pass

        snap = derive_hud_state(daemon_status, bridge_state, self._recent_events, idle_hide_s=self.idle_hide_s)
        changed = snap != self._last_snapshot
        self._last_snapshot = snap
        if changed and self.on_update is not None:
            try:
                self.on_update(snap)
            except Exception:
                pass
        return snap

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="screenops-voice-hud-poller", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.poll_once()
            self._stop.wait(self.interval_s)


# ---------------- Pure Win32 Layered HUD Window ----------------
def _run_win32_window(
    poller: HudPoller,
    duration_s: float = 0.0,
    auto_hide: bool = True,
    idle_hide_s: float = DEFAULT_IDLE_HIDE_S,
) -> int:
    if sys.platform != "win32":
        raise RuntimeError("voice_hud GUI requires Windows")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
    kernel32.CreateMutexW.restype = wt.HANDLE
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    h_mutex = kernel32.CreateMutexW(None, False, HUD_MUTEX_NAME)
    if h_mutex and ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(h_mutex)
        return 0

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.UINT),
            ("style", wt.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wt.HINSTANCE),
            ("hIcon", wt.HICON),
            ("hCursor", wt.HANDLE),
            ("hbrBackground", wt.HBRUSH),
            ("lpszMenuName", wt.LPCWSTR),
            ("lpszClassName", wt.LPCWSTR),
            ("hIconSm", wt.HICON),
        ]

    class PAINTSTRUCT(ctypes.Structure):
        _fields_ = [
            ("hdc", wt.HDC),
            ("fErase", wt.BOOL),
            ("rcPaint", wt.RECT),
            ("fRestore", wt.BOOL),
            ("fIncUpdate", wt.BOOL),
            ("rgbReserved", ctypes.c_byte * 32),
        ]

    class MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", wt.HWND),
            ("message", wt.UINT),
            ("wParam", wt.WPARAM),
            ("lParam", wt.LPARAM),
            ("time", wt.DWORD),
            ("pt", wt.POINT),
        ]

    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wt.ATOM
    user32.CreateWindowExW.argtypes = [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
    ]
    user32.CreateWindowExW.restype = wt.HWND
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    user32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, wt.BYTE, wt.DWORD]
    user32.SetLayeredWindowAttributes.restype = wt.BOOL
    user32.SetWindowRgn.argtypes = [wt.HWND, wt.HRGN, wt.BOOL]
    user32.SetWindowRgn.restype = ctypes.c_int
    user32.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.BeginPaint.restype = wt.HDC
    user32.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.EndPaint.restype = wt.BOOL
    user32.InvalidateRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT), wt.BOOL]
    user32.InvalidateRect.restype = wt.BOOL
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostMessageW.restype = wt.BOOL
    user32.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
    user32.FillRect.restype = ctypes.c_int
    user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.RECT), wt.UINT]
    user32.DrawTextW.restype = ctypes.c_int
    user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, wt.LPVOID, wt.UINT]
    user32.SystemParametersInfoW.restype = wt.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wt.HWND, wt.UINT, wt.UINT]
    user32.GetMessageW.restype = wt.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, wt.LPVOID]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
    user32.KillTimer.restype = wt.BOOL

    gdi32.CreateSolidBrush.argtypes = [wt.COLORREF]
    gdi32.CreateSolidBrush.restype = wt.HBRUSH
    gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wt.COLORREF]
    gdi32.CreatePen.restype = wt.HPEN
    gdi32.CreateRoundRectRgn.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int
    ]
    gdi32.CreateRoundRectRgn.restype = wt.HRGN
    gdi32.RoundRect.argtypes = [
        wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int
    ]
    gdi32.RoundRect.restype = wt.BOOL
    gdi32.Ellipse.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.Ellipse.restype = wt.BOOL
    gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    gdi32.SelectObject.restype = wt.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    gdi32.DeleteObject.restype = wt.BOOL
    gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
    gdi32.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
    gdi32.CreateFontW.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.LPCWSTR,
    ]
    gdi32.CreateFontW.restype = wt.HFONT

    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wt.HINSTANCE

    h_inst = kernel32.GetModuleHandleW(None)
    class_name = "ScreenOps_VoiceHud_NoActivate"

    bg_brush = gdi32.CreateSolidBrush(rgb_colorref(HEX_BG))
    card_brush = gdi32.CreateSolidBrush(rgb_colorref(HEX_CARD))
    border_pen = gdi32.CreatePen(PS_SOLID, 1, rgb_colorref(HEX_BORDER))
    font_title = gdi32.CreateFontW(-18, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
    font_sub = gdi32.CreateFontW(-13, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")

    init_snap = poller.poll_once()
    vis_ctrl = HudVisibilityController(auto_hide=auto_hide, idle_hide_s=idle_hide_s)
    state_holder = {"snap": init_snap, "hwnd": 0}

    def paint_hud(hwnd: int) -> None:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        if not hdc:
            return
        try:
            snap = state_holder["snap"]
            dot_color = rgb_colorref(snap["color_hex"])

            rc_full = wt.RECT(0, 0, HUD_WIDTH, HUD_HEIGHT)
            user32.FillRect(hdc, ctypes.byref(rc_full), bg_brush)

            old_brush = gdi32.SelectObject(hdc, card_brush)
            old_pen = gdi32.SelectObject(hdc, border_pen)
            gdi32.RoundRect(hdc, 1, 1, HUD_WIDTH - 1, HUD_HEIGHT - 1, 16, 16)
            gdi32.SelectObject(hdc, old_brush)
            gdi32.SelectObject(hdc, old_pen)

            dot_brush = gdi32.CreateSolidBrush(dot_color)
            dot_pen = gdi32.CreatePen(PS_SOLID, 1, dot_color)
            old_b2 = gdi32.SelectObject(hdc, dot_brush)
            old_p2 = gdi32.SelectObject(hdc, dot_pen)
            gdi32.Ellipse(hdc, 18, 30, 32, 44)
            gdi32.SelectObject(hdc, old_b2)
            gdi32.SelectObject(hdc, old_p2)
            gdi32.DeleteObject(dot_brush)
            gdi32.DeleteObject(dot_pen)

            gdi32.SetBkMode(hdc, TRANSPARENT)

            old_font = gdi32.SelectObject(hdc, font_title)
            gdi32.SetTextColor(hdc, rgb_colorref(HEX_TEXT))
            rc_title = wt.RECT(44, 14, HUD_WIDTH - 14, 38)
            user32.DrawTextW(hdc, snap["label"], -1, ctypes.byref(rc_title), DT_LEFT | DT_VCENTER | DT_SINGLELINE)

            gdi32.SelectObject(hdc, font_sub)
            gdi32.SetTextColor(hdc, rgb_colorref(HEX_SUB))
            rc_sub = wt.RECT(44, 39, HUD_WIDTH - 14, 62)
            user32.DrawTextW(
                hdc, snap["detail"], -1, ctypes.byref(rc_sub),
                DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS,
            )
            gdi32.SelectObject(hdc, old_font)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))

    def wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        if msg == WM_PAINT:
            paint_hud(hwnd)
            return 0
        if msg == WM_APP_UPDATE:
            cmd = vis_ctrl.step(state_holder["snap"], time.monotonic())
            if cmd is not None:
                user32.ShowWindow(hwnd, cmd)
            if vis_ctrl.visible:
                user32.InvalidateRect(hwnd, None, True)
            return 0
        if msg == WM_TIMER:
            cmd = vis_ctrl.step(state_holder["snap"], time.monotonic())
            if cmd is not None:
                user32.ShowWindow(hwnd, cmd)
                if cmd == SW_SHOWNOACTIVATE:
                    user32.InvalidateRect(hwnd, None, True)
            return 0
        if msg == WM_APP_QUIT:
            user32.KillTimer(hwnd, HUD_TIMER_ID)
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wnd_proc_cb = WNDPROC(wnd_proc)

    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.style = CS_HREDRAW | CS_VREDRAW
    wc.lpfnWndProc = wnd_proc_cb
    wc.hInstance = h_inst
    wc.hbrBackground = bg_brush
    wc.lpszClassName = class_name
    user32.RegisterClassExW(ctypes.byref(wc))

    wa = wt.RECT(0, 0, 1920, 1080)
    user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(wa), 0)
    pos_x = max(0, wa.right - HUD_WIDTH - HUD_MARGIN)
    pos_y = max(0, wa.bottom - HUD_HEIGHT - HUD_MARGIN)

    assert (HUD_EX_STYLE & WS_EX_TOPMOST) == 0, "WS_EX_TOPMOST is forbidden"

    hwnd = user32.CreateWindowExW(
        HUD_EX_STYLE,
        class_name,
        "ScreenOps Voice HUD",
        HUD_STYLE,
        pos_x,
        pos_y,
        HUD_WIDTH,
        HUD_HEIGHT,
        None,
        None,
        h_inst,
        None,
    )
    if not hwnd:
        if h_mutex:
            kernel32.CloseHandle(h_mutex)
        raise RuntimeError(f"CreateWindowExW failed: err={ctypes.get_last_error()}")
    state_holder["hwnd"] = hwnd

    rgn = gdi32.CreateRoundRectRgn(0, 0, HUD_WIDTH + 1, HUD_HEIGHT + 1, 16, 16)
    if rgn:
        user32.SetWindowRgn(hwnd, rgn, True)

    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
        pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(wt.HWND(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass

    user32.SetLayeredWindowAttributes(hwnd, 0, 238, LWA_ALPHA)
    init_cmd = vis_ctrl.step(init_snap, time.monotonic())
    user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE if init_cmd == SW_SHOWNOACTIVATE else SW_HIDE)
    user32.SetTimer(hwnd, HUD_TIMER_ID, 200, None)

    def _on_update(snap: dict[str, Any]) -> None:
        state_holder["snap"] = snap
        user32.PostMessageW(hwnd, WM_APP_UPDATE, 0, 0)

    poller.on_update = _on_update
    poller.start()

    if duration_s > 0:
        def _killer() -> None:
            time.sleep(duration_s)
            user32.PostMessageW(hwnd, WM_APP_QUIT, 0, 0)
        threading.Thread(target=_killer, daemon=True).start()

    msg = MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        poller.stop()
        gdi32.DeleteObject(bg_brush)
        gdi32.DeleteObject(card_brush)
        gdi32.DeleteObject(border_pen)
        gdi32.DeleteObject(font_title)
        gdi32.DeleteObject(font_sub)
        if h_mutex:
            kernel32.CloseHandle(h_mutex)

    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Non-focusing Win32 Fluent voice HUD for ScreenOps")
    ap.add_argument("--daemon-port", type=int, default=DEFAULT_DAEMON_PORT)
    ap.add_argument("--bridge-port", type=int, default=DEFAULT_BRIDGE_PORT)
    ap.add_argument("--token-file", default=None, help="Optional token file path (defaults to BRIDGE_TOKEN / SCREENOPS_TOKEN_FILE / bridge/.screenops_token)")
    ap.add_argument("--interval", type=float, default=0.25)
    ap.add_argument("--auto-hide", dest="auto_hide", action="store_true", default=True, help="Auto-hide HUD when idle or gaming (default: enabled)")
    ap.add_argument("--no-auto-hide", dest="auto_hide", action="store_false", help="Keep HUD permanently visible")
    ap.add_argument("--idle-hide-s", type=float, default=DEFAULT_IDLE_HIDE_S, help="Seconds in idle before hiding HUD (default: 3.0)")
    ap.add_argument("--duration", type=float, default=0.0, help="Auto-close after N seconds (smoke test)")
    ap.add_argument("--dry-run", action="store_true", help="Print sanitized contract/state check and exit")
    ap.add_argument("--no-net", action="store_true", help="Skip HTTP calls in --dry-run")
    args = ap.parse_args(argv)

    if args.dry_run:
        contract = validate_window_contract()
        src = token_source_label(args.token_file)
        if args.no_net:
            snap = derive_hud_state(None, None, [], idle_hide_s=args.idle_hide_s)
        else:
            poller = HudPoller(
                daemon_port=args.daemon_port,
                bridge_port=args.bridge_port,
                token_file=args.token_file,
                interval_s=args.interval,
                idle_hide_s=args.idle_hide_s,
            )
            snap = poller.poll_once()
        out = {
            "ok": (
                contract["has_noactivate"]
                and contract["has_toolwindow"]
                and contract["has_layered"]
                and not contract["has_topmost"]
                and contract["show_cmd"] == SW_SHOWNOACTIVATE
                and contract["mouse_activate_return"] == MA_NOACTIVATE
            ),
            "contract": contract,
            "auto_hide": bool(args.auto_hide),
            "idle_hide_s": float(args.idle_hide_s),
            "token_source": src,
            "state": snap,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 1

    poller = HudPoller(
        daemon_port=args.daemon_port,
        bridge_port=args.bridge_port,
        token_file=args.token_file,
        interval_s=args.interval,
        idle_hide_s=args.idle_hide_s,
    )
    return _run_win32_window(
        poller,
        duration_s=args.duration,
        auto_hide=bool(args.auto_hide),
        idle_hide_s=float(args.idle_hide_s),
    )


if __name__ == "__main__":
    sys.exit(main())
