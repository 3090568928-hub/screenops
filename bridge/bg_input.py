#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P0 background input & brief_focus helpers for 8799 UIA HTTP bridge.

Pure Python stdlib + ctypes (+ local privacy_guard module).
Strictly avoids SetKeyboardState, main-process MSAA/oleacc, and keybd_event(0x12).
"""
import ctypes
import os
import sys
import time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import privacy_guard  # noqa: E402

GA_ROOT = 2

QUNS_BUSY = 2
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4
FULLSCREEN_BLOCKED_QUNS = (
    QUNS_BUSY,
    QUNS_RUNNING_D3D_FULL_SCREEN,
    QUNS_PRESENTATION_MODE,
)

WM_NULL = 0x0000
SMTO_BLOCK = 0x0001
SMTO_ABORTIFHUNG = 0x0002
PROBE_TIMEOUT_MS = 80

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
SW_RESTORE = 9

ERROR_ACCESS_DENIED = 5
PROCESS_QUERY_INFORMATION = 0x0400

CWP_SKIPINVISIBLE = 0x0001
CWP_SKIPDISABLED = 0x0002
CWP_SKIPTRANSPARENT = 0x0004
CWP_FLAGS = CWP_SKIPINVISIBLE | CWP_SKIPDISABLED | CWP_SKIPTRANSPARENT

GWL_STYLE = -16
BS_TYPEMASK = 0x0000000F
BS_GROUPBOX = 0x00000007
MAX_LEAF_DEPTH = 32

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102

WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010

PROXY_STACK_PROCESSES = frozenset({
    "sing-box.exe",
    "proxybridge.exe",
    "v2rayn.exe",
    "perappproxy.exe",
})
PROXY_STACK_PREFIXES = ("perappproxy",)

MODIFIER_NAMES = frozenset({
    "ctrl", "control", "lctrl", "rctrl",
    "alt", "menu", "lalt", "ralt",
    "shift", "lshift", "rshift",
    "win", "lwin", "rwin", "meta", "super", "cmd",
})

VK = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "space": 0x20,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdn": 0x22,
    "ctrl": 0x11, "control": 0x11, "lctrl": 0xA2, "rctrl": 0xA3,
    "alt": 0x12, "menu": 0x12, "lalt": 0xA4, "ralt": 0xA5,
    "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1,
    "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C,
    "insert": 0x2D, "ins": 0x2D, "capslock": 0x14, "printscreen": 0x2C,
}
for _i in range(1, 13):
    VK["f%d" % _i] = 0x6F + _i

ULONG_PTR = ctypes.c_size_t


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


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


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)


def _configure_winapi():
    try:
        shell32.SHQueryUserNotificationState.argtypes = [ctypes.POINTER(ctypes.c_int)]
        shell32.SHQueryUserNotificationState.restype = ctypes.c_long

        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            wintypes.UINT, wintypes.UINT, ctypes.POINTER(ULONG_PTR),
        ]
        user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [
            wintypes.DWORD, wintypes.DWORD, wintypes.BOOL,
        ]
        user32.AttachThreadInput.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        user32.SetCursorPos.restype = wintypes.BOOL
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = wintypes.LONG
        user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
        user32.ScreenToClient.restype = wintypes.BOOL
        user32.ChildWindowFromPointEx.argtypes = [wintypes.HWND, POINT, wintypes.UINT]
        user32.ChildWindowFromPointEx.restype = wintypes.HWND
        user32.RealChildWindowFromPoint.argtypes = [wintypes.HWND, POINT]
        user32.RealChildWindowFromPoint.restype = wintypes.HWND
        user32.PostMessageW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        ]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        user32.MapVirtualKeyW.restype = wintypes.UINT

        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.GetLastError.argtypes = []
        kernel32.GetLastError.restype = wintypes.DWORD
    except Exception:
        pass


_configure_winapi()


def _get_last_error():
    err = ctypes.get_last_error()
    if err:
        return int(err)
    try:
        return int(kernel32.GetLastError())
    except Exception:
        return 0


def _vk(name):
    n = str(name).strip().lower()
    if n in VK:
        return VK[n]
    if len(n) == 1:
        return ord(n.upper())
    raise ValueError("unknown key: " + str(name))


def _emit_event(on_event, ev_type, run_id=None, data=None):
    if on_event is not None:
        try:
            on_event(ev_type, run_id=run_id, data=data if isinstance(data, dict) else {})
        except Exception:
            pass


def get_cursor_pos():
    pt = POINT()
    try:
        if user32.GetCursorPos(ctypes.byref(pt)):
            return (int(pt.x), int(pt.y))
    except Exception:
        pass
    return None


def get_window_class(hwnd):
    h = int(hwnd or 0)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        n = int(user32.GetClassNameW(h, buf, 256))
        if n > 0:
            return buf.value
    except Exception:
        pass
    return ""


def query_user_notification_state():
    """Return (hr, state_int) from SHQueryUserNotificationState."""
    state = ctypes.c_int(0)
    try:
        hr = int(shell32.SHQueryUserNotificationState(ctypes.byref(state)))
        return hr, int(state.value)
    except Exception:
        return -1, 0


def check_fullscreen_gate(force_fullscreen=False):
    """Block brief_focus during busy/D3D fullscreen/presentation mode."""
    if force_fullscreen:
        return None
    hr, state = query_user_notification_state()
    if hr == 0 and state in FULLSCREEN_BLOCKED_QUNS:
        return {"ok": False, "error": "fullscreen_blocked", "quns": int(state)}
    return None


def resolve_root_hwnd(hwnd):
    """Resolve top-level root HWND via GA_ROOT, falling back to input hwnd if 0."""
    h = int(hwnd or 0)
    if not h:
        return 0
    try:
        root_h = int(user32.GetAncestor(h, GA_ROOT) or 0)
        if root_h:
            return root_h
    except Exception:
        pass
    return h


def check_proxy_stack_info(info):
    """Hard-reject proxy stack windows regardless of privacy exemptions."""
    if not isinstance(info, dict):
        return None
    proc = str(info.get("process") or "").strip().lower()
    title = str(info.get("title") or "")
    hwnd = int(info.get("hwnd") or 0)

    reason = None
    if proc and proc in PROXY_STACK_PROCESSES:
        reason = "proxy_process:" + proc
    elif proc and any(proc.startswith(prefix) for prefix in PROXY_STACK_PREFIXES):
        reason = "proxy_process_prefix:" + proc
    elif "perappproxy" in title.lower():
        reason = "proxy_title:PerAppProxy"

    if reason is not None:
        return {
            "ok": False,
            "error": "proxy_stack_protected",
            "reason": reason,
            "process": proc,
            "title": title,
            "hwnd": hwnd,
        }
    return None


def check_target_security(hwnd, privacy=None, on_event=None, run_id=None):
    """Resolve GA_ROOT and enforce privacy blacklist + proxy stack protection."""
    root_hwnd = resolve_root_hwnd(hwnd)
    if not root_hwnd:
        return 0, {"hwnd": 0, "title": "", "pid": 0, "process": "", "rect": [0, 0, 0, 0]}, None

    info = privacy_guard.get_window_info(root_hwnd)
    if not isinstance(info, dict):
        info = {"hwnd": root_hwnd, "title": "", "pid": 0, "process": "", "rect": [0, 0, 0, 0]}
    elif not info.get("hwnd"):
        info = dict(info)
        info["hwnd"] = root_hwnd

    pg = privacy if privacy is not None else privacy_guard.get_default_guard()
    p_err = pg.check_hwnd(root_hwnd, info=info, count=True)
    if p_err is not None:
        _emit_event(on_event, "privacy_blocked", run_id=run_id, data=p_err)
        return root_hwnd, info, p_err

    proxy_err = check_proxy_stack_info(info)
    if proxy_err is not None:
        _emit_event(on_event, "proxy_stack_blocked", run_id=run_id, data=proxy_err)
        return root_hwnd, info, proxy_err

    return root_hwnd, info, None


def probe_window_alive(hwnd, timeout_ms=PROBE_TIMEOUT_MS):
    """Send WM_NULL with SMTO_ABORTIFHUNG | SMTO_BLOCK (default 80ms)."""
    h = int(hwnd or 0)
    if not h:
        return True
    try:
        t_ms = max(1, int(timeout_ms if timeout_ms is not None else PROBE_TIMEOUT_MS))
    except Exception:
        t_ms = PROBE_TIMEOUT_MS
    res = ULONG_PTR(0)
    try:
        ret = user32.SendMessageTimeoutW(
            h, WM_NULL, 0, 0, SMTO_ABORTIFHUNG | SMTO_BLOCK, t_ms, ctypes.byref(res)
        )
        return bool(ret)
    except Exception:
        return False


def send_zero_mouse_move():
    """Inject a 0-delta mouse move via SendInput (LLMHF_INJECTED filtered by takeover_guard)."""
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.u.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=0)
    return int(user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) or 0)


def _is_target_elevated(pid):
    p = int(pid or 0)
    if p <= 0:
        return False
    ctypes.set_last_error(0)
    try:
        h_proc = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, p)
    except Exception:
        return False
    if not h_proc:
        return _get_last_error() == ERROR_ACCESS_DENIED
    try:
        kernel32.CloseHandle(h_proc)
    except Exception:
        pass
    return False


def _check_takeover_abort(takeover):
    if takeover is None:
        return None
    stop_set = False
    paused = False
    try:
        stop_ev = getattr(takeover, "stop_event", None)
        stop_set = bool(stop_ev is not None and stop_ev.is_set())
    except Exception:
        stop_set = False
    try:
        is_paused = getattr(takeover, "is_paused", None)
        paused = bool(callable(is_paused) and is_paused())
    except Exception:
        paused = False
    if not stop_set and not paused:
        return None
    reason = ""
    try:
        st = takeover.status()
        if isinstance(st, dict):
            reason = str(st.get("reason") or "")
    except Exception:
        reason = ""
    if reason.startswith("physical_"):
        return "human_takeover:" + reason
    if reason:
        return "takeover_or_stop:" + reason
    return "stop_event_set" if stop_set else "takeover_paused"


def _switch_foreground_attached(target_hwnd, fg_hwnd, target_pid_fallback=0):
    """Switch foreground window using paired AttachThreadInput and zero_move SendInput."""
    target_h = int(target_hwnd or 0)
    fg_h = int(fg_hwnd or 0)

    cur_tid = int(kernel32.GetCurrentThreadId() or 0)
    fg_tid = int(user32.GetWindowThreadProcessId(fg_h, None) or 0) if fg_h else 0
    target_pid = wintypes.DWORD(0)
    target_tid = int(user32.GetWindowThreadProcessId(target_h, ctypes.byref(target_pid)) or 0)

    attached_fg = False
    attached_target = False
    set_ok = False
    set_err = 0

    try:
        if fg_tid != 0 and cur_tid != fg_tid:
            if user32.AttachThreadInput(cur_tid, fg_tid, True):
                attached_fg = True
        if target_tid != 0 and cur_tid != target_tid and target_tid != fg_tid:
            if user32.AttachThreadInput(cur_tid, target_tid, True):
                attached_target = True

        send_zero_mouse_move()
        if user32.IsIconic(target_h):
            user32.ShowWindow(target_h, SW_RESTORE)

        ctypes.set_last_error(0)
        set_ok = bool(user32.SetForegroundWindow(target_h))
        if not set_ok:
            set_err = _get_last_error()
    finally:
        if attached_target:
            try:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            except Exception:
                pass
        if attached_fg:
            try:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
            except Exception:
                pass

    fg_after = int(user32.GetForegroundWindow() or 0)
    fg_after_root = resolve_root_hwnd(fg_after) if fg_after else 0
    switched = (fg_after == target_h) or (fg_after_root == target_h)
    pid = int(target_pid.value) or int(target_pid_fallback or 0)

    if not set_ok or not switched:
        if set_err == ERROR_ACCESS_DENIED or _is_target_elevated(pid):
            return {
                "ok": False,
                "error": "elevated",
                "hwnd": target_h,
                "foreground": fg_after,
            }
        return {
            "ok": False,
            "error": "set_foreground_failed",
            "hwnd": target_h,
            "foreground": fg_after,
            "winerr": set_err,
        }

    return {"ok": True, "hwnd": target_h, "foreground": fg_after}


def brief_focus(
    hwnd,
    restore_focus=False,
    force_fullscreen=False,
    action_fn=None,
    takeover=None,
    privacy=None,
    on_event=None,
    run_id=None,
    probe_timeout_ms=PROBE_TIMEOUT_MS,
    settle_ms=0,
):
    """Focus a target top-level window safely with fullscreen, security, hung, and UIPI guards."""
    req_h = int(hwnd or 0)
    if not req_h:
        return {"ok": False, "error": "need_hwnd"}

    fs_err = check_fullscreen_gate(force_fullscreen=bool(force_fullscreen))
    if fs_err is not None:
        return fs_err

    root_hwnd, info, sec_err = check_target_security(
        req_h, privacy=privacy, on_event=on_event, run_id=run_id
    )
    if sec_err is not None:
        return sec_err

    do_restore = bool(restore_focus)
    orig_fg = int(user32.GetForegroundWindow() or 0)
    orig_cursor = get_cursor_pos() if do_restore else None

    if probe_timeout_ms is None:
        t_probe = PROBE_TIMEOUT_MS
    else:
        try:
            t_probe = max(1, int(probe_timeout_ms))
        except Exception:
            t_probe = PROBE_TIMEOUT_MS

    if orig_fg and not probe_window_alive(orig_fg, timeout_ms=t_probe):
        return {
            "ok": False,
            "error": "window_hung",
            "which": "foreground",
            "hwnd": orig_fg,
            "target_hwnd": root_hwnd,
        }
    if not probe_window_alive(root_hwnd, timeout_ms=t_probe):
        return {
            "ok": False,
            "error": "window_hung",
            "which": "target",
            "hwnd": root_hwnd,
        }

    sw = _switch_foreground_attached(
        root_hwnd, orig_fg, target_pid_fallback=int(info.get("pid") or 0)
    )
    if not sw.get("ok"):
        return sw

    fg_during = int(sw.get("foreground") or 0)
    action_result = None
    has_action = action_fn is not None
    focus_restored = False
    cursor_restored = False
    restore_skipped_reason = None

    try:
        if has_action:
            action_result = action_fn()
        elif settle_ms and int(settle_ms) > 0:
            ms = max(0, min(int(settle_ms), 10000))
            if takeover is not None and hasattr(takeover, "wait_interruptible"):
                takeover.wait_interruptible(ms)
            else:
                time.sleep(ms / 1000.0)
    finally:
        if do_restore:
            skip_reason = _check_takeover_abort(takeover)
            if skip_reason is not None:
                focus_restored = False
                cursor_restored = False
                restore_skipped_reason = skip_reason
            else:
                if orig_fg == 0:
                    focus_restored = False
                    restore_skipped_reason = "no_previous_foreground"
                elif orig_fg == root_hwnd:
                    focus_restored = True
                elif not probe_window_alive(orig_fg, timeout_ms=t_probe):
                    focus_restored = False
                    restore_skipped_reason = "previous_foreground_hung"
                else:
                    cur_fg_now = int(user32.GetForegroundWindow() or 0)
                    rst = _switch_foreground_attached(orig_fg, cur_fg_now)
                    focus_restored = bool(rst.get("ok"))
                    if not focus_restored:
                        restore_skipped_reason = str(rst.get("error") or "restore_failed")

                skip_cursor = _check_takeover_abort(takeover)
                if skip_cursor is not None:
                    cursor_restored = False
                    if restore_skipped_reason is None:
                        restore_skipped_reason = skip_cursor
                elif orig_cursor is not None:
                    try:
                        user32.SetCursorPos(int(orig_cursor[0]), int(orig_cursor[1]))
                        cursor_restored = True
                    except Exception:
                        cursor_restored = False

    out = {
        "ok": True,
        "hwnd": root_hwnd,
        "requested_hwnd": req_h,
        "foreground": int(user32.GetForegroundWindow() or fg_during),
        "previous_foreground": orig_fg,
        "restore_focus": do_restore,
        "focus_restored": focus_restored,
        "cursor_restored": cursor_restored,
    }
    if restore_skipped_reason is not None:
        out["restore_skipped_reason"] = restore_skipped_reason
    if has_action:
        out["action_result"] = action_result
        if isinstance(action_result, dict) and action_result.get("ok") is False:
            out["ok"] = False
            if action_result.get("error"):
                out["error"] = action_result["error"]
    return out


# ---------------- P0-2: Window classification, leaf traversal & PostMessage ----------------

def classify_window_class(class_name):
    """Classify window class into 'chromium', 'uwp_directui', or 'win32'."""
    cls_low = str(class_name or "").strip().lower()
    if not cls_low:
        return "win32"

    if (
        cls_low.startswith("chrome_widgetwin_")
        or cls_low.startswith("chrome_renderwidgethost")
        or cls_low == "mozillawindowclass"
        or (cls_low.startswith("mozilla") and "windowclass" in cls_low)
        or cls_low in ("cefbrowserwindow", "electron_widgetwin_1")
    ):
        return "chromium"

    if (
        cls_low in (
            "applicationframewindow",
            "windows.ui.core.corewindow",
            "directuihwnd",
            "windows.ui.composition.desktopwindowcontentsite",
            "xaml_windowedpopupclass",
            "winuidesktopwin32windowclass",
            "desktopwindowxamlsource",
        )
        or cls_low.startswith("windows.ui.")
        or "directui" in cls_low
    ):
        return "uwp_directui"

    return "win32"


def is_groupbox(hwnd):
    """Return True if hwnd is a Win32 Button with BS_GROUPBOX (0x07) style."""
    h = int(hwnd or 0)
    if not h:
        return False
    if get_window_class(h).lower() != "button":
        return False
    try:
        style = int(user32.GetWindowLongW(h, GWL_STYLE) or 0)
    except Exception:
        return False
    return (style & BS_TYPEMASK) == BS_GROUPBOX


def find_leaf_window(root_hwnd, screen_x, screen_y, max_depth=MAX_LEAF_DEPTH):
    """Drill down from root_hwnd to deepest child at screen (x, y), piercing GroupBoxes."""
    cur = int(root_hwnd or 0)
    sx = int(screen_x)
    sy = int(screen_y)
    if not cur:
        return 0, (sx, sy), 0

    limit = max(1, int(max_depth if max_depth is not None else MAX_LEAF_DEPTH))
    visited = {cur}
    depth = 0

    for _ in range(limit):
        pt = POINT(sx, sy)
        try:
            ok_sc = bool(user32.ScreenToClient(cur, ctypes.byref(pt)))
        except Exception:
            ok_sc = False
        if not ok_sc:
            break

        try:
            nxt = int(user32.ChildWindowFromPointEx(cur, pt, CWP_FLAGS) or 0)
        except Exception:
            nxt = 0
        if nxt in (0, cur):
            break

        if is_groupbox(nxt):
            try:
                real_nxt = int(user32.RealChildWindowFromPoint(cur, pt) or 0)
            except Exception:
                real_nxt = 0
            if real_nxt in (0, cur, nxt):
                break
            nxt = real_nxt

        if nxt in visited:
            break
        visited.add(nxt)
        cur = nxt
        depth += 1

    final_pt = POINT(sx, sy)
    try:
        if user32.ScreenToClient(cur, ctypes.byref(final_pt)):
            return cur, (int(final_pt.x), int(final_pt.y)), depth
    except Exception:
        pass
    return cur, (sx, sy), depth


def is_modifier_chord(chord_str):
    """Return True if chord string includes any modifier key or multi-key chord."""
    parts = [p.strip().lower() for p in str(chord_str or "").split("+") if p.strip()]
    if not parts:
        return False
    if len(parts) > 1:
        return True
    return parts[0] in MODIFIER_NAMES


def make_lparam(x, y):
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def _post_message(hwnd, msg, wparam, lparam, root_hwnd=0):
    target_h = int(hwnd or 0)
    ctypes.set_last_error(0)
    try:
        ok = bool(user32.PostMessageW(target_h, int(msg), int(wparam), int(lparam)))
    except Exception as exc:
        return {
            "ok": False,
            "error": "post_message_failed",
            "detail": repr(exc),
            "hwnd": target_h,
            "root_hwnd": int(root_hwnd or target_h),
            "msg": int(msg),
        }
    if not ok:
        err = _get_last_error()
        if err == ERROR_ACCESS_DENIED:
            return {
                "ok": False,
                "error": "elevated",
                "hwnd": target_h,
                "root_hwnd": int(root_hwnd or target_h),
                "winerr": ERROR_ACCESS_DENIED,
            }
        return {
            "ok": False,
            "error": "post_message_failed",
            "hwnd": target_h,
            "root_hwnd": int(root_hwnd or target_h),
            "msg": int(msg),
            "winerr": err,
        }
    return None


def _run_uia_action_with_event(uia_action_fn, payload, timeout_ms, on_event, run_id, root_hwnd):
    if uia_action_fn is None:
        return {"ok": False, "error": "uia_action_unavailable", "hwnd": root_hwnd}
    res = uia_action_fn(payload, timeout_ms=timeout_ms)
    if isinstance(res, dict) and res.get("error") == "uia_timeout":
        _emit_event(
            on_event,
            "uia_timeout",
            run_id=run_id,
            data={"hwnd": root_hwnd, "timeout_ms": res.get("timeout_ms", timeout_ms)},
        )
    return res


def _maybe_restore_uwp_focus(res, restore_focus, takeover=None, probe_timeout_ms=PROBE_TIMEOUT_MS):
    """Optionally restore prior foreground window when a UWP/DirectUI action stole focus."""
    if not restore_focus or not isinstance(res, dict):
        return res
    if res.get("ok") is not True or res.get("fg_unchanged") is not False:
        return res
    fg_before = int(res.get("fg_before") or 0)
    if fg_before == 0:
        return res

    if probe_timeout_ms is None:
        t_probe = PROBE_TIMEOUT_MS
    else:
        try:
            t_probe = max(1, int(probe_timeout_ms))
        except Exception:
            t_probe = PROBE_TIMEOUT_MS

    skip_reason = _check_takeover_abort(takeover)
    if skip_reason is not None:
        res["focus_restored"] = False
        res["restore_skipped_reason"] = skip_reason
        return res

    if not probe_window_alive(fg_before, timeout_ms=t_probe):
        res["focus_restored"] = False
        res["restore_skipped_reason"] = "previous_foreground_hung"
        return res

    cur_fg_now = int(user32.GetForegroundWindow() or res.get("fg_after") or 0)
    rst = _switch_foreground_attached(fg_before, cur_fg_now)
    focus_restored = bool(rst.get("ok"))
    res["focus_restored"] = focus_restored
    if not focus_restored:
        res["restore_skipped_reason"] = str(rst.get("error") or "restore_failed")
    return res


def bg_click(
    hwnd,
    x=None,
    y=None,
    button="left",
    name=None,
    automation_id=None,
    control_type=None,
    pattern=None,
    fallback_brief_focus=False,
    restore_focus=False,
    force_fullscreen=False,
    timeout_ms=None,
    probe_timeout_ms=PROBE_TIMEOUT_MS,
    click_xy_fn=None,
    uia_action_fn=None,
    takeover=None,
    privacy=None,
    on_event=None,
    run_id=None,
):
    """Route background click across chromium, UWP/DirectUI, and classic Win32 windows."""
    req_h = int(hwnd or 0)
    if not req_h:
        return {"ok": False, "error": "need_hwnd"}

    root_hwnd, _info, sec_err = check_target_security(
        req_h, privacy=privacy, on_event=on_event, run_id=run_id
    )
    if sec_err is not None:
        return sec_err

    root_cls = get_window_class(root_hwnd)
    kind = classify_window_class(root_cls)

    def _chromium_reply(cls_name, leaf_h=0):
        if fallback_brief_focus:
            if x is None or y is None:
                return {"ok": False, "error": "need_coords", "window_class": cls_name}
            if click_xy_fn is None:
                return {"ok": False, "error": "click_xy_unavailable", "window_class": cls_name}
            ix, iy = int(x), int(y)
            bf = brief_focus(
                root_hwnd,
                restore_focus=bool(restore_focus),
                force_fullscreen=bool(force_fullscreen),
                action_fn=lambda: click_xy_fn(ix, iy, button),
                takeover=takeover,
                privacy=privacy,
                on_event=on_event,
                run_id=run_id,
                probe_timeout_ms=probe_timeout_ms,
            )
            if isinstance(bf, dict):
                bf.setdefault("window_class", cls_name)
                bf.setdefault("route_kind", "chromium_fallback")
            return bf
        out = {
            "ok": False,
            "error": "needs_focus",
            "window_class": cls_name,
            "reason": "chromium_requires_focus",
            "hwnd": root_hwnd,
        }
        if leaf_h:
            out["leaf_hwnd"] = leaf_h
        return out

    def _uwp_reply(cls_name, leaf_h=0):
        has_coords = (x is not None and y is not None)
        has_selector = bool(name or automation_id or control_type)
        if not has_coords and not has_selector:
            return {"ok": False, "error": "need_coords_or_selector", "window_class": cls_name}
        payload = {
            "hwnd": root_hwnd,
            "action": "click",
            "pattern": pattern,
        }
        if has_coords:
            payload["x"] = int(x)
            payload["y"] = int(y)
        if name is not None:
            payload["name"] = str(name)
        if automation_id is not None:
            payload["automation_id"] = str(automation_id)
        if control_type is not None:
            payload["control_type"] = str(control_type)
        res = _run_uia_action_with_event(
            uia_action_fn, payload, timeout_ms, on_event, run_id, root_hwnd
        )
        if isinstance(res, dict):
            res.setdefault("window_class", cls_name)
            res.setdefault("route_kind", "uwp_directui")
            if leaf_h:
                res.setdefault("leaf_hwnd", leaf_h)
            res = _maybe_restore_uwp_focus(
                res,
                restore_focus=bool(restore_focus),
                takeover=takeover,
                probe_timeout_ms=probe_timeout_ms,
            )
        return res

    if kind == "chromium":
        return _chromium_reply(root_cls)
    if kind == "uwp_directui":
        return _uwp_reply(root_cls)

    if x is None or y is None:
        return {"ok": False, "error": "need_coords"}
    ix, iy = int(x), int(y)

    leaf_hwnd, (cx, cy), depth = find_leaf_window(root_hwnd, ix, iy)
    leaf_cls = get_window_class(leaf_hwnd) if leaf_hwnd else ""
    leaf_kind = classify_window_class(leaf_cls)
    if leaf_kind == "chromium":
        return _chromium_reply(leaf_cls, leaf_h=leaf_hwnd)
    if leaf_kind == "uwp_directui":
        return _uwp_reply(leaf_cls, leaf_h=leaf_hwnd)

    btn = str(button or "left").strip().lower()
    lp = make_lparam(cx, cy)
    if btn in ("right", "r"):
        seq = ((WM_RBUTTONDOWN, MK_RBUTTON), (WM_RBUTTONUP, 0))
    elif btn in ("middle", "m"):
        seq = ((WM_MBUTTONDOWN, MK_MBUTTON), (WM_MBUTTONUP, 0))
    elif btn in ("double", "dbl", "d"):
        seq = (
            (WM_LBUTTONDOWN, MK_LBUTTON),
            (WM_LBUTTONUP, 0),
            (WM_LBUTTONDBLCLK, MK_LBUTTON),
            (WM_LBUTTONUP, 0),
        )
    else:
        seq = ((WM_LBUTTONDOWN, MK_LBUTTON), (WM_LBUTTONUP, 0))

    posted = 0
    for msg, wp in seq:
        err = _post_message(leaf_hwnd, msg, wp, lp, root_hwnd=root_hwnd)
        if err is not None:
            return err
        posted += 1

    return {
        "ok": True,
        "hwnd": root_hwnd,
        "leaf_hwnd": leaf_hwnd,
        "window_class": leaf_cls or root_cls,
        "route_kind": "win32_post_message",
        "client_pos": [cx, cy],
        "depth": depth,
        "button": button,
        "posted": posted,
    }


def bg_keys(
    hwnd,
    text=None,
    value=None,
    chord=None,
    chords=None,
    key=None,
    x=None,
    y=None,
    name=None,
    automation_id=None,
    control_type=None,
    fallback_brief_focus=False,
    restore_focus=False,
    force_fullscreen=False,
    timeout_ms=None,
    probe_timeout_ms=PROBE_TIMEOUT_MS,
    send_chord_fn=None,
    send_text_fn=None,
    uia_action_fn=None,
    takeover=None,
    privacy=None,
    on_event=None,
    run_id=None,
):
    """Route background text/key input with strict modifier-chord and window-class guards."""
    req_h = int(hwnd or 0)
    if not req_h:
        return {"ok": False, "error": "need_hwnd"}

    root_hwnd, _info, sec_err = check_target_security(
        req_h, privacy=privacy, on_event=on_event, run_id=run_id
    )
    if sec_err is not None:
        return sec_err

    if text is None and value is not None:
        text = value

    chord_list = []
    if chord is not None and str(chord).strip():
        chord_list.append(str(chord).strip())
    if key is not None and str(key).strip():
        chord_list.append(str(key).strip())
    if isinstance(chords, list):
        for c in chords:
            if c is not None and str(c).strip():
                chord_list.append(str(c).strip())

    if not chord_list and text is None:
        return {"ok": False, "error": "need_chord_or_text"}

    root_cls = get_window_class(root_hwnd)
    kind = classify_window_class(root_cls)

    def _run_focus_fallback(route_kind, cls_name, reason):
        if send_chord_fn is None and chord_list:
            return {"ok": False, "error": "send_chord_unavailable", "window_class": cls_name}
        if send_text_fn is None and text is not None:
            return {"ok": False, "error": "send_text_unavailable", "window_class": cls_name}

        def _do():
            sent = 0
            units = 0
            for c in chord_list:
                sent += int(send_chord_fn(c) or 0)
            if text is not None:
                units = int(send_text_fn(str(text)) or 0)
            return {"ok": True, "sent": sent, "units": units}

        bf = brief_focus(
            root_hwnd,
            restore_focus=bool(restore_focus),
            force_fullscreen=bool(force_fullscreen),
            action_fn=_do,
            takeover=takeover,
            privacy=privacy,
            on_event=on_event,
            run_id=run_id,
            probe_timeout_ms=probe_timeout_ms,
        )
        if isinstance(bf, dict):
            bf.setdefault("window_class", cls_name)
            bf.setdefault("route_kind", route_kind)
            bf.setdefault("fallback_reason", reason)
        return bf

    has_modifier = any(is_modifier_chord(c) for c in chord_list)
    if has_modifier:
        if fallback_brief_focus:
            return _run_focus_fallback(
                "modifier_chord_fallback", root_cls, "modifier_chord_requires_focus"
            )
        return {
            "ok": False,
            "error": "needs_focus",
            "reason": "modifier_chord_requires_focus",
            "hwnd": root_hwnd,
            "window_class": root_cls,
        }

    if kind == "chromium":
        if fallback_brief_focus:
            return _run_focus_fallback(
                "chromium_fallback", root_cls, "chromium_requires_focus"
            )
        return {
            "ok": False,
            "error": "needs_focus",
            "window_class": root_cls,
            "reason": "chromium_requires_focus",
            "hwnd": root_hwnd,
        }

    def _uwp_keys_reply(cls_name, leaf_h=0):
        if text is not None and not chord_list:
            payload = {
                "hwnd": root_hwnd,
                "action": "set_value",
                "text": str(text),
                "pattern": "value",
            }
            if x is not None and y is not None:
                payload["x"] = int(x)
                payload["y"] = int(y)
            if name is not None:
                payload["name"] = str(name)
            if automation_id is not None:
                payload["automation_id"] = str(automation_id)
            if control_type is not None:
                payload["control_type"] = str(control_type)
            res = _run_uia_action_with_event(
                uia_action_fn, payload, timeout_ms, on_event, run_id, root_hwnd
            )
            if isinstance(res, dict):
                res.setdefault("window_class", cls_name)
                res.setdefault("route_kind", "uwp_directui")
                if leaf_h:
                    res.setdefault("leaf_hwnd", leaf_h)
                res = _maybe_restore_uwp_focus(
                    res,
                    restore_focus=bool(restore_focus),
                    takeover=takeover,
                    probe_timeout_ms=probe_timeout_ms,
                )
            return res
        if fallback_brief_focus:
            return _run_focus_fallback("uwp_key_fallback", cls_name, "uwp_key_requires_focus")
        out = {
            "ok": False,
            "error": "needs_focus",
            "window_class": cls_name,
            "reason": "uwp_key_requires_focus",
            "hwnd": root_hwnd,
        }
        if leaf_h:
            out["leaf_hwnd"] = leaf_h
        return out

    if kind == "uwp_directui":
        return _uwp_keys_reply(root_cls)

    if x is not None and y is not None:
        target_h, _cpos, depth = find_leaf_window(root_hwnd, int(x), int(y))
    else:
        target_h, depth = req_h, 0

    leaf_cls = get_window_class(target_h) if target_h else ""
    leaf_kind = classify_window_class(leaf_cls)
    if leaf_kind == "chromium":
        if fallback_brief_focus:
            return _run_focus_fallback(
                "chromium_fallback", leaf_cls, "chromium_requires_focus"
            )
        return {
            "ok": False,
            "error": "needs_focus",
            "window_class": leaf_cls,
            "reason": "chromium_requires_focus",
            "hwnd": root_hwnd,
            "leaf_hwnd": target_h,
        }
    if leaf_kind == "uwp_directui":
        return _uwp_keys_reply(leaf_cls, leaf_h=target_h)

    units = 0
    if text is not None:
        raw = str(text).encode("utf-16-le")
        for i in range(0, len(raw), 2):
            code_unit = int.from_bytes(raw[i:i + 2], "little")
            err = _post_message(target_h, WM_CHAR, code_unit, 1, root_hwnd=root_hwnd)
            if err is not None:
                return err
            units += 1

    sent = 0
    for c in chord_list:
        try:
            vk = _vk(c)
        except ValueError as exc:
            return {"ok": False, "error": "unknown_key", "detail": str(exc)}
        try:
            scan = int(user32.MapVirtualKeyW(vk, 0) or 0)
        except Exception:
            scan = 0
        lp_down = 1 | ((scan & 0xFF) << 16)
        lp_up = 1 | ((scan & 0xFF) << 16) | (1 << 30) | (1 << 31)
        err = _post_message(target_h, WM_KEYDOWN, vk, lp_down, root_hwnd=root_hwnd)
        if err is not None:
            return err
        err = _post_message(target_h, WM_KEYUP, vk, lp_up, root_hwnd=root_hwnd)
        if err is not None:
            return err
        sent += 1

    return {
        "ok": True,
        "hwnd": root_hwnd,
        "leaf_hwnd": target_h,
        "window_class": leaf_cls or root_cls,
        "route_kind": "win32_post_message",
        "depth": depth,
        "units": units,
        "sent": sent,
    }
