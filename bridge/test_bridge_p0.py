#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Offline unit & integration tests for 8799 UIA HTTP bridge P0 capabilities.

Compatible with Python 3.12+ (stdlib + unittest).
Runs completely offline without touching any live 8799 bridge service.
"""
import ast
import ctypes
import importlib.util
import json
import os
import py_compile
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

PYTHON_EXE = sys.executable
HTTP_BRIDGE = os.path.join(HERE, "http_bridge.py")
BG_INPUT_PY = os.path.join(HERE, "bg_input.py")
UIA_HELPER_PY = os.path.join(HERE, "uia_helper.py")
TEST_P0_PY = os.path.abspath(__file__)

import bg_input  # noqa: E402
import privacy_guard  # noqa: E402
import takeover_guard  # noqa: E402
import uia_helper  # noqa: E402


def _load_bridge_p0(mod_name="http_bridge_p0_test_mod"):
    fake_server = types.ModuleType("server")
    fake_server._stale = {}
    fake_server.win_list = lambda **kw: {"ok": True, "windows": []}
    fake_server.ui_dump = lambda **kw: {"ok": True, "items": []}
    fake_server.ui_click = lambda **kw: {"ok": True, "clicked": kw}
    fake_server.ui_set = lambda **kw: {"ok": True, "set": kw}
    fake_server.ui_diff = lambda **kw: {"ok": True}
    fake_server.ocr_read = lambda **kw: {"ok": True, "text": ""}
    fake_server.ocr_find = lambda **kw: {"ok": True, "matches": []}
    fake_server.ui_detect = lambda **kw: {"ok": True, "boxes": []}
    fake_server.screen_diff = lambda **kw: {"ok": True, "changed": False}
    fake_server._grab = lambda hwnd, region, printwindow, desktop: ("", 0, 0)

    old_server = sys.modules.get("server")
    sys.modules["server"] = fake_server
    try:
        spec = importlib.util.spec_from_file_location(mod_name, HTTP_BRIDGE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod, fake_server
    finally:
        if old_server is None:
            sys.modules.pop("server", None)
        else:
            sys.modules["server"] = old_server


def _http_json(port, token, method, path, body=None, timeout=10):
    url = f"http://127.0.0.1:{port}{path}"
    headers = {"X-Bridge-Token": token}
    data = None
    if method == "POST":
        data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _win_info(hwnd, process="notepad.exe", title="Untitled", pid=1000):
    return {
        "hwnd": int(hwnd),
        "title": title,
        "pid": int(pid),
        "process": process,
        "rect": [0, 0, 800, 600],
        "visible": True,
        "cloaked": False,
    }


class FakeShell32:
    def __init__(self, state=5, hr=0):
        self.state = int(state)
        self.hr = int(hr)
        self.calls = 0

    def SHQueryUserNotificationState(self, p_state):
        self.calls += 1
        p_state._obj.value = self.state
        return self.hr


class FakeKernel32:
    def __init__(self, cur_tid=10, open_handle=99, last_err=0):
        self.cur_tid = int(cur_tid)
        self.open_handle = open_handle
        self.last_err = int(last_err)
        self.closed = []
        self.open_calls = []

    def GetCurrentThreadId(self):
        return self.cur_tid

    def OpenProcess(self, access, inherit, pid):
        self.open_calls.append((int(access), bool(inherit), int(pid)))
        if not self.open_handle:
            ctypes.set_last_error(self.last_err)
            return 0
        return self.open_handle

    def CloseHandle(self, h):
        self.closed.append(h)
        return 1

    def GetLastError(self):
        return self.last_err


class FakeUser32:
    def __init__(self, fg_hwnd=100, tid_map=None, pid_map=None, class_map=None, style_map=None):
        self.fg_hwnd = int(fg_hwnd)
        self.tid_map = dict(tid_map or {})
        self.pid_map = dict(pid_map or {})
        self.class_map = dict(class_map or {})
        self.style_map = dict(style_map or {})
        self.ancestor_map = {}
        self.hung_hwnds = set()
        self.iconic_hwnds = set()
        self.attach_fail = set()
        self.attach_raise_on_setfg = False
        self.setfg_return = 1
        self.setfg_switch = True
        self.setfg_err = 0
        self.post_return = 1
        self.post_err = 0
        self.cursor = (50, 60)

        self.calls = []
        self.probe_calls = []
        self.attach_calls = []
        self.send_inputs = []
        self.posted_msgs = []
        self.show_calls = []
        self.keybd_calls = []
        self.setfg_calls = []
        self.setcursor_calls = []

    def GetAncestor(self, hwnd, flags):
        h = int(hwnd)
        return self.ancestor_map.get(h, h)

    def GetForegroundWindow(self):
        return self.fg_hwnd

    def SendMessageTimeoutW(self, hwnd, msg, wp, lp, flags, timeout_ms, p_res):
        h = int(hwnd)
        self.probe_calls.append((h, int(msg), int(flags), int(timeout_ms)))
        if h in self.hung_hwnds:
            return 0
        if p_res is not None:
            p_res._obj.value = 0
        return 1

    def GetWindowThreadProcessId(self, hwnd, p_pid):
        h = int(hwnd)
        if p_pid is not None:
            p_pid._obj.value = int(self.pid_map.get(h, 1000))
        return int(self.tid_map.get(h, 0))

    def AttachThreadInput(self, id_attach, id_to, flag):
        flag_b = bool(flag)
        self.attach_calls.append(("attach" if flag_b else "detach", int(id_attach), int(id_to)))
        if flag_b and (int(id_attach), int(id_to)) in self.attach_fail:
            return 0
        return 1

    def SendInput(self, n, p_inp, size):
        inp = p_inp._obj
        if int(inp.type) == bg_input.INPUT_MOUSE:
            mi = inp.u.mi
            self.send_inputs.append(("mouse", int(mi.dx), int(mi.dy), int(mi.dwFlags)))
        else:
            ki = inp.u.ki
            self.send_inputs.append(("key", int(ki.wVk), int(ki.dwFlags)))
        return 1

    def IsIconic(self, hwnd):
        return 1 if int(hwnd) in self.iconic_hwnds else 0

    def ShowWindow(self, hwnd, cmd):
        self.show_calls.append((int(hwnd), int(cmd)))
        return 1

    def keybd_event(self, vk, scan, flags, extra):
        self.keybd_calls.append((int(vk), int(scan), int(flags)))

    def SetForegroundWindow(self, hwnd):
        h = int(hwnd)
        self.setfg_calls.append(h)
        if self.attach_raise_on_setfg:
            self.attach_raise_on_setfg = False
            raise RuntimeError("boom_in_setfg")
        if not self.setfg_return:
            ctypes.set_last_error(self.setfg_err)
            return 0
        if self.setfg_switch:
            self.fg_hwnd = h
        return 1

    def GetCursorPos(self, p_pt):
        p_pt._obj.x, p_pt._obj.y = self.cursor
        return 1

    def SetCursorPos(self, x, y):
        self.cursor = (int(x), int(y))
        self.setcursor_calls.append((int(x), int(y)))
        return 1

    def GetClassNameW(self, hwnd, buf, size):
        name = str(self.class_map.get(int(hwnd), ""))
        buf.value = name
        return len(name)

    def GetWindowLongW(self, hwnd, idx):
        return int(self.style_map.get(int(hwnd), 0))

    def ScreenToClient(self, hwnd, p_pt):
        return 1

    def ChildWindowFromPointEx(self, hwnd, pt, flags):
        return 0

    def RealChildWindowFromPoint(self, hwnd, pt):
        return 0

    def PostMessageW(self, hwnd, msg, wp, lp):
        self.posted_msgs.append((int(hwnd), int(msg), int(wp), int(lp)))
        if not self.post_return:
            ctypes.set_last_error(self.post_err)
            return 0
        return 1

    def MapVirtualKeyW(self, code, map_type):
        return 0x1C if int(code) == 0x0D else 0x1E


class TestBridgeP0(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hb, cls.fake_uia = _load_bridge_p0("http_bridge_p0_main_test")

    def setUp(self):
        self.hb.TAKEOVER.resume()
        with self.hb.EVENT_LOCK:
            self.hb.EVENTS.clear()
        self.hb._set_active(False)
        self._old_p0_env = os.environ.get("UIA_BRIDGE_P0_ENABLED")
        os.environ["UIA_BRIDGE_P0_ENABLED"] = "1"

    def tearDown(self):
        if self._old_p0_env is None:
            os.environ.pop("UIA_BRIDGE_P0_ENABLED", None)
        else:
            os.environ["UIA_BRIDGE_P0_ENABLED"] = self._old_p0_env

    def test_01_syntax_compile_and_forbidden_apis(self):
        with tempfile.TemporaryDirectory() as td:
            for idx, path in enumerate((BG_INPUT_PY, UIA_HELPER_PY, HTTP_BRIDGE, TEST_P0_PY)):
                with open(path, "r", encoding="utf-8") as f:
                    src = f.read()
                ast.parse(src, filename=path)
                py_compile.compile(path, cfile=os.path.join(td, f"p0_{idx}.pyc"), doraise=True)

        for path in (BG_INPUT_PY, UIA_HELPER_PY, HTTP_BRIDGE):
            with open(path, "r", encoding="utf-8") as f:
                src = f.read()
            tree = ast.parse(src, filename=path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute):
                    self.assertNotEqual(node.attr, "SetKeyboardState", f"SetKeyboardState forbidden in {path}")
                    self.assertNotEqual(node.attr, "oleacc", f"oleacc forbidden in {path}")
                    self.assertNotIn("AccessibleObjectFrom", node.attr, f"MSAA forbidden in {path}")
                    if path == UIA_HELPER_PY:
                        self.assertNotEqual(node.attr, "SetFocus", "SetFocus strictly forbidden in uia_helper.py")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn("oleacc", alias.name.lower())
                elif isinstance(node, ast.Call) and path == BG_INPUT_PY:
                    if isinstance(node.func, ast.Attribute):
                        self.assertNotEqual(node.func.attr, "keybd_event", "bg_input.py must use zero_move, not keybd_event")

    def test_02_fullscreen_gate_blocks_and_force_overrides(self):
        for quns in (bg_input.QUNS_BUSY, bg_input.QUNS_RUNNING_D3D_FULL_SCREEN, bg_input.QUNS_PRESENTATION_MODE):
            for restore in (False, True):
                fs = FakeShell32(state=quns, hr=0)
                u32 = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
                with mock.patch.object(bg_input, "shell32", fs), \
                     mock.patch.object(bg_input, "user32", u32), \
                     mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
                    res = bg_input.brief_focus(200, restore_focus=restore)
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], "fullscreen_blocked")
                self.assertEqual(res["quns"], quns)
                self.assertEqual(u32.attach_calls, [])
                self.assertEqual(u32.setfg_calls, [])

        # QUNS=5 (QUNS_ACCEPTS_NOTIFICATIONS) passes
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5, hr=0)), \
             mock.patch.object(bg_input, "user32", FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res_ok = bg_input.brief_focus(200)
        self.assertTrue(res_ok["ok"])

        # force_fullscreen=True bypasses QUNS_RUNNING_D3D_FULL_SCREEN(3)
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=3, hr=0)), \
             mock.patch.object(bg_input, "user32", FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res_forced = bg_input.brief_focus(200, force_fullscreen=True)
        self.assertTrue(res_forced["ok"])

    def test_03_dual_window_80ms_probe_hung_blocks_attach(self):
        # Foreground hung
        u32_fg = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        u32_fg.hung_hwnds.add(100)
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_fg), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            r_fg = bg_input.brief_focus(200)
        self.assertEqual(r_fg["ok"], False)
        self.assertEqual(r_fg["error"], "window_hung")
        self.assertEqual(r_fg["which"], "foreground")
        self.assertEqual(u32_fg.attach_calls, [])
        self.assertEqual(u32_fg.probe_calls[0], (100, bg_input.WM_NULL, bg_input.SMTO_ABORTIFHUNG | bg_input.SMTO_BLOCK, 80))

        # Target hung
        u32_tg = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        u32_tg.hung_hwnds.add(200)
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_tg), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            r_tg = bg_input.brief_focus(200)
        self.assertEqual(r_tg["ok"], False)
        self.assertEqual(r_tg["error"], "window_hung")
        self.assertEqual(r_tg["which"], "target")
        self.assertEqual(u32_tg.attach_calls, [])
        self.assertEqual(u32_tg.probe_calls, [
            (100, bg_input.WM_NULL, bg_input.SMTO_ABORTIFHUNG | bg_input.SMTO_BLOCK, 80),
            (200, bg_input.WM_NULL, bg_input.SMTO_ABORTIFHUNG | bg_input.SMTO_BLOCK, 80),
        ])

    def test_04_attach_detach_pairing_skip_same_tid_and_exception(self):
        # Normal 3 distinct threads: reverse-order detach
        u32 = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res = bg_input.brief_focus(200)
        self.assertTrue(res["ok"])
        self.assertEqual(u32.attach_calls, [
            ("attach", 10, 20),
            ("attach", 10, 30),
            ("detach", 10, 30),
            ("detach", 10, 20),
        ])
        self.assertEqual(u32.show_calls, [], "non-iconic (maximized/normal) window must NOT call SW_RESTORE")

        # Iconic window calls SW_RESTORE
        u32_ic = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        u32_ic.iconic_hwnds.add(200)
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_ic), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res_ic = bg_input.brief_focus(200)
        self.assertTrue(res_ic["ok"])
        self.assertEqual(u32_ic.show_calls, [(200, bg_input.SW_RESTORE)])

        # cur_tid == fg_tid skips fg attach/detach
        u32_same = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_same), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=20)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res_same = bg_input.brief_focus(200)
        self.assertTrue(res_same["ok"])
        self.assertEqual(u32_same.attach_calls, [("attach", 20, 30), ("detach", 20, 30)])

        # Failed AttachThreadInput(cur, target, True) must NOT detach target
        u32_fail = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        u32_fail.attach_fail.add((10, 30))
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_fail), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res_fail = bg_input.brief_focus(200)
        self.assertTrue(res_fail["ok"])
        self.assertEqual(u32_fail.attach_calls, [
            ("attach", 10, 20),
            ("attach", 10, 30),
            ("detach", 10, 20),
        ])

        # Exception inside SetForegroundWindow MUST still detach in finally
        u32_exc = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        u32_exc.attach_raise_on_setfg = True
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_exc), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            with self.assertRaises(RuntimeError):
                bg_input.brief_focus(200)
        self.assertEqual(u32_exc.attach_calls, [
            ("attach", 10, 20),
            ("attach", 10, 30),
            ("detach", 10, 30),
            ("detach", 10, 20),
        ])

    def test_05_uipi_elevated_explicit_error(self):
        # Case 1: SetForegroundWindow returns 0, OpenProcess fails with error 5
        u32 = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30}, pid_map={200: 4444})
        u32.setfg_return = 0
        u32.setfg_err = 0
        k32 = FakeKernel32(cur_tid=10, open_handle=0, last_err=5)
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32), \
             mock.patch.object(bg_input, "kernel32", k32), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, pid=4444)):
            res1 = bg_input.brief_focus(200)
        self.assertFalse(res1["ok"])
        self.assertEqual(res1["error"], "elevated")

        # Case 2: SetForegroundWindow returns 1, yet foreground stayed on orig_fg, OpenProcess returns 5
        u32_2 = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30}, pid_map={200: 4444})
        u32_2.setfg_return = 1
        u32_2.setfg_switch = False
        k32_2 = FakeKernel32(cur_tid=10, open_handle=0, last_err=5)
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_2), \
             mock.patch.object(bg_input, "kernel32", k32_2), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, pid=4444)):
            res2 = bg_input.brief_focus(200)
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["error"], "elevated")

        # Case 3: SetForegroundWindow directly reports error 5
        u32_3 = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30}, pid_map={200: 4444})
        u32_3.setfg_return = 0
        u32_3.setfg_err = 5
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_3), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10, open_handle=99)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, pid=4444)):
            res3 = bg_input.brief_focus(200)
        self.assertFalse(res3["ok"])
        self.assertEqual(res3["error"], "elevated")

    def test_06_zero_move_sendinput_and_takeover_guard_no_false_positive(self):
        u32 = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res = bg_input.brief_focus(200)
        self.assertTrue(res["ok"])
        self.assertEqual(u32.keybd_calls, [])
        self.assertEqual(u32.send_inputs, [("mouse", 0, 0, bg_input.MOUSEEVENTF_MOVE)])

        # Feed injected zero_move mouse event into armed TakeoverGuard
        g = takeover_guard.TakeoverGuard(move_threshold_px=12.0, release_fn=lambda: 0)
        g.arm(run_id="r_p0", reset=True)
        try:
            fired = g.on_low_level_mouse(
                takeover_guard.LLMHF_INJECTED, 50, 60, takeover_guard.WM_MOUSEMOVE
            )
            self.assertFalse(fired)
            self.assertFalse(g.stop_event.is_set())
            self.assertFalse(g.is_paused())
        finally:
            g.disarm()

    def test_07_restore_focus_default_off_and_abort_skips_restore(self):
        # Default restore_focus=False
        u32_off = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_off), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res_off = bg_input.brief_focus(200)
        self.assertTrue(res_off["ok"])
        self.assertFalse(res_off["focus_restored"])
        self.assertFalse(res_off["cursor_restored"])
        self.assertEqual(u32_off.setfg_calls, [200])
        self.assertEqual(u32_off.setcursor_calls, [])

        # restore_focus=True normal path
        u32_on = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        u32_on.cursor = (123, 456)
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_on), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res_on = bg_input.brief_focus(200, restore_focus=True, action_fn=lambda: {"ok": True})
        self.assertTrue(res_on["ok"])
        self.assertTrue(res_on["focus_restored"])
        self.assertTrue(res_on["cursor_restored"])
        self.assertEqual(u32_on.setfg_calls, [200, 100])
        self.assertEqual(u32_on.setcursor_calls, [(123, 456)])

        # /stop triggered during action -> MUST NOT restore focus or cursor
        g_stop = takeover_guard.TakeoverGuard(release_fn=lambda: 0)
        u32_stop = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        u32_stop.cursor = (111, 222)
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32_stop), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res_stop = bg_input.brief_focus(
                200,
                restore_focus=True,
                takeover=g_stop,
                action_fn=lambda: g_stop.trigger_stop("api_stop"),
            )
        self.assertFalse(res_stop["focus_restored"])
        self.assertFalse(res_stop["cursor_restored"])
        self.assertIn("api_stop", res_stop["restore_skipped_reason"])
        self.assertEqual(u32_stop.setfg_calls, [200])
        self.assertEqual(u32_stop.setcursor_calls, [])

        # Physical takeover during action -> MUST NOT restore focus or cursor
        g_tk = takeover_guard.TakeoverGuard(release_fn=lambda: 0)
        g_tk.arm(run_id="r_tk", reset=True)
        u32_tk = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30})
        u32_tk.cursor = (333, 444)
        try:
            with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
                 mock.patch.object(bg_input, "user32", u32_tk), \
                 mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
                res_tk = bg_input.brief_focus(
                    200,
                    restore_focus=True,
                    takeover=g_tk,
                    action_fn=lambda: g_tk.simulate_physical_event("click", x=10, y=10),
                )
        finally:
            g_tk.disarm()
        self.assertFalse(res_tk["focus_restored"])
        self.assertFalse(res_tk["cursor_restored"])
        self.assertTrue(res_tk["restore_skipped_reason"].startswith("human_takeover:"))
        self.assertEqual(u32_tk.setfg_calls, [200])
        self.assertEqual(u32_tk.setcursor_calls, [])

    def test_08_ga_root_privacy_and_proxy_stack_hard_reject(self):
        u32 = FakeUser32(fg_hwnd=100, tid_map={100: 20, 500: 30})
        u32.ancestor_map[501] = 500

        cases = [
            ("keepass.exe", "Vault", "privacy_excluded"),
            ("sing-box.exe", "sing-box", "proxy_stack_protected"),
            ("proxybridge.exe", "ProxyBridge", "proxy_stack_protected"),
            ("v2rayn.exe", "v2rayN", "proxy_stack_protected"),
            ("perappproxy.exe", "Main", "proxy_stack_protected"),
            ("perappproxy-daemon.exe", "Helper", "proxy_stack_protected"),
            ("orca.exe", "PerAppProxy v2.3 Control", "proxy_stack_protected"),
        ]
        for proc, title, expected_err in cases:
            with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
                 mock.patch.object(bg_input, "user32", u32), \
                 mock.patch.object(privacy_guard, "get_window_info",
                                    side_effect=lambda h, p=proc, t=title: _win_info(h, process=p, title=t)):
                for route, payload in (
                    ("/brief_focus", {"hwnd": 501}),
                    ("/activate", {"hwnd": 501}),
                    ("/bg_click", {"hwnd": 501, "x": 10, "y": 10}),
                    ("/bg_keys", {"hwnd": 501, "text": "hello"}),
                ):
                    res = self.hb.dispatch(route, payload)
                    self.assertFalse(res["ok"], f"{route} should block {proc}/{title}")
                    self.assertEqual(res["error"], expected_err, f"{route} wrong err for {proc}/{title}: {res}")
        self.assertEqual(u32.setfg_calls, [])
        self.assertEqual(u32.posted_msgs, [])

    def test_09_groupbox_leaf_pierce_and_cycle_guard(self):
        # Multi-level: 100 -> 200 -> 300(GroupBox) --RealChild--> 400 -> 500(Button)
        class TreeUser32(FakeUser32):
            def __init__(self):
                super().__init__(
                    class_map={
                        100: "MainFrame",
                        200: "Panel",
                        300: "Button",
                        400: "SubPanel",
                        500: "Button",
                    },
                    style_map={
                        300: 0x50000007,  # BS_GROUPBOX (low 4 bits = 0x07)
                        500: 0x50000000,  # BS_PUSHBUTTON
                    },
                )
                self.offsets = {100: (100, 100), 200: (120, 120), 400: (150, 150), 500: (160, 170)}
                self.child_map = {100: 200, 200: 300, 400: 500, 500: 500}
                self.real_map = {200: 400}

            def ScreenToClient(self, hwnd, p_pt):
                ox, oy = self.offsets.get(int(hwnd), (0, 0))
                p_pt._obj.x -= ox
                p_pt._obj.y -= oy
                return 1

            def ChildWindowFromPointEx(self, hwnd, pt, flags):
                return self.child_map.get(int(hwnd), 0)

            def RealChildWindowFromPoint(self, hwnd, pt):
                return self.real_map.get(int(hwnd), 0)

        u32 = TreeUser32()
        with mock.patch.object(bg_input, "user32", u32):
            leaf, (cx, cy), depth = bg_input.find_leaf_window(100, 200, 210)
        self.assertEqual(leaf, 500)
        self.assertEqual((cx, cy), (40, 40))
        self.assertEqual(depth, 3)

        # next == cur terminates cleanly
        u32_self = TreeUser32()
        u32_self.child_map = {100: 100}
        with mock.patch.object(bg_input, "user32", u32_self):
            leaf_s, _, depth_s = bg_input.find_leaf_window(100, 10, 10)
        self.assertEqual((leaf_s, depth_s), (100, 0))

        # Cycle 100 -> 200 -> 100 terminates
        u32_cyc = TreeUser32()
        u32_cyc.child_map = {100: 200, 200: 100}
        with mock.patch.object(bg_input, "user32", u32_cyc):
            leaf_c, _, depth_c = bg_input.find_leaf_window(100, 10, 10)
        self.assertEqual((leaf_c, depth_c), (200, 1))

        # Deep chain capped at MAX_LEAF_DEPTH (32)
        u32_deep = TreeUser32()
        u32_deep.child_map = {i: i + 1 for i in range(1, 60)}
        u32_deep.class_map = {i: "Panel" for i in range(1, 65)}
        with mock.patch.object(bg_input, "user32", u32_deep):
            leaf_d, _, depth_d = bg_input.find_leaf_window(1, 10, 10)
        self.assertEqual(depth_d, bg_input.MAX_LEAF_DEPTH)
        self.assertEqual(leaf_d, 1 + bg_input.MAX_LEAF_DEPTH)

    def test_10_win32_post_message_and_elevated_err5(self):
        class Win32LeafU32(FakeUser32):
            def ScreenToClient(self, hwnd, p_pt):
                p_pt._obj.x -= 10
                p_pt._obj.y -= 20
                return 1

            def ChildWindowFromPointEx(self, hwnd, pt, flags):
                return 202 if int(hwnd) == 200 else 0

        u32 = Win32LeafU32(class_map={200: "Notepad", 202: "Edit"})
        with mock.patch.object(bg_input, "user32", u32), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            r_clk = bg_input.bg_click(200, x=35, y=50, button="left")
            self.assertTrue(r_clk["ok"])
            self.assertEqual(r_clk["leaf_hwnd"], 202)
            self.assertEqual(r_clk["client_pos"], [25, 30])
            expected_lp = bg_input.make_lparam(25, 30)
            self.assertEqual(u32.posted_msgs, [
                (202, bg_input.WM_LBUTTONDOWN, bg_input.MK_LBUTTON, expected_lp),
                (202, bg_input.WM_LBUTTONUP, 0, expected_lp),
            ])

            # Double click
            u32.posted_msgs.clear()
            r_dbl = bg_input.bg_click(200, x=35, y=50, button="double")
            self.assertTrue(r_dbl["ok"])
            self.assertEqual(r_dbl["posted"], 4)
            self.assertEqual(u32.posted_msgs[2][1], bg_input.WM_LBUTTONDBLCLK)

            # bg_keys text + single key
            u32.posted_msgs.clear()
            r_txt = bg_input.bg_keys(200, text="A中", key="enter", x=35, y=50)
            self.assertTrue(r_txt["ok"])
            self.assertEqual(r_txt["units"], 2)
            self.assertEqual(r_txt["sent"], 1)
            self.assertEqual([m[1] for m in u32.posted_msgs], [
                bg_input.WM_CHAR, bg_input.WM_CHAR, bg_input.WM_KEYDOWN, bg_input.WM_KEYUP
            ])
            self.assertEqual(u32.posted_msgs[0][2], ord("A"))
            self.assertEqual(u32.posted_msgs[1][2], ord("中"))
            self.assertEqual(u32.posted_msgs[2][2], 0x0D)

            # PostMessageW error 5 -> elevated on both bg_click and bg_keys
            u32.post_return = 0
            u32.post_err = 5
            self.assertEqual(bg_input.bg_click(200, x=35, y=50)["error"], "elevated")
            self.assertEqual(bg_input.bg_keys(200, text="x")["error"], "elevated")
            self.assertEqual(bg_input.bg_keys(200, key="enter")["error"], "elevated")

    def test_11_modifier_chord_requires_focus_and_fallback(self):
        u32 = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30}, class_map={200: "Edit"})
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
             mock.patch.object(bg_input, "user32", u32), \
             mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            for payload in (
                {"chord": "ctrl+a"},
                {"chord": "alt+f4"},
                {"chord": "shift+tab"},
                {"chord": "win+d"},
                {"chords": ["enter", "ctrl+s"]},
            ):
                res = bg_input.bg_keys(200, **payload)
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], "needs_focus")
                self.assertEqual(res["reason"], "modifier_chord_requires_focus")
            self.assertEqual(u32.posted_msgs, [])

            # Explicit fallback_brief_focus=True runs through brief_focus + send_chord
            sent = []
            res_fb = bg_input.bg_keys(
                200,
                chord="ctrl+a",
                fallback_brief_focus=True,
                restore_focus=True,
                send_chord_fn=lambda c: (sent.append(c), 2)[1],
                send_text_fn=lambda t: len(t),
            )
            self.assertTrue(res_fb["ok"])
            self.assertEqual(sent, ["ctrl+a"])
            self.assertTrue(res_fb["focus_restored"])

        # Fallback is still blocked by fullscreen gate
        sent2 = []
        with mock.patch.object(bg_input, "shell32", FakeShell32(state=3)), \
             mock.patch.object(bg_input, "user32", FakeUser32(class_map={200: "Edit"})), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            res_blk = bg_input.bg_keys(
                200, chord="ctrl+c", fallback_brief_focus=True,
                send_chord_fn=lambda c: (sent2.append(c), 2)[1],
            )
        self.assertEqual(res_blk["error"], "fullscreen_blocked")
        self.assertEqual(sent2, [])

    def test_12_chromium_needs_focus_and_embedded_webview_fallback(self):
        for cls in ("Chrome_WidgetWin_1", "Chrome_WidgetWin_0", "MozillaWindowClass"):
            u32 = FakeUser32(fg_hwnd=100, tid_map={100: 20, 300: 30}, class_map={300: cls})
            with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
                 mock.patch.object(bg_input, "user32", u32), \
                 mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, process="chrome.exe")):
                r_c = bg_input.bg_click(300, x=10, y=20)
                self.assertEqual(r_c["ok"], False)
                self.assertEqual(r_c["error"], "needs_focus")
                self.assertEqual(r_c["window_class"], cls)

                r_k = bg_input.bg_keys(300, text="hi")
                self.assertEqual(r_k["ok"], False)
                self.assertEqual(r_k["error"], "needs_focus")
                self.assertEqual(r_k["window_class"], cls)

                # Explicit fallback succeeds
                clicked = []
                r_fb = bg_input.bg_click(
                    300, x=10, y=20, fallback_brief_focus=True,
                    click_xy_fn=lambda x, y, b: (clicked.append((x, y, b)), {"ok": True})[1],
                )
                self.assertTrue(r_fb["ok"])
                self.assertEqual(clicked, [(10, 20, "left")])

        # Embedded Chromium leaf inside Win32 host
        class HostWebViewU32(FakeUser32):
            def ChildWindowFromPointEx(self, hwnd, pt, flags):
                return 305 if int(hwnd) == 300 else 0

        u32_wv = HostWebViewU32(class_map={300: "Win32Host", 305: "Chrome_WidgetWin_1"})
        with mock.patch.object(bg_input, "user32", u32_wv), \
             mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
            r_wv = bg_input.bg_click(300, x=50, y=50)
        self.assertEqual(r_wv["error"], "needs_focus")
        self.assertEqual(r_wv["window_class"], "Chrome_WidgetWin_1")
        self.assertEqual(r_wv["leaf_hwnd"], 305)

    def test_13_uwp_directui_sta_isolation_timeout_and_no_setfocus(self):
        # All 5 UIA Patterns without ever calling SetFocus
        calls = []

        class FakePattern:
            def __init__(self, name):
                self.name = name
                self.CurrentIsReadOnly = False
                self.CurrentExpandCollapseState = 0

            def Invoke(self):
                calls.append(("invoke", self.name))

            def Toggle(self):
                calls.append(("toggle", self.name))

            def Select(self):
                calls.append(("select", self.name))

            def Expand(self):
                calls.append(("expand", self.name))

            def Collapse(self):
                calls.append(("collapse", self.name))

            def SetValue(self, val):
                calls.append(("set_value", val))

        class FakeElement:
            def __init__(self, pats):
                self._pats = pats

            def SetFocus(self):
                raise AssertionError("SetFocus must NEVER be called!")

            def GetCurrentPattern(self, pid):
                return self._pats.get(int(pid))

        self.assertEqual(
            uia_helper._execute_uia_pattern(FakeElement({10000: FakePattern("inv")}), action="click")["pattern"],
            "InvokePattern",
        )
        self.assertEqual(
            uia_helper._execute_uia_pattern(FakeElement({10015: FakePattern("tog")}), action="click")["pattern"],
            "TogglePattern",
        )
        self.assertEqual(
            uia_helper._execute_uia_pattern(FakeElement({10010: FakePattern("sel")}), action="click")["pattern"],
            "SelectionItemPattern",
        )
        self.assertEqual(
            uia_helper._execute_uia_pattern(FakeElement({10005: FakePattern("exp")}), action="click")["pattern"],
            "ExpandCollapsePattern",
        )
        self.assertEqual(
            uia_helper._execute_uia_pattern(FakeElement({10002: FakePattern("val")}), action="set_value", text="hello")["pattern"],
            "ValuePattern",
        )
        self.assertEqual(calls, [
            ("invoke", "inv"),
            ("toggle", "tog"),
            ("select", "sel"),
            ("expand", "exp"),
            ("set_value", "hello"),
        ])

        # _cmd_bg_uia_action executes on a dedicated STA thread and reports fg_before/fg_after
        main_tid = threading.get_ident()
        seen_tids = []
        fake_u32 = mock.Mock()
        fake_u32.GetForegroundWindow.side_effect = [700, 700]
        fake_ole32 = mock.Mock()
        fake_ole32.CoInitializeEx.return_value = 0
        fake_auto = mock.Mock()
        fake_root = FakeElement({10000: FakePattern("root_inv")})
        fake_auto.ElementFromHandle.return_value = fake_root
        fake_comtypes_client = types.ModuleType("comtypes.client")

        def _fake_create(*_a, **_kw):
            seen_tids.append(threading.get_ident())
            return fake_auto

        fake_comtypes_client.CreateObject = _fake_create
        fake_uia_cli = types.SimpleNamespace(
            CUIAutomation=object(),
            IUIAutomation=object(),
            UIA_InvokePatternId=10000,
            UIA_ValuePatternId=10002,
            UIA_ExpandCollapsePatternId=10005,
            UIA_SelectionItemPatternId=10010,
            UIA_TogglePatternId=10015,
            IUIAutomationInvokePattern=None,
            IUIAutomationValuePattern=None,
            IUIAutomationExpandCollapsePattern=None,
            IUIAutomationSelectionItemPattern=None,
            IUIAutomationTogglePattern=None,
            ExpandCollapseState_Expanded=1,
            UIA_NamePropertyId=30005,
            UIA_AutomationIdPropertyId=30011,
            UIA_ControlTypePropertyId=30003,
            TreeScope_Subtree=7,
        )
        fake_comtypes_gen = types.ModuleType("comtypes.gen")
        fake_comtypes_gen.UIAutomationClient = fake_uia_cli
        fake_comtypes = types.ModuleType("comtypes")
        fake_comtypes.client = fake_comtypes_client
        fake_comtypes.gen = fake_comtypes_gen

        with mock.patch.object(uia_helper, "user32", fake_u32), \
             mock.patch.object(ctypes.windll, "ole32", fake_ole32), \
             mock.patch.dict(sys.modules, {
                 "comtypes": fake_comtypes,
                 "comtypes.client": fake_comtypes_client,
                 "comtypes.gen": fake_comtypes_gen,
             }):
            sta_res = uia_helper._cmd_bg_uia_action({"hwnd": 808, "action": "click"})
        self.assertTrue(sta_res["ok"])
        self.assertEqual(sta_res["fg_before"], 700)
        self.assertEqual(sta_res["fg_after"], 700)
        self.assertTrue(sta_res["fg_unchanged"])
        self.assertEqual(len(seen_tids), 1)
        self.assertNotEqual(seen_tids[0], main_tid)
        fake_ole32.CoInitializeEx.assert_called_once_with(None, uia_helper.COINIT_APARTMENTTHREADED)
        fake_ole32.CoUninitialize.assert_called_once()

        # Window class routing for UWP / DirectUI + uia_timeout event
        for cls in ("ApplicationFrameWindow", "Windows.UI.Core.CoreWindow", "DirectUIHWND"):
            events = []
            u32 = FakeUser32(class_map={400: cls})
            with mock.patch.object(bg_input, "user32", u32), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, process="calc.exe")):
                r_to = bg_input.bg_click(
                    400, x=20, y=20, timeout_ms=500,
                    uia_action_fn=lambda p, timeout_ms=None: {"ok": False, "error": "uia_timeout", "timeout_ms": timeout_ms},
                    on_event=lambda t, run_id=None, data=None: events.append((t, data)),
                )
            self.assertEqual(r_to["error"], "uia_timeout")
            self.assertEqual(r_to["window_class"], cls)
            self.assertEqual(events[0][0], "uia_timeout")

        # Real Job Object subprocess timeout kill
        hang_code = "import sys, time; sys.stdin.readline(); time.sleep(30)"
        t0 = time.perf_counter()
        res_job_to = uia_helper.run_in_job([PYTHON_EXE, "-c", hang_code], {"cmd": "bg_uia_action"}, timeout_ms=500)
        self.assertFalse(res_job_to["ok"])
        self.assertEqual(res_job_to["error"], "uia_timeout")
        self.assertLess((time.perf_counter() - t0) * 1000.0, 2500.0)

    def test_14_feature_flag_rollback_and_http_batch_integration(self):
        # Reload with UIA_BRIDGE_P0_ENABLED=0
        os.environ["UIA_BRIDGE_P0_ENABLED"] = "0"
        hb_off, _ = _load_bridge_p0("http_bridge_p0_off_test")
        self.assertNotIn("brief_focus", hb_off.FEATURES)
        self.assertNotIn("bg_input", hb_off.FEATURES)

        old_tok, old_allow = hb_off.TOKEN, hb_off.ALLOWED
        hb_off.TOKEN = "ephemeral-p0-off-token"
        hb_off.ALLOWED = {"127.0.0.1", "::1"}
        srv_off = ThreadingHTTPServer(("127.0.0.1", 0), hb_off.Handler)
        port_off = srv_off.server_address[1]
        th_off = threading.Thread(target=srv_off.serve_forever, daemon=True)
        th_off.start()
        try:
            _, h_off = _http_json(port_off, hb_off.TOKEN, "GET", "/health")
            self.assertNotIn("brief_focus", h_off["features"])
            self.assertNotIn("bg_input", h_off["features"])

            for route in ("/brief_focus", "/bg_click", "/bg_keys"):
                _, body = _http_json(port_off, hb_off.TOKEN, "POST", route, {"hwnd": 200, "x": 10, "y": 10, "text": "a"})
                self.assertEqual(body["result"], {"ok": False, "error": "p0_disabled"})

            _, b_off = _http_json(port_off, hb_off.TOKEN, "POST", "/batch", {
                "steps": [{"op": "bg_click", "hwnd": 200, "x": 10, "y": 10}],
            })
            self.assertFalse(b_off["result"]["ok"])
            self.assertEqual(b_off["result"]["aborted_reason"], "p0_disabled")

            # /activate falls back to legacy ShowWindow(h, 9) + keybd_event(0x12)
            u32_leg = FakeUser32(fg_hwnd=100)
            with mock.patch.object(hb_off, "user32", u32_leg), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
                _, act_leg = _http_json(port_off, hb_off.TOKEN, "POST", "/activate", {"hwnd": 200})
            self.assertTrue(act_leg["result"]["ok"])
            self.assertEqual(u32_leg.show_calls, [(200, 9)])
            self.assertEqual(u32_leg.keybd_calls, [(0x12, 0, 0), (0x12, 0, 2)])
        finally:
            srv_off.shutdown()
            srv_off.server_close()
            hb_off.TOKEN, hb_off.ALLOWED = old_tok, old_allow

        # Enabled end-to-end HTTP + /batch
        os.environ["UIA_BRIDGE_P0_ENABLED"] = "1"
        old_tok2, old_allow2 = self.hb.TOKEN, self.hb.ALLOWED
        self.hb.TOKEN = "ephemeral-p0-on-token"
        self.hb.ALLOWED = {"127.0.0.1", "::1"}
        srv_on = ThreadingHTTPServer(("127.0.0.1", 0), self.hb.Handler)
        port_on = srv_on.server_address[1]
        th_on = threading.Thread(target=srv_on.serve_forever, daemon=True)
        th_on.start()
        try:
            u32_on = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30}, class_map={200: "Edit"})
            with mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
                 mock.patch.object(bg_input, "user32", u32_on), \
                 mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
                _, h_on = _http_json(port_on, self.hb.TOKEN, "GET", "/health")
                self.assertIn("brief_focus", h_on["features"])
                self.assertIn("bg_input", h_on["features"])

                _, r_bf = _http_json(port_on, self.hb.TOKEN, "POST", "/brief_focus", {"hwnd": 200, "restore_focus": True})
                self.assertTrue(r_bf["result"]["ok"])
                self.assertTrue(r_bf["result"]["focus_restored"])

                _, r_bc = _http_json(port_on, self.hb.TOKEN, "POST", "/bg_click", {"hwnd": 200, "x": 15, "y": 25})
                self.assertTrue(r_bc["result"]["ok"])

                _, r_bk = _http_json(port_on, self.hb.TOKEN, "POST", "/bg_keys", {"hwnd": 200, "text": "ok"})
                self.assertTrue(r_bk["result"]["ok"])

                _, r_batch = _http_json(port_on, self.hb.TOKEN, "POST", "/batch", {
                    "steps": [
                        {"op": "brief_focus", "hwnd": 200, "restore_focus": True},
                        {"op": "bg_click", "hwnd": 200, "x": 10, "y": 10},
                        {"op": "bg_keys", "hwnd": 200, "key": "enter"},
                    ],
                })
                self.assertTrue(r_batch["result"]["ok"])
                self.assertEqual(r_batch["result"]["completed"], 3)
        finally:
            srv_on.shutdown()
            srv_on.server_close()
            self.hb.TOKEN, self.hb.ALLOWED = old_tok2, old_allow2

    def test_15_real_ctypes_sendinput_isolation_and_http_keys_brief_focus_text(self):
        from ctypes import wintypes

        # Private WinDLL instances must be isolated from global ctypes.windll and each other
        u_objs = [takeover_guard.user32, self.hb.user32, bg_input.user32]
        k_objs = [takeover_guard.kernel32, self.hb.kernel32, bg_input.kernel32]
        for u in u_objs:
            self.assertIsNot(u, ctypes.windll.user32)
        for k in k_objs:
            self.assertIsNot(k, ctypes.windll.kernel32)
        self.assertEqual(len({id(u) for u in u_objs}), 3)
        self.assertEqual(len({id(k) for k in k_objs}), 3)

        expected_argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
        for mod_u in u_objs:
            self.assertEqual(list(mod_u.SendInput.argtypes), expected_argtypes)
            self.assertEqual(mod_u.SendInput.restype, wintypes.UINT)

        # 3x3 cross-module real SendInput(0, byref(inp), sizeof(inp)) must never raise ArgumentError
        inputs = []
        for mod in (takeover_guard, self.hb, bg_input):
            inp = mod.INPUT()
            inp.type = 1
            inputs.append((mod.__name__, inp))
        for dll_name, mod_u in (("takeover_guard", takeover_guard.user32),
                                ("http_bridge", self.hb.user32),
                                ("bg_input", bg_input.user32)):
            for inp_name, inp in inputs:
                rc = mod_u.SendInput(0, ctypes.byref(inp), ctypes.sizeof(inp))
                self.assertEqual(rc, 0, f"{dll_name}.SendInput rejected {inp_name}.INPUT")

        # HTTP end-to-end /keys (text, chord) and /brief_focus (with text) passing through real ctypes binding
        real_hb_sendinput = self.hb.user32.SendInput
        call_log = []

        class SafeRealSendInputProxy:
            def __init__(self, real_dll):
                self._real = real_dll

            def SendInput(self, count, p_inp, size):
                # Validate real ctypes argtypes binding with count=0 (zero desktop keystroke injection)
                rc = real_hb_sendinput(0, p_inp, size)
                call_log.append((int(count), int(size), int(rc)))
                return int(count)

            def __getattr__(self, name):
                return getattr(self._real, name)

        old_tok, old_allow = self.hb.TOKEN, self.hb.ALLOWED
        self.hb.TOKEN = "ephemeral-p0-ctypes-token"
        self.hb.ALLOWED = {"127.0.0.1", "::1"}
        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.hb.Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            u32_bf = FakeUser32(fg_hwnd=100, tid_map={100: 20, 200: 30}, class_map={200: "Edit"})
            with mock.patch.object(self.hb, "user32", SafeRealSendInputProxy(self.hb.user32)), \
                 mock.patch.object(bg_input, "shell32", FakeShell32(state=5)), \
                 mock.patch.object(bg_input, "user32", u32_bf), \
                 mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h)):
                call_log.clear()
                st1, r_txt = _http_json(port, self.hb.TOKEN, "POST", "/keys", {"text": "x"})
                self.assertEqual(st1, 200)
                self.assertTrue(r_txt["result"]["ok"])
                self.assertEqual(r_txt["result"]["units"], 1)
                self.assertEqual(len(call_log), 2)

                call_log.clear()
                st2, r_ch = _http_json(port, self.hb.TOKEN, "POST", "/keys", {"chord": "ctrl+shift"})
                self.assertEqual(st2, 200)
                self.assertTrue(r_ch["result"]["ok"])
                self.assertEqual(r_ch["result"]["sent"], 2)
                self.assertEqual(len(call_log), 4)

                call_log.clear()
                st3, r_bf = _http_json(port, self.hb.TOKEN, "POST", "/brief_focus", {"hwnd": 200, "text": "hi"})
                self.assertEqual(st3, 200)
                self.assertTrue(r_bf["result"]["ok"])
                self.assertEqual(r_bf["result"]["action_result"]["units"], 2)
                self.assertEqual(len(call_log), 4)
        finally:
            srv.shutdown()
            srv.server_close()
            self.hb.TOKEN, self.hb.ALLOWED = old_tok, old_allow

    def test_16_uwp_directui_optional_restore_focus(self):
        cases = (
            ("bg_click", "ApplicationFrameWindow", lambda **kw: bg_input.bg_click(400, x=20, y=20, **kw)),
            ("bg_keys", "DirectUIHWND", lambda **kw: bg_input.bg_keys(400, text="123", **kw)),
        )
        for label, cls, fn in cases:
            # 1) Default restore_focus=False: no restore attempted, focus_restored absent
            u32_def = FakeUser32(fg_hwnd=400, tid_map={100: 20, 400: 30}, class_map={400: cls})
            with mock.patch.object(bg_input, "user32", u32_def), \
                 mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, process="calc.exe")):
                r_def = fn(uia_action_fn=lambda p, timeout_ms=None: {
                    "ok": True, "fg_before": 100, "fg_after": 400, "fg_unchanged": False,
                })
            self.assertTrue(r_def["ok"], label)
            self.assertNotIn("focus_restored", r_def, label)
            self.assertEqual(u32_def.setfg_calls, [], label)

            # 2) restore_focus=True and fg_unchanged=False: probes 80ms WM_NULL and restores to fg_before
            u32_rst = FakeUser32(fg_hwnd=400, tid_map={100: 20, 400: 30}, class_map={400: cls})
            with mock.patch.object(bg_input, "user32", u32_rst), \
                 mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, process="calc.exe")):
                r_rst = fn(
                    restore_focus=True,
                    uia_action_fn=lambda p, timeout_ms=None: {
                        "ok": True, "fg_before": 100, "fg_after": 400, "fg_unchanged": False,
                    },
                )
            self.assertTrue(r_rst["ok"], label)
            self.assertTrue(r_rst["focus_restored"], label)
            self.assertEqual(u32_rst.probe_calls[0], (100, bg_input.WM_NULL, bg_input.SMTO_ABORTIFHUNG | bg_input.SMTO_BLOCK, 80))
            self.assertEqual(u32_rst.setfg_calls, [100], label)

            # 3) restore_focus=True and fg_unchanged=True: no SetForegroundWindow call
            u32_same = FakeUser32(fg_hwnd=100, tid_map={100: 20, 400: 30}, class_map={400: cls})
            with mock.patch.object(bg_input, "user32", u32_same), \
                 mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, process="calc.exe")):
                r_same = fn(
                    restore_focus=True,
                    uia_action_fn=lambda p, timeout_ms=None: {
                        "ok": True, "fg_before": 100, "fg_after": 100, "fg_unchanged": True,
                    },
                )
            self.assertTrue(r_same["ok"], label)
            self.assertEqual(u32_same.setfg_calls, [], label)

            # 4) restore_focus=True with /stop triggered: skip probe & restore
            g_stop = takeover_guard.TakeoverGuard(release_fn=lambda: 0)
            u32_stop = FakeUser32(fg_hwnd=400, tid_map={100: 20, 400: 30}, class_map={400: cls})
            with mock.patch.object(bg_input, "user32", u32_stop), \
                 mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, process="calc.exe")):
                r_stop = fn(
                    restore_focus=True,
                    takeover=g_stop,
                    uia_action_fn=lambda p, timeout_ms=None: (
                        g_stop.trigger_stop("api_stop"),
                        {"ok": True, "fg_before": 100, "fg_after": 400, "fg_unchanged": False},
                    )[1],
                )
            self.assertFalse(r_stop["focus_restored"], label)
            self.assertIn("api_stop", r_stop["restore_skipped_reason"], label)
            self.assertEqual(u32_stop.probe_calls, [], label)
            self.assertEqual(u32_stop.setfg_calls, [], label)

            # 5) restore_focus=True with physical takeover: skip probe & restore
            g_tk = takeover_guard.TakeoverGuard(release_fn=lambda: 0)
            g_tk.arm(run_id="r_uwp_tk", reset=True)
            u32_tk = FakeUser32(fg_hwnd=400, tid_map={100: 20, 400: 30}, class_map={400: cls})
            try:
                with mock.patch.object(bg_input, "user32", u32_tk), \
                     mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
                     mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, process="calc.exe")):
                    r_tk = fn(
                        restore_focus=True,
                        takeover=g_tk,
                        uia_action_fn=lambda p, timeout_ms=None: (
                            g_tk.simulate_physical_event("click", x=10, y=10),
                            {"ok": True, "fg_before": 100, "fg_after": 400, "fg_unchanged": False},
                        )[1],
                    )
            finally:
                g_tk.disarm()
            self.assertFalse(r_tk["focus_restored"], label)
            self.assertTrue(r_tk["restore_skipped_reason"].startswith("human_takeover:"), label)
            self.assertEqual(u32_tk.probe_calls, [], label)
            self.assertEqual(u32_tk.setfg_calls, [], label)

            # 6) restore_focus=True with hung fg_before: skip restore with previous_foreground_hung
            u32_hung = FakeUser32(fg_hwnd=400, tid_map={100: 20, 400: 30}, class_map={400: cls})
            u32_hung.hung_hwnds.add(100)
            with mock.patch.object(bg_input, "user32", u32_hung), \
                 mock.patch.object(bg_input, "kernel32", FakeKernel32(cur_tid=10)), \
                 mock.patch.object(privacy_guard, "get_window_info", side_effect=lambda h: _win_info(h, process="calc.exe")):
                r_hung = fn(
                    restore_focus=True,
                    uia_action_fn=lambda p, timeout_ms=None: {
                        "ok": True, "fg_before": 100, "fg_after": 400, "fg_unchanged": False,
                    },
                )
            self.assertFalse(r_hung["focus_restored"], label)
            self.assertEqual(r_hung["restore_skipped_reason"], "previous_foreground_hung", label)
            self.assertEqual(u32_hung.setfg_calls, [], label)


if __name__ == "__main__":
    unittest.main()
