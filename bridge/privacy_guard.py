#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Privacy window blacklist and screenshot redaction for 8799 UIA HTTP bridge.

Uses stdlib + ctypes (+ PIL for image redaction). Supports hot-reloading
privacy_policy.json whenever its mtime changes, falling back to the built-in
default policy if the file is missing or unreadable.
"""
import ctypes
import json
import os
import threading
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_POLICY_PATH = os.path.join(HERE, "privacy_policy.json")

DEFAULT_POLICY = {
    "enabled": True,
    "redact_password_fields": True,
    "excluded_processes": [
        "keepass.exe",
        "keepassxc.exe",
        "1password.exe",
        "bitwarden.exe",
        "enpass.exe",
        "credentialuibroker.exe",
        "consent.exe",
    ],
    "excluded_title_keywords": [
        "1Password",
        "Bitwarden",
        "KeePass",
        "Windows 安全中心",
        "支付宝 - 付款",
        "网银支付",
    ],
    "exempt_processes": [
        "orca.exe",
        "windowsterminal.exe",
        "powershell.exe",
        "pwsh.exe",
        "cmd.exe",
        "code.exe",
    ],
}

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    dwmapi = ctypes.windll.dwmapi
except Exception:
    dwmapi = None

try:
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
except Exception:
    pass


def _copy_default_policy():
    return {
        "enabled": bool(DEFAULT_POLICY["enabled"]),
        "redact_password_fields": bool(DEFAULT_POLICY["redact_password_fields"]),
        "excluded_processes": list(DEFAULT_POLICY["excluded_processes"]),
        "excluded_title_keywords": list(DEFAULT_POLICY["excluded_title_keywords"]),
        "exempt_processes": list(DEFAULT_POLICY["exempt_processes"]),
    }


def _normalize_policy(raw):
    if not isinstance(raw, dict):
        return _copy_default_policy()
    return {
        "enabled": bool(raw.get("enabled", True)),
        "redact_password_fields": bool(raw.get("redact_password_fields", True)),
        "excluded_processes": [str(x).strip().lower() for x in (raw.get("excluded_processes") or []) if str(x).strip()],
        "excluded_title_keywords": [str(x).strip() for x in (raw.get("excluded_title_keywords") or []) if str(x).strip()],
        "exempt_processes": [str(x).strip().lower() for x in (raw.get("exempt_processes") or []) if str(x).strip()],
    }


def _get_process_name(pid):
    if not pid:
        return ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return ""
    try:
        buf_len = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(buf_len)):
            return os.path.basename(buf.value).strip().lower()
    except Exception:
        pass
    finally:
        try:
            kernel32.CloseHandle(h)
        except Exception:
            pass
    return ""


def _is_window_cloaked(hwnd):
    if dwmapi is None or not hwnd:
        return False
    try:
        cloaked = wintypes.DWORD(0)
        hr = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(int(hwnd)), DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        return hr == 0 and bool(cloaked.value)
    except Exception:
        return False


def _get_window_rect(hwnd):
    r = wintypes.RECT()
    if dwmapi is not None:
        try:
            hr = dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(int(hwnd)), DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)
            )
            if hr == 0:
                return [int(r.left), int(r.top), int(r.right), int(r.bottom)]
        except Exception:
            pass
    try:
        if user32.GetWindowRect(wintypes.HWND(int(hwnd)), ctypes.byref(r)):
            return [int(r.left), int(r.top), int(r.right), int(r.bottom)]
    except Exception:
        pass
    return [0, 0, 0, 0]


def get_window_info(hwnd):
    """Query Win32 metadata for a single HWND."""
    h = int(hwnd or 0)
    if not h:
        return {"hwnd": 0, "title": "", "pid": 0, "process": "", "rect": [0, 0, 0, 0],
                "visible": False, "cloaked": False}
    try:
        visible = bool(user32.IsWindowVisible(wintypes.HWND(h)))
    except Exception:
        visible = False
    title = ""
    try:
        n = int(user32.GetWindowTextLengthW(wintypes.HWND(h)))
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(wintypes.HWND(h), buf, n + 1)
            title = buf.value
    except Exception:
        title = ""
    pid = wintypes.DWORD(0)
    try:
        user32.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
    except Exception:
        pass
    proc = _get_process_name(int(pid.value))
    cloaked = _is_window_cloaked(h)
    rect = _get_window_rect(h)
    return {
        "hwnd": h,
        "title": title,
        "pid": int(pid.value),
        "process": proc,
        "rect": rect,
        "visible": visible,
        "cloaked": cloaked,
    }


def enum_visible_windows():
    """Return list of window info dicts for all visible non-cloaked top-level windows."""
    out = []
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lp):
        try:
            h = int(hwnd) if not isinstance(hwnd, int) else hwnd
            if not user32.IsWindowVisible(wintypes.HWND(h)):
                return True
            if _is_window_cloaked(h):
                return True
            info = get_window_info(h)
            l, t, r, b = info["rect"]
            if r > l and b > t:
                out.append(info)
        except Exception:
            pass
        return True

    proc = EnumProc(cb)
    try:
        user32.EnumWindows(proc, 0)
    except Exception:
        pass
    return out


class PrivacyGuard:
    def __init__(self, policy_path=DEFAULT_POLICY_PATH):
        self.policy_path = policy_path
        self._lock = threading.Lock()
        self._mtime_ns = None
        self._policy = _copy_default_policy()
        self._blocked_total = 0
        self._redacted_total = 0
        self.reload(force=True)

    def reload(self, force=False):
        with self._lock:
            try:
                st = os.stat(self.policy_path)
                mtime_ns = getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))
                if not force and self._mtime_ns == mtime_ns:
                    return self._policy
                with open(self.policy_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._policy = _normalize_policy(data)
                self._mtime_ns = mtime_ns
            except FileNotFoundError:
                self._policy = _copy_default_policy()
                self._mtime_ns = None
            except Exception:
                if force or self._policy is None:
                    self._policy = _copy_default_policy()
            return self._policy

    def get_policy(self):
        return self.reload(force=False)

    def status(self):
        pol = self.get_policy()
        with self._lock:
            return {
                "enabled": bool(pol["enabled"]),
                "excluded_processes": len(pol["excluded_processes"]),
                "excluded_titles": len(pol["excluded_title_keywords"]),
                "blocked_total": self._blocked_total,
                "redacted_total": self._redacted_total,
            }

    def match_window_info(self, info):
        """Return exclusion reason string if window info matches policy, else None."""
        pol = self.get_policy()
        if not pol["enabled"] or not info:
            return None
        proc = str(info.get("process") or "").strip().lower()
        title = str(info.get("title") or "")
        if proc and proc in pol["excluded_processes"]:
            return "excluded_process:" + proc
        if proc and proc in pol["exempt_processes"]:
            return None
        title_low = title.lower()
        for kw in pol["excluded_title_keywords"]:
            if kw.lower() in title_low:
                return "excluded_title:" + kw
        return None

    def inspect_hwnd(self, hwnd, info=None):
        """Return (excluded_bool, reason_or_none, info_dict) without mutating counters."""
        h = int(hwnd or 0)
        if not h:
            return False, None, {"hwnd": 0, "title": "", "pid": 0, "process": "", "rect": [0, 0, 0, 0]}
        wi = info if info is not None else get_window_info(h)
        reason = self.match_window_info(wi)
        return (reason is not None), reason, wi

    def check_hwnd(self, hwnd, info=None, count=True):
        """Return privacy_excluded error dict if blocked, else None."""
        excluded, reason, wi = self.inspect_hwnd(hwnd, info=info)
        if not excluded:
            return None
        if count:
            with self._lock:
                self._blocked_total += 1
        return {
            "ok": False,
            "error": "privacy_excluded",
            "reason": reason,
            "process": wi.get("process", ""),
            "title": wi.get("title", ""),
            "hwnd": int(hwnd),
        }

    def list_excluded_windows(self, windows=None):
        pol = self.get_policy()
        if not pol["enabled"]:
            return []
        wins = windows if windows is not None else enum_visible_windows()
        out = []
        for wi in wins:
            if not wi.get("visible", True) or wi.get("cloaked", False):
                continue
            reason = self.match_window_info(wi)
            if reason:
                item = dict(wi)
                item["reason"] = reason
                out.append(item)
        return out

    def redact_image(self, img, origin_x=0, origin_y=0, windows=None):
        """Black-out visible excluded windows intersecting img.

        Returns (img, count, regions).
        """
        from PIL import ImageDraw, ImageFont
        excluded = self.list_excluded_windows(windows=windows)
        if not excluded:
            return img, 0, []
        ox, oy = int(origin_x), int(origin_y)
        iw, ih = img.size
        cap_l, cap_t, cap_r, cap_b = ox, oy, ox + iw, oy + ih
        regions = []
        draw = ImageDraw.Draw(img)
        font = None
        for path in (r"C:\Windows\Fonts\consola.ttf", r"C:\Windows\Fonts\arial.ttf"):
            try:
                font = ImageFont.truetype(path, 14)
                break
            except Exception:
                continue
        if font is None:
            font = ImageFont.load_default()

        for wi in excluded:
            rect = wi.get("rect") or [0, 0, 0, 0]
            if len(rect) != 4:
                continue
            l, t, r, b = (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
            il = max(l, cap_l)
            it = max(t, cap_t)
            ir = min(r, cap_r)
            ib = min(b, cap_b)
            if ir <= il or ib <= it:
                continue
            x0, y0, x1, y1 = il - ox, it - oy, ir - ox, ib - oy
            draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=(16, 18, 24))
            label = "[PRIVACY REDACTED]"
            try:
                bbox = draw.textbbox((0, 0), label, font=font)
                tw = bbox[2] - bbox[0]
                th = bbox[3] - bbox[1]
                if (x1 - x0) >= tw + 8 and (y1 - y0) >= th + 8:
                    tx = x0 + ((x1 - x0) - tw) // 2 - bbox[0]
                    ty = y0 + ((y1 - y0) - th) // 2 - bbox[1]
                    draw.text((tx, ty), label, font=font, fill=(210, 215, 225))
            except Exception:
                pass
            regions.append({
                "hwnd": int(wi.get("hwnd") or 0),
                "process": wi.get("process", ""),
                "reason": wi.get("reason", ""),
                "rect": [il, it, ir, ib],
            })

        if regions:
            with self._lock:
                self._redacted_total += len(regions)
        return img, len(regions), regions


_default_guard = PrivacyGuard()


def get_default_guard():
    return _default_guard
