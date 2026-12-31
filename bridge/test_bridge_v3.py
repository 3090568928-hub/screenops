#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Offline/local unit & integration tests for 8799 UIA HTTP bridge v3."""
import ast
import base64
import ctypes
import importlib.util
import io
import json
import os
import py_compile
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.request
from ctypes import wintypes
from http.server import ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

PYTHON_EXE = sys.executable
HTTP_BRIDGE = os.path.join(HERE, "http_bridge.py")
FAST_GUI = os.path.join(HERE, "fast_gui.py")
BRIDGE_CLIENT_PS1 = os.path.join(HERE, "bridge-client.ps1")
TAKEOVER_PY = os.path.join(HERE, "takeover_guard.py")
PRIVACY_PY = os.path.join(HERE, "privacy_guard.py")
UIA_HELPER_PY = os.path.join(HERE, "uia_helper.py")

import privacy_guard  # noqa: E402
import takeover_guard  # noqa: E402
import uia_helper  # noqa: E402


def _load_bridge_v3():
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
        spec = importlib.util.spec_from_file_location("http_bridge_v3_test_mod", HTTP_BRIDGE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod, fake_server
    finally:
        if old_server is None:
            sys.modules.pop("server", None)
        else:
            sys.modules["server"] = old_server


def _make_temp_png(width, height, color=(200, 100, 50)):
    from PIL import Image
    fd, path = tempfile.mkstemp(suffix=".png", prefix="bridge_v3_test_")
    os.close(fd)
    img = Image.new("RGB", (width, height), color)
    img.save(path, format="PNG")
    return path


def _http_json(port, token, method, path, body=None, timeout=15):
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


def _is_pid_alive(pid):
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = wintypes.DWORD(0)
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


class _OfflineUser32Proxy:
    """Delegates Win32 calls to real user32 while stubbing GetForegroundWindow to hwnd=0."""

    def __init__(self, real_u32, fg_hwnd=0):
        self._real = real_u32
        self._fg_hwnd = int(fg_hwnd)

    def GetForegroundWindow(self):
        return self._fg_hwnd

    def __getattr__(self, name):
        return getattr(self._real, name)


def _default_offline_window_info(hwnd):
    return {
        "hwnd": int(hwnd or 0),
        "title": "",
        "pid": 0,
        "process": "",
        "rect": [0, 0, 0, 0],
        "visible": False,
        "cloaked": False,
    }


class TestBridgeV3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hb, cls.fake_uia = _load_bridge_v3()

    def setUp(self):
        self.hb.TAKEOVER.resume()
        with self.hb.EVENT_LOCK:
            self.hb.EVENTS.clear()
        self.hb._set_active(False)
        self._patchers = [
            mock.patch.object(self.hb, "user32", _OfflineUser32Proxy(self.hb.user32, fg_hwnd=0)),
            mock.patch.object(self.hb.privacy_guard, "get_window_info", side_effect=_default_offline_window_info),
            mock.patch.object(self.hb.privacy_guard, "enum_visible_windows", return_value=[]),
        ]
        for p in self._patchers:
            p.start()

    def tearDown(self):
        for p in reversed(getattr(self, "_patchers", [])):
            p.stop()

    def test_01_syntax_compile_bom_and_struct_sizes(self):
        with tempfile.TemporaryDirectory() as td:
            for p in (HTTP_BRIDGE, FAST_GUI, TAKEOVER_PY, PRIVACY_PY, UIA_HELPER_PY):
                with open(p, "r", encoding="utf-8") as f:
                    ast.parse(f.read(), filename=p)
                cfile = os.path.join(td, os.path.basename(p) + "c")
                py_compile.compile(p, cfile=cfile, doraise=True)
        with open(BRIDGE_CLIENT_PS1, "rb") as f:
            self.assertEqual(f.read(3), b"\xef\xbb\xbf", "bridge-client.ps1 must keep UTF-8 BOM")
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(uia_helper.JOBOBJECT_BASIC_LIMIT_INFORMATION), 64)
            self.assertEqual(ctypes.sizeof(uia_helper.IO_COUNTERS), 48)
            self.assertEqual(ctypes.sizeof(uia_helper.JOBOBJECT_EXTENDED_LIMIT_INFORMATION), 144)

    def test_02_takeover_mouse_threshold_and_jitter(self):
        released = []
        g = takeover_guard.TakeoverGuard(move_threshold_px=12.0, release_fn=lambda: released.append(1))
        g.arm(run_id="r1", reset=True)
        try:
            # First event sets anchor
            self.assertFalse(g.simulate_physical_event("mouse_move", x=100, y=100))
            # Jitter < 12px total (5 + 6 = 11px) must NOT trigger
            self.assertFalse(g.simulate_physical_event("mouse_move", x=105, y=100))
            self.assertFalse(g.simulate_physical_event("mouse_move", x=111, y=100))
            self.assertFalse(g.stop_event.is_set())
            self.assertEqual(len(released), 0)
            # Reaching 12px cumulative MUST trigger
            self.assertTrue(g.simulate_physical_event("mouse_move", x=112, y=100))
            self.assertTrue(g.stop_event.is_set())
            self.assertEqual(g.status()["reason"], "physical_mouse")
            self.assertEqual(g.status()["run_id"], "r1")
            self.assertEqual(len(released), 1)
        finally:
            g.disarm()

    def test_03_takeover_ignores_injected_events(self):
        g = takeover_guard.TakeoverGuard(move_threshold_px=12.0, release_fn=lambda: 0)
        g.arm(run_id="r_inj", reset=True)
        try:
            self.assertFalse(g.on_low_level_mouse(takeover_guard.LLMHF_INJECTED, 0, 0, takeover_guard.WM_MOUSEMOVE))
            self.assertFalse(g.on_low_level_mouse(takeover_guard.LLMHF_INJECTED, 500, 500, takeover_guard.WM_MOUSEMOVE))
            self.assertFalse(g.on_low_level_mouse(takeover_guard.LLMHF_INJECTED, 500, 500, takeover_guard.WM_LBUTTONDOWN))
            self.assertFalse(g.on_low_level_key(takeover_guard.LLKHF_INJECTED, takeover_guard.VK_ESCAPE, takeover_guard.WM_KEYDOWN))
            self.assertFalse(g.on_low_level_key(takeover_guard.LLKHF_INJECTED, 0x41, takeover_guard.WM_KEYDOWN))
            self.assertFalse(g.stop_event.is_set())
            self.assertFalse(g.is_paused())
        finally:
            g.disarm()

    def test_04_takeover_esc_click_key_and_release_modifiers(self):
        sent_keys = []

        class FakeU32:
            def SendInput(self, n, p_inp, size):
                ki = p_inp._obj.u.ki
                sent_keys.append((int(ki.wVk), int(ki.dwFlags)))
                return 1

        # Direct release_modifiers check
        cnt = takeover_guard.release_modifiers(u32=FakeU32())
        self.assertEqual(cnt, len(takeover_guard.MODIFIER_VKS))
        self.assertEqual([vk for vk, _ in sent_keys], list(takeover_guard.MODIFIER_VKS))
        self.assertTrue(all(fl == takeover_guard.KEYEVENTF_KEYUP for _, fl in sent_keys))

        # Esc, key, click triggers
        rel_count = []
        g = takeover_guard.TakeoverGuard(release_fn=lambda: rel_count.append(1))
        for kind, expected in (("esc", "physical_esc"), ("key", "physical_key"), ("click", "physical_click")):
            g.arm(run_id="r_" + kind, reset=True)
            try:
                self.assertTrue(g.simulate_physical_event(kind))
                self.assertEqual(g.status()["reason"], expected)
            finally:
                g.disarm()
        self.assertEqual(len(rel_count), 3)

    def test_05_takeover_wait_interruptible_latency(self):
        g = takeover_guard.TakeoverGuard(release_fn=lambda: 0)
        g.arm(run_id="r_wait", reset=True)
        try:
            res = {}

            def _waiter():
                t0 = time.perf_counter()
                interrupted = g.wait_interruptible(5000)
                res["interrupted"] = interrupted
                res["ms"] = (time.perf_counter() - t0) * 1000.0

            th = threading.Thread(target=_waiter)
            th.start()
            time.sleep(0.05)
            t_stop = time.perf_counter()
            g.trigger_stop("voice_barge_in")
            th.join(timeout=1.0)
            elapsed_since_stop = (time.perf_counter() - t_stop) * 1000.0
            self.assertTrue(res.get("interrupted"))
            self.assertLess(elapsed_since_stop, 50.0)
        finally:
            g.disarm()

    def test_06_batch_physical_takeover_abort(self):
        out = {}

        def _run_batch():
            with mock.patch.object(self.hb.privacy_guard, "get_window_info",
                                   return_value={"hwnd": 0, "title": "", "pid": 0, "process": "", "rect": [0, 0, 0, 0]}), \
                 mock.patch.object(takeover_guard, "release_modifiers", return_value=11):
                out["res"] = self.hb.batch({"steps": [{"op": "wait", "ms": 5000}, {"op": "wait", "ms": 5000}]})

        th = threading.Thread(target=_run_batch)
        th.start()
        deadline = time.time() + 1.0
        while not self.hb.TAKEOVER.is_armed() and time.time() < deadline:
            time.sleep(0.005)
        self.assertTrue(self.hb.TAKEOVER.is_armed())
        self.hb.TAKEOVER.simulate_physical_event("mouse_move", x=10, y=10)
        self.hb.TAKEOVER.simulate_physical_event("mouse_move", x=30, y=10)
        th.join(timeout=1.0)
        self.assertFalse(th.is_alive(), "batch should abort quickly on physical takeover")
        r = out["res"]
        self.assertFalse(r["ok"])
        self.assertEqual(r["aborted_reason"], "human_takeover")
        self.assertEqual(r["takeover"]["reason"], "physical_mouse")
        self.assertTrue(r["run_id"].startswith("run_"))
        self.assertEqual(r["completed"], 0)

    def test_07_08_09_http_stop_state_events_and_resume(self):
        old_token = self.hb.TOKEN
        old_allowed = self.hb.ALLOWED
        self.hb.TOKEN = "ephemeral-v3-test-token"
        self.hb.ALLOWED = {"127.0.0.1", "::1"}

        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.hb.Handler)
        port = srv.server_address[1]
        t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
        t_srv.start()
        try:
            with mock.patch.object(self.hb.privacy_guard, "get_window_info",
                                   return_value={"hwnd": 0, "title": "", "pid": 0, "process": "", "rect": [0, 0, 0, 0], "visible": False, "cloaked": False}), \
                 mock.patch.object(takeover_guard, "release_modifiers", return_value=11):
                batch_holder = {}

                def _do_batch():
                    _, b = _http_json(
                        port, self.hb.TOKEN, "POST", "/batch",
                        {"steps": [{"op": "wait", "ms": 5000}, {"op": "wait", "ms": 5000}]},
                        timeout=10,
                    )
                    batch_holder["body"] = b

                tb = threading.Thread(target=_do_batch)
                tb.start()
                deadline = time.time() + 1.5
                while not self.hb.TAKEOVER.is_armed() and time.time() < deadline:
                    time.sleep(0.01)
                self.assertTrue(self.hb.TAKEOVER.is_armed())

                # Concurrent GET /state while batch holds LOCK
                t0 = time.perf_counter()
                code_st, st = _http_json(port, self.hb.TOKEN, "GET", "/state", timeout=2)
                st_ms = (time.perf_counter() - t0) * 1000.0
                self.assertEqual(code_st, 200)
                self.assertTrue(st["ok"])
                self.assertTrue(st["busy"])
                self.assertIsNotNone(st["active_run_id"])
                self.assertLess(st_ms, 500.0 if os.environ.get("CI") else 100.0)
                active_run_id = st["active_run_id"]

                # Concurrent POST /stop bypassing LOCK
                t1 = time.perf_counter()
                code_stop, stop_res = _http_json(
                    port, self.hb.TOKEN, "POST", "/stop", {"reason": "voice_barge_in"}, timeout=2
                )
                stop_ms = (time.perf_counter() - t1) * 1000.0
                self.assertEqual(code_stop, 200)
                self.assertTrue(stop_res["ok"])
                self.assertTrue(stop_res["stopped"])
                self.assertEqual(stop_res["interrupted_run_id"], active_run_id)
                self.assertEqual(stop_res["reason"], "voice_barge_in")
                self.assertLess(stop_ms, 500.0 if os.environ.get("CI") else 100.0)

                tb.join(timeout=1.5)
                self.assertFalse(tb.is_alive())
                bres = batch_holder["body"]["result"]
                self.assertFalse(bres["ok"])
                self.assertEqual(bres["aborted_reason"], "voice_barge_in")
                self.assertEqual(bres["run_id"], active_run_id)

                # Events stream check
                _, ev_body = _http_json(port, self.hb.TOKEN, "GET", "/events?since=0&limit=100", timeout=2)
                self.assertTrue(ev_body["ok"])
                ev_types = [e["type"] for e in ev_body["events"]]
                seqs = [e["seq"] for e in ev_body["events"]]
                self.assertEqual(seqs, sorted(seqs))
                for required in ("batch_start", "stop_requested", "takeover_pause", "batch_step", "batch_done"):
                    self.assertIn(required, ev_types)

                # Paused state -> POST /resume clears it
                _, st2 = _http_json(port, self.hb.TOKEN, "GET", "/state", timeout=2)
                self.assertTrue(st2["takeover"]["paused"])
                _, res_resume = _http_json(port, self.hb.TOKEN, "POST", "/resume", {}, timeout=2)
                self.assertTrue(res_resume["ok"])
                self.assertTrue(res_resume["cleared"])
                self.assertFalse(res_resume["takeover"]["paused"])

                # Trigger /stop again, then verify next /batch auto-resets without needing /resume
                _http_json(port, self.hb.TOKEN, "POST", "/stop", {"reason": "api_stop"}, timeout=2)
                _, next_b = _http_json(port, self.hb.TOKEN, "POST", "/batch", {"steps": [{"op": "wait", "ms": 0}]}, timeout=5)
                self.assertTrue(next_b["result"]["ok"])
                self.assertEqual(next_b["result"]["completed"], 1)
                self.assertFalse(next_b["result"]["takeover"]["paused"])
        finally:
            srv.shutdown()
            srv.server_close()
            self.hb.TOKEN = old_token
            self.hb.ALLOWED = old_allowed

    def test_10_privacy_policy_hot_reload_and_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            pol_path = os.path.join(td, "privacy_policy.json")
            with open(pol_path, "w", encoding="utf-8") as f:
                json.dump({
                    "enabled": True,
                    "excluded_processes": ["secretapp.exe"],
                    "excluded_title_keywords": ["VaultX"],
                    "exempt_processes": ["orca.exe"],
                }, f)
            pg = privacy_guard.PrivacyGuard(policy_path=pol_path)
            self.assertIsNotNone(pg.match_window_info({"process": "secretapp.exe", "title": "foo"}))
            self.assertIsNone(pg.match_window_info({"process": "keepass.exe", "title": "foo"}))

            # Update mtime & policy
            time.sleep(0.02)
            with open(pol_path, "w", encoding="utf-8") as f:
                json.dump({
                    "enabled": True,
                    "excluded_processes": ["keepass.exe"],
                    "excluded_title_keywords": ["NewSecret"],
                    "exempt_processes": ["orca.exe"],
                }, f)
            st = os.stat(pol_path)
            os.utime(pol_path, (st.st_atime + 2, st.st_mtime + 2))
            self.assertIsNotNone(pg.match_window_info({"process": "keepass.exe", "title": "foo"}))
            self.assertIsNone(pg.match_window_info({"process": "secretapp.exe", "title": "foo"}))

            # Remove file -> built-in default fallback
            os.remove(pol_path)
            self.assertIsNotNone(pg.match_window_info({"process": "1password.exe", "title": ""}))

    def test_11_12_privacy_block_and_exempt(self):
        fake_wins = {
            9001: {"hwnd": 9001, "title": "Passwords", "pid": 111, "process": "keepass.exe", "rect": [10, 10, 400, 300], "visible": True, "cloaked": False},
            9002: {"hwnd": 9002, "title": "Bitwarden Web Vault", "pid": 222, "process": "chrome.exe", "rect": [10, 10, 400, 300], "visible": True, "cloaked": False},
            9003: {"hwnd": 9003, "title": "Discussion about Bitwarden & KeePass", "pid": 333, "process": "orca.exe", "rect": [10, 10, 400, 300], "visible": True, "cloaked": False},
            9004: {"hwnd": 9004, "title": "Windows 安全中心 notes", "pid": 444, "process": "powershell.exe", "rect": [10, 10, 400, 300], "visible": True, "cloaked": False},
        }

        def _fake_info(hwnd):
            return fake_wins.get(int(hwnd), {"hwnd": int(hwnd), "title": "", "pid": 0, "process": "", "rect": [0, 0, 0, 0], "visible": False, "cloaked": False})

        with mock.patch.object(privacy_guard, "get_window_info", side_effect=_fake_info), \
             mock.patch.object(self.hb.uia, "_grab", side_effect=lambda *a: (_make_temp_png(200, 200), 0, 0)):
            # Excluded process and excluded title keyword on non-exempt process
            for h in (9001, 9002):
                for route in ("/shot", "/shot_grid", "/dump", "/click", "/set", "/diff", "/ocr", "/ocr_find", "/detect", "/activate"):
                    res = self.hb.dispatch(route, {"hwnd": h, "index": 1, "text": "x"})
                    self.assertFalse(res["ok"], f"{route} should block hwnd={h}")
                    self.assertEqual(res["error"], "privacy_excluded", f"{route} wrong error for hwnd={h}")
                b_res = self.hb.batch({"steps": [{"op": "activate", "hwnd": h}]})
                self.assertFalse(b_res["ok"])
                self.assertEqual(b_res["aborted_reason"], "privacy_excluded")
                b_fg = self.hb.batch({"steps": [{"op": "wait", "ms": 0}], "expect_fg_hwnd": h})
                self.assertFalse(b_fg["ok"])
                self.assertEqual(b_fg["aborted_reason"], "privacy_excluded")

            # Exempt processes containing keywords must NOT be blocked
            for h in (9003, 9004):
                self.assertIsNone(self.hb.PRIVACY.check_hwnd(h, count=False))
                res_shot = self.hb.dispatch("/shot", {"hwnd": h})
                self.assertTrue(res_shot["ok"], f"exempt hwnd={h} should pass /shot")

            # Ensure privacy_blocked events recorded
            evs = self.hb.get_events(since=0, limit=200)["events"]
            self.assertTrue(any(e["type"] == "privacy_blocked" for e in evs))

    def test_13_fullscreen_shot_and_shot_grid_redaction(self):
        from PIL import Image
        excl_visible = [
            {"hwnd": 8001, "title": "MyVault", "pid": 555, "process": "keepass.exe",
             "rect": [100, 100, 350, 260], "visible": True, "cloaked": False},
        ]
        excl_cloaked = [
            {"hwnd": 8002, "title": "HiddenVault", "pid": 556, "process": "keepass.exe",
             "rect": [100, 100, 350, 260], "visible": True, "cloaked": True},
        ]

        # Visible excluded window -> genuinely blacked out & redacted_regions == 1
        with mock.patch.object(privacy_guard, "enum_visible_windows", return_value=excl_visible), \
             mock.patch.object(self.hb.uia, "_grab", side_effect=lambda *a: (_make_temp_png(600, 400, (200, 100, 50)), 0, 0)):
            r_shot = self.hb.shot({"hwnd": 0})
            self.assertTrue(r_shot["ok"])
            self.assertEqual(r_shot["redacted_regions"], 1)
            img = Image.open(io.BytesIO(base64.b64decode(r_shot["png_b64"])))
            # Inside redacted box should be #101218 (16, 18, 24)
            self.assertEqual(img.getpixel((110, 110)), (16, 18, 24))
            # Outside redacted box remains base color
            self.assertEqual(img.getpixel((20, 20)), (200, 100, 50))

            r_sg = self.hb.shot_grid({"hwnd": 0, "max_width": 600, "format": "png", "grid_step": 100})
            self.assertTrue(r_sg["ok"])
            self.assertEqual(r_sg["redacted_regions"], 1)
            img_sg = Image.open(io.BytesIO(base64.b64decode(r_sg["img_b64"])))
            self.assertEqual(img_sg.getpixel((110, 110)), (16, 18, 24))

        # Cloaked excluded window -> NOT redacted
        with mock.patch.object(privacy_guard, "enum_visible_windows", return_value=excl_cloaked), \
             mock.patch.object(self.hb.uia, "_grab", side_effect=lambda *a: (_make_temp_png(600, 400, (200, 100, 50)), 0, 0)):
            r_clean = self.hb.shot({"hwnd": 0})
            self.assertTrue(r_clean["ok"])
            self.assertEqual(r_clean["redacted_regions"], 0)

        evs = self.hb.get_events(since=0, limit=200)["events"]
        self.assertTrue(any(e["type"] == "privacy_redacted" for e in evs))

    def test_14_uia_helper_password_redaction(self):
        plain = uia_helper.redact_item_if_password({"t": "Edit", "n": "Username", "value": "alice"}, False)
        self.assertEqual(plain["n"], "Username")
        self.assertNotIn("protected", plain)

        secret = uia_helper.redact_item_if_password({"t": "Edit", "n": "s3cr3tPass!", "value": "s3cr3tPass!"}, True)
        self.assertTrue(secret["protected"])
        self.assertEqual(secret["n"], "[PROTECTED]")
        self.assertNotIn("value", secret)

        class FakeRawElem:
            CurrentIsPassword = True

        class FakeInfo:
            element = FakeRawElem()

        class FakeWrapper:
            element_info = FakeInfo()

        self.assertTrue(uia_helper._is_password_element(FakeWrapper()))

    def test_15_job_object_roundtrip_and_grandchild_kill(self):
        # Normal JSON round-trip
        ok_code = (
            "import json, sys; "
            "req = json.loads(sys.stdin.readline()); "
            "print(json.dumps({'ok': True, 'echo': req['v']}))"
        )
        res_ok = uia_helper.run_in_job([PYTHON_EXE, "-c", ok_code], {"v": "hello-job"}, timeout_ms=3000)
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["echo"], "hello-job")

        # Hanging child that spawns a sleeping grandchild process
        with tempfile.TemporaryDirectory() as td:
            pid_file = os.path.join(td, "pids.json")
            hang_code = (
                "import json, os, subprocess, sys, time\n"
                "req = json.loads(sys.stdin.readline())\n"
                "gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "with open(req['pid_file'], 'w', encoding='utf-8') as f:\n"
                "    json.dump({'child': os.getpid(), 'grandchild': gc.pid}, f)\n"
                "time.sleep(60)\n"
            )
            t0 = time.perf_counter()
            res_to = uia_helper.run_in_job([PYTHON_EXE, "-c", hang_code], {"pid_file": pid_file}, timeout_ms=600)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertFalse(res_to["ok"])
            self.assertEqual(res_to["error"], "uia_timeout")
            self.assertEqual(res_to["timeout_ms"], 600)
            self.assertLess(elapsed_ms, 2500.0)

            self.assertTrue(os.path.isfile(pid_file), "child should have written pid file before hang")
            with open(pid_file, "r", encoding="utf-8") as f:
                pids = json.load(f)
            # Wait briefly for Windows kernel process teardown
            deadline = time.time() + 2.0
            while time.time() < deadline and (_is_pid_alive(pids["child"]) or _is_pid_alive(pids["grandchild"])):
                time.sleep(0.05)
            self.assertFalse(_is_pid_alive(pids["child"]), f"child pid {pids['child']} still alive!")
            self.assertFalse(_is_pid_alive(pids["grandchild"]), f"grandchild pid {pids['grandchild']} still alive!")

    def test_16_dump_isolated_timeout_and_stale_clear(self):
        self.fake_uia._stale["12345"] = True
        with mock.patch.object(uia_helper, "run_dump_isolated",
                               return_value={"ok": False, "error": "uia_timeout", "timeout_ms": 700, "hwnd": 12345}):
            r_to = self.hb.dump_uia({"hwnd": 12345, "timeout_ms": 700})
            self.assertFalse(r_to["ok"])
            self.assertEqual(r_to["error"], "uia_timeout")
            self.assertTrue(self.fake_uia._stale.get("12345"), "stale should NOT clear on timeout")

        evs = self.hb.get_events(since=0, limit=200)["events"]
        self.assertTrue(any(e["type"] == "uia_timeout" for e in evs))

        # On successful isolated dump, _stale MUST be cleared
        with mock.patch.object(uia_helper, "run_dump_isolated",
                               return_value={"ok": True, "hwnd": 12345, "total": 1, "shown": 1, "ms": 10, "items": []}):
            r_ok = self.hb.dump_uia({"hwnd": 12345})
            self.assertTrue(r_ok["ok"])
            self.assertNotIn("12345", self.fake_uia._stale)

    def test_17_fast_gui_v3_cli_and_health_features(self):
        old_token = self.hb.TOKEN
        old_allowed = self.hb.ALLOWED
        self.hb.TOKEN = "ephemeral-v3-cli-token"
        self.hb.ALLOWED = {"127.0.0.1", "::1"}
        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.hb.Handler)
        port = srv.server_address[1]
        t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
        t_srv.start()
        try:
            env = os.environ.copy()
            env["UIA_BRIDGE_BASE"] = f"http://127.0.0.1:{port}"
            env["UIA_BRIDGE_TOKEN"] = self.hb.TOKEN
            env["PYTHONIOENCODING"] = "utf-8"

            p_h = subprocess.run([PYTHON_EXE, FAST_GUI, "health"], env=env, capture_output=True, text=True, encoding="utf-8", check=True)
            h = json.loads(p_h.stdout)
            for _feat in (
                "batch", "shot_grid", "drag_xy", "takeover_stop",
                "privacy_guard", "uia_job_isolation", "voice_state_events",
            ):
                self.assertIn(_feat, h["features"])

            with mock.patch.object(takeover_guard, "release_modifiers", return_value=11):
                p_stop = subprocess.run([PYTHON_EXE, FAST_GUI, "stop", "--reason", "voice_barge_in"],
                                        env=env, capture_output=True, text=True, encoding="utf-8", check=True)
                s_obj = json.loads(p_stop.stdout)
                self.assertTrue(s_obj["ok"])
                self.assertEqual(s_obj["reason"], "voice_barge_in")

            p_state = subprocess.run([PYTHON_EXE, FAST_GUI, "state"], env=env, capture_output=True, text=True, encoding="utf-8", check=True)
            st_obj = json.loads(p_state.stdout)
            self.assertTrue(st_obj["ok"])
            self.assertIn("takeover", st_obj)
            self.assertIn("foreground", st_obj)
            self.assertIn("privacy", st_obj)

            p_ev = subprocess.run([PYTHON_EXE, FAST_GUI, "events", "--since", "0", "--limit", "50"],
                                  env=env, capture_output=True, text=True, encoding="utf-8", check=True)
            ev_obj = json.loads(p_ev.stdout)
            self.assertTrue(ev_obj["ok"])
            self.assertGreaterEqual(ev_obj["count"], 1)
        finally:
            srv.shutdown()
            srv.server_close()
            self.hb.TOKEN = old_token
            self.hb.ALLOWED = old_allowed

    def test_18_bridge_client_ps1_exports_and_calls(self):
        old_token = self.hb.TOKEN
        old_allowed = self.hb.ALLOWED
        self.hb.TOKEN = "ephemeral-v3-ps-token"
        self.hb.ALLOWED = {"127.0.0.1", "::1"}
        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.hb.Handler)
        port = srv.server_address[1]
        t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
        t_srv.start()
        try:
            ps_cmd = (
                "$ErrorActionPreference='Stop';"
                "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
                f"$t=$null;$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('{BRIDGE_CLIENT_PS1}',[ref]$t,[ref]$e);"
                "if($e -and $e.Count -gt 0){throw ('Parse error: ' + $e[0].Message)};"
                f". '{BRIDGE_CLIENT_PS1}';"
                f"$script:BridgeToken='{self.hb.TOKEN}';"
                f"$script:BridgeBase='http://127.0.0.1:{port}';"
                "$expected=@('Invoke-BridgeGate','Test-BridgeInputGuard','Invoke-Bridge','Invoke-BridgeHealth',"
                "'Get-BridgeWindows','Get-BridgeDump','Click-Bridge','Set-BridgeValue','Get-BridgeShot',"
                "'Get-BridgeGridShot','Invoke-BridgeBatch','Activate-BridgeWindow','Click-BridgeAt',"
                "'Send-BridgeText','Send-BridgeChord','Get-BridgeOcr','Resolve-BridgeTarget','Click-BridgeTarget',"
                "'Stop-Bridge','Get-BridgeState','Get-BridgeEvents');"
                "$missing=@($expected | Where-Object { -not (Get-Command $_ -ErrorAction SilentlyContinue) });"
                "if($missing.Count -gt 0){throw ('Missing functions: ' + ($missing -join ','))};"
                "$st = Get-BridgeState;"
                "$sp = Stop-Bridge -Reason 'ps_test';"
                "$ev = Get-BridgeEvents -Since 0 -Limit 10;"
                "Write-Output (@{ok=($st.ok -and $sp.ok -and $ev.ok); count=$expected.Count; ev_count=$ev.count; stop_reason=$sp.reason} | ConvertTo-Json -Compress)"
            )
            with mock.patch.object(takeover_guard, "release_modifiers", return_value=11):
                proc = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
            self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
            out = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(out["ok"])
            self.assertEqual(out["count"], 21)
            self.assertEqual(out["stop_reason"], "ps_test")
            self.assertGreaterEqual(out["ev_count"], 1)
        finally:
            srv.shutdown()
            srv.server_close()
            self.hb.TOKEN = old_token
            self.hb.ALLOWED = old_allowed

    def test_19_workspace_bridge_zero_resource_warning(self):
        import warnings
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            _load_bridge_v3()
        rw = [w for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(rw, [], f"unexpected ResourceWarnings: {rw}")

    def test_20_drag_xy_interrupted_releases_mouse_button(self):
        events = []

        class FakeU32:
            def SetCursorPos(self, x, y):
                events.append(("move", x, y))

            def mouse_event(self, flags, dx, dy, data, extra):
                events.append(("mouse", flags))

        out = {}

        def _do_drag():
            with mock.patch.object(self.hb, "user32", FakeU32()), \
                 mock.patch.object(takeover_guard, "release_modifiers", return_value=11):
                out["res"] = self.hb.drag_xy(10, 10, 200, 200, button="left", steps=20, duration_ms=4000)

        th = threading.Thread(target=_do_drag)
        th.start()
        deadline = time.time() + 1.0
        while not self.hb.TAKEOVER.is_armed() and time.time() < deadline:
            time.sleep(0.005)
        self.assertTrue(self.hb.TAKEOVER.is_armed())
        time.sleep(0.05)
        self.hb.TAKEOVER.trigger_stop("api_stop")
        th.join(timeout=1.0)
        self.assertFalse(th.is_alive())
        self.assertFalse(out["res"]["ok"])
        self.assertTrue(out["res"]["interrupted"])
        # Ensure mouse DOWN and mouse UP both happened
        self.assertIn(("mouse", 0x0002), events)
        self.assertEqual(events[-1], ("mouse", 0x0004))


if __name__ == "__main__":
    unittest.main()
