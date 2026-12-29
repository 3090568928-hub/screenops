#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""UIA HTTP Bridge v3 (ScreenOps)

把本地交互桌面（session 1）的 UIA / OCR / 截图能力封装为鉴权 HTTP 接口。
默认仅允许本机回环地址，可通过 UIA_BRIDGE_ALLOW 与 UIA_BRIDGE_TOKEN 配置。

新增 v3 能力：
  - takeover_guard    : WH_MOUSE_LL / WH_KEYBOARD_LL 物理输入瞬停（过滤注入事件）+ 修饰键释放
  - privacy_guard     : 隐私窗口黑名单（按 mtime 热加载）+ 全屏/区域截图打码
  - uia_job_isolation : /dump 默认运行在带 Windows Job Object 的隔离超时子进程并脱敏密码控件
  - voice control     : 绕过 LOCK 的 /stop, /state, /events, /resume 低延迟控制与事件流
"""
import base64
import collections
import ctypes
import hmac
import inspect
import io
import json
import os
import secrets
import sys
import threading
import time
import traceback
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import server as uia  # noqa: E402
import privacy_guard  # noqa: E402
import takeover_guard  # noqa: E402
import uia_helper  # noqa: E402

BIND_HOST = (os.environ.get("UIA_BRIDGE_HOST") or "127.0.0.1").strip() or "127.0.0.1"
PORT = int(os.environ.get("UIA_BRIDGE_PORT", "8799"))
ALLOWED = {x.strip() for x in os.environ.get(
    "UIA_BRIDGE_ALLOW", "127.0.0.1,::1").split(",") if x.strip()}
_ENV_TOKEN = (os.environ.get("UIA_BRIDGE_TOKEN") or os.environ.get("BRIDGE_TOKEN") or "").strip()
TOKEN_FILE = os.environ.get("SCREENOPS_TOKEN_FILE") or os.path.join(HERE, ".screenops_token")
if _ENV_TOKEN:
    TOKEN = _ENV_TOKEN
elif os.path.exists(TOKEN_FILE):
    with open(TOKEN_FILE, "r", encoding="utf-8") as _f:
        TOKEN = _f.read().strip()
    if not TOKEN:
        raise SystemExit(f"FATAL: empty bridge token file {TOKEN_FILE!r}; refusing to start unauthenticated bridge.")
else:
    TOKEN = secrets.token_hex(20)
    with open(TOKEN_FILE, "w", encoding="utf-8") as _f:
        _f.write(TOKEN)
LOG = os.path.join(HERE, "bridge.log")
LOCK = threading.Lock()
EVENT_LOCK = threading.Lock()
STATE_LOCK = threading.Lock()

EVENTS = collections.deque(maxlen=200)
EVENT_SEQ = 0
_ACTIVE = {"busy": False, "active_run_id": None, "active_op": None}

FEATURES = [
    "batch",
    "shot_grid",
    "drag_xy",
    "takeover_stop",
    "privacy_guard",
    "uia_job_isolation",
    "voice_state_events",
]

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


def log(msg):
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 2 * 1024 * 1024:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def _record_event(ev_type, run_id=None, data=None):
    global EVENT_SEQ
    with EVENT_LOCK:
        EVENT_SEQ += 1
        seq = EVENT_SEQ
        ev = {
            "seq": seq,
            "ts": round(time.time(), 3),
            "type": str(ev_type),
            "run_id": run_id,
            "data": data if isinstance(data, dict) else {},
        }
        EVENTS.append(ev)
        return ev


def get_events(since=0, limit=100):
    try:
        s = int(since or 0)
    except Exception:
        s = 0
    try:
        lim = max(1, min(200, int(limit if limit is not None else 100)))
    except Exception:
        lim = 100
    with EVENT_LOCK:
        last_seq = EVENT_SEQ
        matched = [e for e in EVENTS if e["seq"] > s]
    if len(matched) > lim:
        matched = matched[:lim]
    return {"ok": True, "events": matched, "last_seq": last_seq, "count": len(matched)}


def _set_active(busy, run_id=None, op=None):
    with STATE_LOCK:
        _ACTIVE["busy"] = bool(busy)
        _ACTIVE["active_run_id"] = run_id if busy else None
        _ACTIVE["active_op"] = op if busy else None


def _get_active():
    with STATE_LOCK:
        return dict(_ACTIVE)


def _current_run_id():
    with STATE_LOCK:
        return _ACTIVE.get("active_run_id")


def _get_event_seq():
    with EVENT_LOCK:
        return EVENT_SEQ


TAKEOVER = takeover_guard.TakeoverGuard(on_event=_record_event)
PRIVACY = privacy_guard.PrivacyGuard()


def _check_privacy_hwnd(hwnd, run_id=None):
    h = int(hwnd or 0)
    if not h:
        return None
    err = PRIVACY.check_hwnd(h, count=True)
    if err is not None:
        _record_event("privacy_blocked", run_id=run_id or _current_run_id(), data=err)
    return err


def _aborted_reason_from_takeover(tk_status):
    rsn = str((tk_status or {}).get("reason") or "")
    if rsn.startswith("physical_"):
        return "human_takeover"
    return rsn or "api_stop"


def get_state():
    act = _get_active()
    fg = 0
    try:
        fg = int(user32.GetForegroundWindow())
    except Exception:
        fg = 0
    excluded, _reason, wi = PRIVACY.inspect_hwnd(fg)
    return {
        "ok": True,
        "busy": bool(act["busy"]),
        "active_run_id": act["active_run_id"],
        "active_op": act["active_op"],
        "takeover": TAKEOVER.status(),
        "foreground": {
            "hwnd": int(wi.get("hwnd") or fg),
            "title": wi.get("title", ""),
            "pid": int(wi.get("pid") or 0),
            "process": wi.get("process", ""),
            "rect": wi.get("rect", [0, 0, 0, 0]),
            "excluded": bool(excluded),
        },
        "privacy": PRIVACY.status(),
        "event_seq": _get_event_seq(),
    }


def _filter_kwargs(func, args):
    try:
        sig = inspect.signature(func)
        names = set(sig.parameters.keys())
        return {k: v for k, v in (args or {}).items() if k in names}
    except Exception:
        return args or {}


def _uia_call(func, args):
    kw = _filter_kwargs(func, args)
    out = func(**kw)
    if isinstance(out, str):
        try:
            return json.loads(out)
        except Exception:
            return out
    return out


# ---------------- 输入（SendInput 键鼠） ----------------

ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "space": 0x20,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdn": 0x22,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
    "insert": 0x2D, "ins": 0x2D, "capslock": 0x14, "printscreen": 0x2C,
}
for _i in range(1, 13):
    VK["f%d" % _i] = 0x6F + _i


def _vk(name):
    n = str(name).strip().lower()
    if n in VK:
        return VK[n]
    if len(n) == 1:
        return ord(n.upper())
    raise ValueError("unknown key: " + name)


def _key_event(vk, up=False):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP if up else 0,
                          time=0, dwExtraInfo=0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def send_chord(chord):
    parts = [p.strip() for p in str(chord).split("+") if p.strip()]
    if not parts:
        return 0
    vks = [_vk(p) for p in parts]
    for vk in vks:
        _key_event(vk, False)
        time.sleep(0.01)
    for vk in reversed(vks):
        _key_event(vk, True)
        time.sleep(0.01)
    return len(vks)


def send_text(text):
    s = str(text)
    data = s.encode("utf-16-le")
    units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
    n = 0
    for u in units:
        for up in (False, True):
            inp = INPUT()
            inp.type = INPUT_KEYBOARD
            inp.u.ki = KEYBDINPUT(wVk=0, wScan=u,
                                  dwFlags=KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0),
                                  time=0, dwExtraInfo=0)
            user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        n += 1
        time.sleep(0.002)
    return n


def activate(hwnd):
    h = int(hwnd or 0)
    if not h:
        return {"ok": False, "error": "need_hwnd"}
    p_err = _check_privacy_hwnd(h)
    if p_err is not None:
        return p_err
    user32.ShowWindow(h, 9)
    try:
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
    except Exception:
        pass
    ok = bool(user32.SetForegroundWindow(h))
    return {"ok": ok, "hwnd": h, "foreground": int(user32.GetForegroundWindow())}


def click_xy(x, y, button="left"):
    x = int(x); y = int(y)
    user32.SetCursorPos(x, y)
    time.sleep(0.03)
    if button in ("right", "r"):
        user32.mouse_event(0x0008, 0, 0, 0, 0)
        time.sleep(0.03)
        user32.mouse_event(0x0010, 0, 0, 0, 0)
    elif button in ("double", "dbl", "d"):
        for _ in range(2):
            user32.mouse_event(0x0002, 0, 0, 0, 0)
            time.sleep(0.03)
            user32.mouse_event(0x0004, 0, 0, 0, 0)
            time.sleep(0.05)
    else:
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(0.03)
        user32.mouse_event(0x0004, 0, 0, 0, 0)
    return {"ok": True, "x": x, "y": y, "button": button}


def move_xy(x, y):
    x = int(x); y = int(y)
    user32.SetCursorPos(x, y)
    return {"ok": True, "x": x, "y": y}


def drag_xy(x1, y1, x2, y2, button="left", steps=10, duration_ms=180):
    if x1 is None or y1 is None or x2 is None or y2 is None:
        return {"ok": False, "error": "need_coords"}
    x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
    steps = max(1, min(int(steps if steps is not None else 10), 200))
    duration_ms = max(0, min(int(duration_ms if duration_ms is not None else 180), 10000))
    btn = str(button or "left").strip().lower()
    if btn in ("right", "r"):
        down_flag, up_flag = 0x0008, 0x0010
    elif btn in ("middle", "m"):
        down_flag, up_flag = 0x0020, 0x0040
    else:
        down_flag, up_flag = 0x0002, 0x0004

    interrupted = False
    TAKEOVER.arm(reset=not TAKEOVER.is_armed())
    try:
        user32.SetCursorPos(x1, y1)
        time.sleep(0.02)
        user32.mouse_event(down_flag, 0, 0, 0, 0)
        try:
            step_sleep_ms = (float(duration_ms) / steps) if duration_ms > 0 else 0.0
            for i in range(1, steps + 1):
                if TAKEOVER.stop_event.is_set():
                    interrupted = True
                    break
                nx = int(round(x1 + (x2 - x1) * i / float(steps)))
                ny = int(round(y1 + (y2 - y1) * i / float(steps)))
                user32.SetCursorPos(nx, ny)
                if step_sleep_ms > 0:
                    if TAKEOVER.wait_interruptible(step_sleep_ms):
                        interrupted = True
                        break
        finally:
            time.sleep(0.02)
            user32.mouse_event(up_flag, 0, 0, 0, 0)
    finally:
        TAKEOVER.disarm()

    if interrupted:
        tk = TAKEOVER.status()
        return {
            "ok": False,
            "error": _aborted_reason_from_takeover(tk),
            "interrupted": True,
            "takeover": tk,
            "x1": x1, "y1": y1, "x2": x2, "y2": y2,
            "button": button, "steps": steps, "duration_ms": duration_ms,
        }
    return {
        "ok": True, "x1": x1, "y1": y1, "x2": x2, "y2": y2,
        "button": button, "steps": steps, "duration_ms": duration_ms,
    }


def scroll(delta, x=None, y=None):
    d = int(delta)
    if x is not None and y is not None:
        ix, iy = int(x), int(y)
        user32.SetCursorPos(ix, iy)
        time.sleep(0.02)
        user32.mouse_event(0x0800, 0, 0, d, 0)
        return {"ok": True, "delta": d, "x": ix, "y": iy}
    user32.mouse_event(0x0800, 0, 0, d, 0)
    return {"ok": True, "delta": d}


_GRID_FONT_CACHE = {}


def _get_grid_font(size=11):
    from PIL import ImageFont
    if size in _GRID_FONT_CACHE:
        return _GRID_FONT_CACHE[size]
    fnt = None
    for path in (r"C:\Windows\Fonts\consola.ttf", r"C:\Windows\Fonts\arial.ttf"):
        try:
            fnt = ImageFont.truetype(path, size)
            break
        except Exception:
            continue
    if fnt is None:
        try:
            fnt = ImageFont.load_default(size=size)
        except Exception:
            fnt = ImageFont.load_default()
    _GRID_FONT_CACHE[size] = fnt
    return fnt


def shot_grid(args):
    from PIL import Image, ImageDraw
    hwnd = int(args.get("hwnd") or 0)
    if hwnd > 0:
        p_err = _check_privacy_hwnd(hwnd)
        if p_err is not None:
            return p_err

    region = args.get("region") or ""
    printwindow = bool(args.get("printwindow", False))
    desktop = args.get("desktop") or "auto"
    max_width = max(64, int(args.get("max_width") or 1280))
    grid_step = max(20, int(args.get("grid_step") or 100))
    fmt_in = str(args.get("format") or "jpeg").strip().lower()
    fmt_out = "png" if fmt_in == "png" else "jpeg"
    quality = max(10, min(98, int(args.get("quality") if args.get("quality") is not None else 78)))
    label_every = max(20, int(args.get("label_every") or 200))

    t0 = time.perf_counter()
    path, ox, oy = uia._grab(hwnd, region, printwindow, desktop)
    ox, oy = int(ox), int(oy)
    try:
        with open(path, "rb") as f:
            raw_bytes = f.read()
        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
    finally:
        try:
            os.remove(path)
        except Exception:
            pass

    ow, oh = img.size
    if ow <= 0 or oh <= 0:
        return {"ok": False, "error": "empty_image"}

    redacted_regions = 0
    if hwnd == 0:
        img, redacted_regions, r_list = PRIVACY.redact_image(img, ox, oy)
        if redacted_regions > 0:
            _record_event("privacy_redacted", run_id=_current_run_id(),
                          data={"route": "/shot_grid", "count": redacted_regions, "regions": r_list})

    if ow > max_width:
        sw = max_width
        sh = max(1, int(round(oh * (sw / float(ow)))))
        resampling = getattr(Image, "Resampling", Image).LANCZOS
        base = img.resize((sw, sh), resampling)
    else:
        sw, sh = ow, oh
        base = img
    scale = sw / float(ow)

    overlay = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font_edge = _get_grid_font(11)
    font_cross = _get_grid_font(10)

    def _draw_tag(x, y, text, font, bg=(0, 0, 0, 185), fg=(255, 240, 80, 255)):
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        pad = 2
        bw = tw + pad * 2
        bh = th + pad * 2
        bx = max(0, min(int(x), max(0, sw - bw)))
        by = max(0, min(int(y), max(0, sh - bh)))
        draw.rectangle([bx, by, bx + bw - 1, by + bh - 1], fill=bg)
        draw.text((bx + pad - bbox[0], by + pad - bbox[1]), text, font=font, fill=fg)
        return bx, by, bx + bw, by + bh

    for px in range(0, ow, grid_step):
        sx = int(round(px * scale))
        if 0 <= sx < sw:
            color = (255, 80, 0, 120) if (px % label_every == 0) else (0, 200, 255, 70)
            draw.line([(sx, 0), (sx, sh - 1)], fill=color, width=1)

    for py in range(0, oh, grid_step):
        sy = int(round(py * scale))
        if 0 <= sy < sh:
            color = (255, 80, 0, 120) if (py % label_every == 0) else (0, 200, 255, 70)
            draw.line([(0, sy), (sw - 1, sy)], fill=color, width=1)

    _, _, orig_r, orig_b = _draw_tag(2, 2, "%d,%d" % (ox, oy), font_edge)
    last_top_right = orig_r + 4
    last_left_bottom = orig_b + 4

    for px in range(label_every, ow, label_every):
        sx = int(round(px * scale))
        if 0 <= sx < sw:
            tx = sx + 2
            if tx >= last_top_right:
                _, _, bx2, _ = _draw_tag(tx, 2, str(ox + px), font_edge)
                last_top_right = bx2 + 4

    for py in range(label_every, oh, label_every):
        sy = int(round(py * scale))
        if 0 <= sy < sh:
            ty = sy + 2
            if ty >= last_left_bottom:
                _, _, _, by2 = _draw_tag(2, ty, str(oy + py), font_edge)
                last_left_bottom = by2 + 4

    cross_step = label_every if (label_every * scale >= 80) else (label_every * 2)
    for py in range(cross_step, oh, cross_step):
        sy = int(round(py * scale))
        if sy < 18 or sy >= sh - 14:
            continue
        for px in range(cross_step, ow, cross_step):
            sx = int(round(px * scale))
            if sx < 32 or sx >= sw - 20:
                continue
            draw.line([(max(0, sx - 3), sy), (min(sw - 1, sx + 3), sy)],
                      fill=(255, 240, 80, 230), width=1)
            draw.line([(sx, max(0, sy - 3)), (sx, min(sh - 1, sy + 3))],
                      fill=(255, 240, 80, 230), width=1)
            _draw_tag(sx + 3, sy + 2, "%d,%d" % (ox + px, oy + py), font_cross,
                      bg=(0, 0, 0, 155), fg=(255, 250, 160, 255))

    out_img = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
    buf = io.BytesIO()
    if fmt_out == "png":
        out_img.save(buf, format="PNG", optimize=True)
    else:
        out_img.save(buf, format="JPEG", quality=quality, optimize=True)
    out_bytes = buf.getvalue()

    return {
        "ok": True,
        "img_b64": base64.b64encode(out_bytes).decode("ascii"),
        "format": fmt_out,
        "origin": [ox, oy],
        "orig_size": [ow, oh],
        "scaled_size": [sw, sh],
        "scale": round(scale, 6),
        "grid_step": grid_step,
        "redacted_regions": redacted_regions,
        "bytes": len(out_bytes),
        "ms": round((time.perf_counter() - t0) * 1000),
    }


def dump_uia(args):
    hwnd = int(args.get("hwnd") or 0)
    if hwnd > 0:
        p_err = _check_privacy_hwnd(hwnd)
        if p_err is not None:
            return p_err

    isolated = bool(args.get("isolated", True))
    timeout_ms = uia_helper.clamp_timeout_ms(args.get("timeout_ms"))
    if not isolated:
        return _uia_call(uia.ui_dump, args)

    res = uia_helper.run_dump_isolated(args, timeout_ms=timeout_ms)
    if isinstance(res, dict) and res.get("error") == "uia_timeout":
        _record_event("uia_timeout", run_id=_current_run_id(),
                      data={"hwnd": hwnd, "timeout_ms": timeout_ms})
        return {"ok": False, "error": "uia_timeout", "timeout_ms": timeout_ms, "hwnd": hwnd}
    if isinstance(res, dict) and res.get("ok") is not False:
        stale_map = getattr(uia, "_stale", None)
        if isinstance(stale_map, dict):
            target_h = res.get("hwnd") or hwnd
            if target_h:
                stale_map.pop(str(int(target_h)), None)
            if hwnd:
                stale_map.pop(str(hwnd), None)
    return res


def _exec_batch_step(step):
    op = str(step.get("op") or "").strip().lower()
    if op in ("activate", "ui_click", "ui_set"):
        sh = int(step.get("hwnd") or 0)
        if sh > 0:
            p_err = _check_privacy_hwnd(sh)
            if p_err is not None:
                return op, p_err
    if op == "activate":
        return op, activate(step.get("hwnd"))
    if op == "click_xy":
        return op, click_xy(step.get("x"), step.get("y"), step.get("button", "left"))
    if op == "move_xy":
        return op, move_xy(step.get("x"), step.get("y"))
    if op == "drag_xy":
        return op, drag_xy(
            step.get("x1"), step.get("y1"), step.get("x2"), step.get("y2"),
            step.get("button", "left"), step.get("steps", 10), step.get("duration_ms", 180),
        )
    if op == "scroll":
        return op, scroll(step.get("delta", -120), step.get("x"), step.get("y"))
    if op == "text":
        if step.get("text") is None:
            return op, {"ok": False, "error": "need_text"}
        return op, {"ok": True, "units": send_text(step["text"])}
    if op == "chord":
        if not step.get("chord"):
            return op, {"ok": False, "error": "need_chord"}
        return op, {"ok": True, "sent": send_chord(step["chord"])}
    if op == "chords":
        if not isinstance(step.get("chords"), list):
            return op, {"ok": False, "error": "need_chords_list"}
        return op, {"ok": True, "sent": sum(send_chord(c) for c in step["chords"])}
    if op == "wait":
        raw_ms = int(step.get("ms") if step.get("ms") is not None else 0)
        ms = max(0, min(raw_ms, 10000))
        interrupted = False
        if ms > 0:
            interrupted = TAKEOVER.wait_interruptible(ms)
        return op, {"ok": not interrupted, "ms": ms, "interrupted": interrupted}
    if op == "ui_click":
        return op, ROUTES["/click"](step)
    if op == "ui_set":
        return op, ROUTES["/set"](step)
    return op, {"ok": False, "error": "unknown_op", "op": op}


def batch(args):
    t0 = time.perf_counter()
    steps = args.get("steps")
    if not isinstance(steps, list):
        return {
            "ok": False, "error": "steps_must_be_list", "completed": 0,
            "total": 0, "aborted_reason": "invalid_steps", "results": [], "total_ms": 0,
        }
    total = len(steps)
    if total > 30:
        return {
            "ok": False, "error": "too_many_steps", "max_steps": 30, "completed": 0,
            "total": total, "aborted_reason": "too_many_steps", "results": [], "total_ms": 0,
        }

    stop_on_error = bool(args.get("stop_on_error", True))
    expect_fg_hwnd = int(args.get("expect_fg_hwnd") or 0)
    return_shot_grid = bool(args.get("return_shot_grid", False))
    shot_args = args.get("shot_args") if isinstance(args.get("shot_args"), dict) else {}

    run_id = "run_" + secrets.token_hex(4)

    # Privacy pre-check on expect_fg_hwnd (or current foreground window when unrestricted)
    if expect_fg_hwnd > 0:
        p_err = _check_privacy_hwnd(expect_fg_hwnd, run_id=run_id)
        if p_err is not None:
            return {
                "ok": False, "run_id": run_id, "error": "privacy_excluded",
                "privacy": p_err, "completed": 0, "total": total,
                "aborted_reason": "privacy_excluded", "results": [],
                "total_ms": round((time.perf_counter() - t0) * 1000),
            }
    else:
        try:
            cur_fg = int(user32.GetForegroundWindow())
        except Exception:
            cur_fg = 0
        if cur_fg > 0:
            p_err = _check_privacy_hwnd(cur_fg, run_id=run_id)
            if p_err is not None:
                return {
                    "ok": False, "run_id": run_id, "error": "privacy_excluded",
                    "privacy": p_err, "completed": 0, "total": total,
                    "aborted_reason": "privacy_excluded", "results": [],
                    "total_ms": round((time.perf_counter() - t0) * 1000),
                }

    completed = 0
    aborted_reason = None
    had_error = False
    results = []
    takeover_info = None

    TAKEOVER.arm(run_id=run_id, reset=True)
    _set_active(True, run_id=run_id, op="batch")
    _record_event("batch_start", run_id=run_id, data={"total": total, "expect_fg_hwnd": expect_fg_hwnd})
    try:
        for idx, step in enumerate(steps):
            if TAKEOVER.stop_event.is_set():
                takeover_info = TAKEOVER.status()
                aborted_reason = _aborted_reason_from_takeover(takeover_info)
                break
            if expect_fg_hwnd > 0:
                fg = int(user32.GetForegroundWindow())
                if fg != expect_fg_hwnd:
                    aborted_reason = "fg_changed"
                    break
            st0 = time.perf_counter()
            if not isinstance(step, dict):
                op = ""
                res = {"ok": False, "error": "step_must_be_dict"}
            else:
                op = str(step.get("op") or "").strip().lower()
                _set_active(True, run_id=run_id, op=f"batch:{idx}:{op}")
                try:
                    op, res = _exec_batch_step(step)
                except Exception as e:
                    res = {"ok": False, "error": repr(e)}
            step_ms = round((time.perf_counter() - st0) * 1000)
            step_ok = not (isinstance(res, dict) and res.get("ok") is False)
            results.append({"index": idx, "op": op, "ok": step_ok, "ms": step_ms, "result": res})
            _record_event("batch_step", run_id=run_id,
                          data={"index": idx, "op": op, "ok": step_ok, "ms": step_ms})
            if TAKEOVER.stop_event.is_set():
                takeover_info = TAKEOVER.status()
                aborted_reason = _aborted_reason_from_takeover(takeover_info)
                if not step_ok:
                    had_error = True
                break
            if step_ok:
                completed += 1
            else:
                had_error = True
                if stop_on_error:
                    aborted_reason = (res.get("error") if isinstance(res, dict) and res.get("error") else "step_error")
                    break
    finally:
        TAKEOVER.disarm()
        _set_active(False)

    out = {
        "ok": (aborted_reason is None and not had_error),
        "run_id": run_id,
        "completed": completed,
        "total": total,
        "aborted_reason": aborted_reason,
        "takeover": takeover_info if takeover_info is not None else TAKEOVER.status(),
        "results": results,
        "total_ms": 0,
    }
    if return_shot_grid:
        try:
            out["shot_grid"] = shot_grid(shot_args)
        except Exception as e:
            out["shot_grid"] = {"ok": False, "error": repr(e)}
    out["total_ms"] = round((time.perf_counter() - t0) * 1000)
    _record_event("batch_done", run_id=run_id, data={
        "ok": out["ok"], "completed": completed, "total": total,
        "aborted_reason": aborted_reason, "total_ms": out["total_ms"],
    })
    return out


def shot(args):
    from PIL import Image
    hwnd = int(args.get("hwnd") or 0)
    if hwnd > 0:
        p_err = _check_privacy_hwnd(hwnd)
        if p_err is not None:
            return p_err

    region = args.get("region") or ""
    printwindow = bool(args.get("printwindow", False))
    desktop = args.get("desktop") or "auto"
    t0 = time.perf_counter()
    path, ox, oy = uia._grab(hwnd, region, printwindow, desktop)
    ox, oy = int(ox), int(oy)
    try:
        with open(path, "rb") as f:
            data = f.read()
        img = Image.open(io.BytesIO(data))
        img.load()
        size = list(img.size)
    finally:
        try:
            os.remove(path)
        except Exception:
            pass

    redacted_regions = 0
    if hwnd == 0:
        img, redacted_regions, r_list = PRIVACY.redact_image(img, ox, oy)
        if redacted_regions > 0:
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            data = buf.getvalue()
            _record_event("privacy_redacted", run_id=_current_run_id(),
                          data={"route": "/shot", "count": redacted_regions, "regions": r_list})

    return {
        "ok": True,
        "png_b64": base64.b64encode(data).decode("ascii"),
        "origin": [ox, oy],
        "size": size,
        "redacted_regions": redacted_regions,
        "ms": round((time.perf_counter() - t0) * 1000),
    }


def _privacy_wrapped(fn):
    def _wrapper(a):
        hwnd = int((a or {}).get("hwnd") or 0)
        if hwnd > 0:
            p_err = _check_privacy_hwnd(hwnd)
            if p_err is not None:
                return p_err
        return _uia_call(fn, a)
    return _wrapper


ROUTES = {
    "/windows": lambda a: _uia_call(uia.win_list, a),
    "/dump": dump_uia,
    "/click": _privacy_wrapped(uia.ui_click),
    "/set": _privacy_wrapped(uia.ui_set),
    "/diff": _privacy_wrapped(uia.ui_diff),
    "/ocr": _privacy_wrapped(uia.ocr_read),
    "/ocr_find": _privacy_wrapped(uia.ocr_find),
    "/detect": _privacy_wrapped(uia.ui_detect),
    "/screen_diff": lambda a: _uia_call(uia.screen_diff, a),
}


def dispatch(path, args):
    if path == "/shot":
        return shot(args)
    if path == "/shot_grid":
        return shot_grid(args)
    if path == "/batch":
        return batch(args)
    if path == "/activate":
        return activate(args.get("hwnd"))
    if path == "/click_xy":
        return click_xy(args.get("x"), args.get("y"), args.get("button", "left"))
    if path == "/move_xy":
        return move_xy(args.get("x"), args.get("y"))
    if path == "/drag_xy":
        return drag_xy(
            args.get("x1"), args.get("y1"), args.get("x2"), args.get("y2"),
            args.get("button", "left"), args.get("steps", 10), args.get("duration_ms", 180),
        )
    if path == "/scroll":
        return scroll(args.get("delta", -120), args.get("x"), args.get("y"))
    if path == "/keys":
        if "chord" in args and args["chord"]:
            return {"ok": True, "sent": send_chord(args["chord"])}
        if "chords" in args and isinstance(args["chords"], list):
            return {"ok": True, "sent": sum(send_chord(c) for c in args["chords"])}
        if "text" in args and args["text"] is not None:
            return {"ok": True, "units": send_text(args["text"])}
        return {"ok": False, "error": "need_chord_or_text"}
    if path in ROUTES:
        return ROUTES[path](args)
    return {"ok": False, "error": "unknown_route", "path": path}


def _cast(s):
    if s in ("true", "True"):
        return True
    if s in ("false", "False"):
        return False
    try:
        return int(s)
    except Exception:
        return s


from urllib.parse import urlparse, parse_qs  # noqa: E402


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self):
        ip = self.client_address[0]
        if ip not in ALLOWED:
            return "ip_not_allowed"
        provided = self.headers.get("X-Bridge-Token") or ""
        if not TOKEN or not provided or not hmac.compare_digest(provided, TOKEN):
            return "bad_token"
        return None

    def _args(self):
        q = {k: _cast(v[0]) for k, v in parse_qs(urlparse(self.path).query).items()}
        cl = int(self.headers.get("Content-Length") or 0)
        if cl > 0:
            raw = self.rfile.read(cl)
            try:
                body = json.loads(raw.decode("utf-8"))
                if isinstance(body, dict):
                    q.update(body)
            except Exception:
                pass
        return q

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _handle(self, method):
        t0 = time.perf_counter()
        err = self._auth()
        path = urlparse(self.path).path
        if err:
            log("%s %s 401 %s" % (method, path, err))
            self._send(401, {"ok": False, "error": err})
            return

        # Fast control & observation routes: MUST bypass LOCK
        if path == "/health":
            sid = wintypes.DWORD(0)
            kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
            self._send(200, {
                "ok": True,
                "pid": os.getpid(),
                "session": sid.value,
                "port": PORT,
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "features": list(FEATURES),
            })
            return

        if path == "/stop":
            args = self._args()
            reason = str(args.get("reason") or "api_stop")
            res = TAKEOVER.trigger_stop(reason=reason)
            ms = round((time.perf_counter() - t0) * 1000)
            out = {
                "ok": True,
                "stopped": bool(res["stopped"]),
                "interrupted_run_id": res["interrupted_run_id"],
                "reason": res["reason"],
                "ms": ms,
            }
            log("%s %s ok stopped=%s reason=%s %dms" % (method, path, out["stopped"], reason, ms))
            self._send(200, out)
            return

        if path == "/state":
            self._send(200, get_state())
            return

        if path == "/events":
            args = self._args()
            self._send(200, get_events(since=args.get("since", 0), limit=args.get("limit", 100)))
            return

        if path == "/resume":
            cleared = TAKEOVER.resume()
            self._send(200, {"ok": True, "cleared": cleared, "takeover": TAKEOVER.status()})
            return

        try:
            args = self._args()
            with LOCK:
                if path != "/batch":
                    _set_active(True, run_id=None, op=path.lstrip("/"))
                try:
                    res = dispatch(path, args)
                finally:
                    if path != "/batch":
                        _set_active(False)
            ok = not (isinstance(res, dict) and res.get("ok") is False)
            log("%s %s %s %dms" % (method, path, "ok" if ok else "fail",
                                   round((time.perf_counter() - t0) * 1000)))
            self._send(200, {"ok": True, "result": res})
        except Exception as e:
            log("%s %s ERROR %r\n%s" % (method, path, e, traceback.format_exc()[-800:]))
            self._send(500, {"ok": False, "error": repr(e)})


def main():
    sid = wintypes.DWORD(0)
    kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
    hooks_ok = TAKEOVER.start(enable_hooks=True)
    log("bridge start pid=%d session=%d host=%s port=%d hooks=%s" % (os.getpid(), sid.value, BIND_HOST, PORT, hooks_ok))
    srv = ThreadingHTTPServer((BIND_HOST, PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        TAKEOVER.stop()
        srv.server_close()


if __name__ == "__main__":
    main()
