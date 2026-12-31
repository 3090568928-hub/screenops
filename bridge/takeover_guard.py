#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Physical input takeover guard for 8799 UIA HTTP bridge (stdlib + ctypes only).

Installs WH_MOUSE_LL (14) and WH_KEYBOARD_LL (13) hooks on a background daemon
thread with a Win32 message loop. Strictly filters out injected events
(LLMHF_INJECTED / LLKHF_INJECTED) so SendInput / mouse_event / SetCursorPos
never cause false positives.

When armed (e.g. during /batch or drag_xy), any physical mouse displacement
>= threshold (default 12 px), physical mouse button press, physical Escape, or
any physical key press immediately sets stop_event, records pause metadata, and
releases modifier keys. Also provides trigger_stop() for POST /stop and voice
barge-in.
"""
import ctypes
import math
import threading
import time
from ctypes import wintypes

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14

WM_QUIT = 0x0012
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
WM_XBUTTONDOWN = 0x020B

LLMHF_INJECTED = 0x01
LLKHF_INJECTED = 0x10

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

VK_ESCAPE = 0x1B
MODIFIER_VKS = (
    0x11,  # VK_CONTROL
    0xA2,  # VK_LCONTROL
    0xA3,  # VK_RCONTROL
    0x12,  # VK_MENU (Alt)
    0xA4,  # VK_LMENU
    0xA5,  # VK_RMENU
    0x10,  # VK_SHIFT
    0xA0,  # VK_LSHIFT
    0xA1,  # VK_RSHIFT
    0x5B,  # VK_LWIN
    0x5C,  # VK_RWIN
)

MOUSE_DOWN_MSGS = (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN, WM_XBUTTONDOWN)
KEY_DOWN_MSGS = (WM_KEYDOWN, WM_SYSKEYDOWN)

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t
HHOOK = ctypes.c_void_p


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", POINT),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

user32 = ctypes.WinDLL("user32")
kernel32 = ctypes.WinDLL("kernel32")


def _configure_winapi():
    try:
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = HHOOK
        user32.CallNextHookEx.argtypes = [HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = LRESULT
        user32.UnhookWindowsHookEx.argtypes = [HHOOK]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostThreadMessageW.restype = wintypes.BOOL
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    except Exception:
        pass


_configure_winapi()


def release_modifiers(u32=None):
    """Send KEYEVENTF_KEYUP for all modifier keys so nothing stays stuck down."""
    target = u32 if u32 is not None else user32
    sent = 0
    for vk in MODIFIER_VKS:
        try:
            inp = INPUT()
            inp.type = INPUT_KEYBOARD
            inp.u.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
            target.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
            sent += 1
        except Exception:
            continue
    return sent


class TakeoverGuard:
    """Thread-safe physical takeover detector & interruptible stop controller."""

    def __init__(self, move_threshold_px=12.0, on_event=None, release_fn=None):
        self.move_threshold_px = float(move_threshold_px)
        self._on_event = on_event
        self._release_fn = release_fn
        self._lock = threading.Lock()
        self.stop_event = threading.Event()

        self._armed_depth = 0
        self._active_run_id = None
        self._last_pt = None
        self._cum_dist = 0.0

        self._paused = False
        self._reason = None
        self._at = None
        self._paused_run_id = None

        self._thread = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._hooks_active = False
        self._mouse_hook = None
        self._kbd_hook = None
        self._mouse_proc_ref = None
        self._kbd_proc_ref = None

    def set_event_callback(self, cb):
        self._on_event = cb

    def _emit(self, ev_type, run_id, data):
        cb = self._on_event
        if cb is not None:
            try:
                cb(ev_type, run_id, data)
            except Exception:
                pass

    def _call_release(self):
        fn = self._release_fn if self._release_fn is not None else release_modifiers
        try:
            return fn()
        except Exception:
            return 0

    def is_armed(self):
        with self._lock:
            return self._armed_depth > 0

    def is_paused(self):
        with self._lock:
            return self._paused

    def hooks_active(self):
        with self._lock:
            return self._hooks_active

    def status(self):
        with self._lock:
            return {
                "paused": self._paused,
                "reason": self._reason,
                "at": self._at,
                "run_id": self._paused_run_id,
                "hooks_active": self._hooks_active,
            }

    def arm(self, run_id=None, reset=True):
        """Arm takeover detection. Nested calls increment depth safely."""
        with self._lock:
            first = self._armed_depth == 0
            self._armed_depth += 1
            if first:
                if reset:
                    self.stop_event.clear()
                    self._paused = False
                    self._reason = None
                    self._at = None
                    self._paused_run_id = None
                self._active_run_id = run_id
                self._last_pt = None
                self._cum_dist = 0.0
            elif run_id is not None and self._active_run_id is None:
                self._active_run_id = run_id
            return self._active_run_id

    def disarm(self):
        with self._lock:
            if self._armed_depth > 0:
                self._armed_depth -= 1
            if self._armed_depth == 0:
                self._active_run_id = None
                self._last_pt = None
                self._cum_dist = 0.0

    def resume(self):
        """Explicitly clear pause state and stop_event."""
        with self._lock:
            was_paused = self._paused or self.stop_event.is_set()
            self._paused = False
            self._reason = None
            self._at = None
            self._paused_run_id = None
            self._last_pt = None
            self._cum_dist = 0.0
            self.stop_event.clear()
            return bool(was_paused)

    def _pause(self, reason, async_side_effects=False):
        with self._lock:
            if self._paused and self.stop_event.is_set():
                return False, self._paused_run_id
            now = time.time()
            run_id = self._active_run_id
            self._paused = True
            self._reason = str(reason)
            self._at = round(now, 3)
            self._paused_run_id = run_id
            self.stop_event.set()
        def _side_effects():
            self._call_release()
            self._emit("takeover_pause", run_id, {"reason": str(reason), "at": round(now, 3)})
        if async_side_effects:
            threading.Thread(target=_side_effects, name="takeover-release", daemon=True).start()
        else:
            _side_effects()
        return True, run_id

    def trigger_stop(self, reason="api_stop"):
        """Externally stop any active run (POST /stop, voice barge-in, etc.)."""
        rsn = str(reason or "api_stop")
        with self._lock:
            now = time.time()
            run_id = self._active_run_id
            was_armed = self._armed_depth > 0
            self._paused = True
            self._reason = rsn
            self._at = round(now, 3)
            self._paused_run_id = run_id
            self.stop_event.set()
        self._call_release()
        self._emit("stop_requested", run_id, {"reason": rsn, "was_armed": was_armed, "at": round(now, 3)})
        if was_armed:
            self._emit("takeover_pause", run_id, {"reason": rsn, "at": round(now, 3)})
        return {"stopped": bool(was_armed), "interrupted_run_id": run_id if was_armed else None, "reason": rsn}

    def wait_interruptible(self, duration_ms):
        """Wait for duration_ms unless stop_event is set. Returns True if interrupted."""
        ms = max(0.0, float(duration_ms))
        if ms <= 0.0:
            return self.stop_event.is_set()
        return self.stop_event.wait(timeout=ms / 1000.0)

    def on_low_level_mouse(self, flags, x, y, msg, async_side_effects=False):
        """Pure filter/decision logic for WH_MOUSE_LL events. Returns True if pause fired."""
        if flags & LLMHF_INJECTED:
            if msg == WM_MOUSEMOVE or msg in MOUSE_DOWN_MSGS:
                with self._lock:
                    if self._armed_depth > 0:
                        self._last_pt = (int(x), int(y))
            return False
        with self._lock:
            if self._armed_depth <= 0:
                return False
            if msg in MOUSE_DOWN_MSGS:
                trigger = "physical_click"
            elif msg == WM_MOUSEMOVE:
                pt = (int(x), int(y))
                if self._last_pt is None:
                    self._last_pt = pt
                    return False
                dx = pt[0] - self._last_pt[0]
                dy = pt[1] - self._last_pt[1]
                self._last_pt = pt
                self._cum_dist += math.hypot(dx, dy)
                if self._cum_dist >= self.move_threshold_px:
                    trigger = "physical_mouse"
                else:
                    return False
            else:
                return False
        fired, _ = self._pause(trigger, async_side_effects=async_side_effects)
        return fired

    def on_low_level_key(self, flags, vk, msg, async_side_effects=False):
        """Pure filter/decision logic for WH_KEYBOARD_LL events. Returns True if pause fired."""
        if flags & LLKHF_INJECTED:
            return False
        if msg not in KEY_DOWN_MSGS:
            return False
        with self._lock:
            if self._armed_depth <= 0:
                return False
        trigger = "physical_esc" if int(vk) == VK_ESCAPE else "physical_key"
        fired, _ = self._pause(trigger, async_side_effects=async_side_effects)
        return fired

    def simulate_physical_event(self, kind, **kw):
        """Offline testing helper simulating mouse/keyboard hook callbacks."""
        k = str(kind).strip().lower()
        flags = int(kw.get("flags", 0))
        if k in ("mouse_move", "mouse"):
            return self.on_low_level_mouse(flags, int(kw.get("x", 0)), int(kw.get("y", 0)), WM_MOUSEMOVE)
        if k in ("click", "mouse_down"):
            return self.on_low_level_mouse(flags, int(kw.get("x", 0)), int(kw.get("y", 0)), WM_LBUTTONDOWN)
        if k == "esc":
            return self.on_low_level_key(flags, VK_ESCAPE, WM_KEYDOWN)
        if k in ("key", "key_down"):
            return self.on_low_level_key(flags, int(kw.get("vk", 0x41)), WM_KEYDOWN)
        raise ValueError("unknown simulated event kind: " + str(kind))

    def _hook_loop(self):
        self._thread_id = int(kernel32.GetCurrentThreadId())
        hmod = kernel32.GetModuleHandleW(None)

        def _mouse_proc(n_code, w_param, l_param):
            try:
                if n_code >= 0 and l_param:
                    info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    self.on_low_level_mouse(
                        int(info.flags), int(info.pt.x), int(info.pt.y), int(w_param),
                        async_side_effects=True,
                    )
            except Exception:
                pass
            return user32.CallNextHookEx(self._mouse_hook, n_code, w_param, l_param)

        def _kbd_proc(n_code, w_param, l_param):
            try:
                if n_code >= 0 and l_param:
                    info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    self.on_low_level_key(
                        int(info.flags), int(info.vkCode), int(w_param),
                        async_side_effects=True,
                    )
            except Exception:
                pass
            return user32.CallNextHookEx(self._kbd_hook, n_code, w_param, l_param)

        self._mouse_proc_ref = HOOKPROC(_mouse_proc)
        self._kbd_proc_ref = HOOKPROC(_kbd_proc)
        try:
            self._mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_proc_ref, hmod, 0)
            self._kbd_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kbd_proc_ref, hmod, 0)
            with self._lock:
                self._hooks_active = bool(self._mouse_hook and self._kbd_hook)
        except Exception:
            with self._lock:
                self._hooks_active = False
        finally:
            self._ready.set()

        if not self._hooks_active:
            self._cleanup_hooks()
            return

        msg = MSG()
        try:
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret == 0 or ret == -1:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._cleanup_hooks()

    def _cleanup_hooks(self):
        try:
            if self._mouse_hook:
                user32.UnhookWindowsHookEx(self._mouse_hook)
        except Exception:
            pass
        try:
            if self._kbd_hook:
                user32.UnhookWindowsHookEx(self._kbd_hook)
        except Exception:
            pass
        self._mouse_hook = None
        self._kbd_hook = None
        with self._lock:
            self._hooks_active = False

    def start(self, enable_hooks=True):
        """Start hook thread if enabled. Fail-open if hooks cannot be installed."""
        if not enable_hooks:
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._hooks_active
            self._ready.clear()
            self._thread = threading.Thread(target=self._hook_loop, name="takeover-guard-hooks", daemon=True)
            self._thread.start()
        self._ready.wait(timeout=2.0)
        return self.hooks_active()

    def stop(self, timeout=1.5):
        """Signal WM_QUIT to hook message loop and join thread."""
        tid = self._thread_id
        t = self._thread
        if tid:
            try:
                user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        self._thread = None
        self._thread_id = 0
        self._cleanup_hooks()


_default_guard = TakeoverGuard()


def get_default_guard():
    return _default_guard
