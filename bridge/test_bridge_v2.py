#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Offline unit tests for http_bridge.py v2 (/shot_grid, /batch, /drag_xy, /scroll) and fast_gui.py."""
import ast
import base64
import importlib.util
import io
import json
import os
import py_compile
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

PYTHON_EXE = sys.executable
HERE = os.path.dirname(os.path.abspath(__file__))
ONLINE_BRIDGE = os.path.join(HERE, "http_bridge.py")
ONLINE_SERVER = os.environ.get("UIA_SERVER_PY", "")
WORKSPACE_BRIDGE = os.path.join(HERE, "http_bridge.py")
FAST_GUI = os.path.join(HERE, "fast_gui.py")
BRIDGE_CLIENT_PS1 = os.path.join(HERE, "bridge-client.ps1")
VISION_RECOGNIZE_PY = os.environ.get("VISION_RECOGNIZE_PY", "")
VISION_RECOGNIZE_PS1 = os.environ.get("VISION_RECOGNIZE_PS1", "")
PIPELINE_PS1 = os.environ.get("PIPELINE_PS1", "")
FRAME_WATCH_PS1 = os.environ.get("FRAME_WATCH_PS1", "")
PADDLE_OCR_PS1 = os.environ.get("PADDLE_OCR_PS1", "")


def _load_bridge_offline(path):
    fake_server = types.ModuleType("server")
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
        spec = importlib.util.spec_from_file_location("http_bridge_test_mod", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod, fake_server
    finally:
        if old_server is None:
            sys.modules.pop("server", None)
        else:
            sys.modules["server"] = old_server


def _make_temp_png(width, height, color=(32, 64, 96)):
    from PIL import Image
    fd, path = tempfile.mkstemp(suffix=".png", prefix="bridge_test_")
    os.close(fd)
    img = Image.new("RGB", (width, height), color)
    img.save(path, format="PNG")
    return path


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


class TestBridgeV2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hb, cls.fake_uia = _load_bridge_offline(ONLINE_BRIDGE)

    def setUp(self):
        if hasattr(self.hb, "TAKEOVER"):
            self.hb.TAKEOVER.resume()
        if hasattr(self.hb, "EVENT_LOCK") and hasattr(self.hb, "EVENTS"):
            with self.hb.EVENT_LOCK:
                self.hb.EVENTS.clear()
        if hasattr(self.hb, "_set_active"):
            self.hb._set_active(False)

        self._patchers = [
            mock.patch.object(self.hb, "user32", _OfflineUser32Proxy(self.hb.user32, fg_hwnd=0)),
        ]
        pg_mod = getattr(self.hb, "privacy_guard", None)
        if pg_mod is not None:
            self._patchers.extend([
                mock.patch.object(pg_mod, "get_window_info", side_effect=_default_offline_window_info),
                mock.patch.object(pg_mod, "enum_visible_windows", return_value=[]),
            ])
        for p in self._patchers:
            p.start()

    def tearDown(self):
        for p in reversed(getattr(self, "_patchers", [])):
            p.stop()

    def test_01_syntax_and_import(self):
        with tempfile.TemporaryDirectory() as td:
            for p in (ONLINE_BRIDGE, WORKSPACE_BRIDGE, FAST_GUI):
                with open(p, "r", encoding="utf-8") as f:
                    ast.parse(f.read(), filename=p)
                cfile = os.path.join(td, os.path.basename(p) + "c")
                py_compile.compile(p, cfile=cfile, doraise=True)
        self.assertTrue(callable(self.hb.shot_grid))
        self.assertTrue(callable(self.hb.batch))
        self.assertTrue(callable(self.hb.drag_xy))
        self.assertTrue(callable(self.hb.move_xy))
        self.assertTrue(callable(self.hb.scroll))

    def test_02_shot_grid_2560x1440_nonzero_origin(self):
        from PIL import Image
        created = []

        def fake_grab(hwnd, region, printwindow, desktop):
            p = _make_temp_png(2560, 1440, (24, 48, 72))
            created.append(p)
            return p, 530, 30

        with mock.patch.object(self.hb.uia, "_grab", side_effect=fake_grab):
            res = self.hb.shot_grid({
                "hwnd": 0, "max_width": 1280, "grid_step": 100,
                "format": "jpeg", "quality": 78, "label_every": 200,
            })

        self.assertTrue(res["ok"])
        self.assertEqual(res["origin"], [530, 30])
        self.assertEqual(res["orig_size"], [2560, 1440])
        self.assertEqual(res["scaled_size"], [1280, 720])
        self.assertAlmostEqual(res["scale"], 0.5, places=6)
        self.assertEqual(res["format"], "jpeg")
        self.assertEqual(res["grid_step"], 100)
        self.assertEqual(len(created), 1)
        self.assertFalse(os.path.exists(created[0]), "temp grab file should be cleaned up")

        raw = base64.b64decode(res["img_b64"])
        self.assertEqual(res["bytes"], len(raw))
        self.assertGreater(len(raw), 1000)
        self.assertTrue(raw.startswith(b"\xff\xd8\xff"), "expected JPEG magic bytes")

        img = Image.open(io.BytesIO(raw))
        self.assertEqual(img.size, (1280, 720))

        # Verify grid lines and top/left coordinate tag pixels actually changed from solid base
        base_rgb = (24, 48, 72)
        def _dist(px):
            return sum(abs(a - b) for a, b in zip(px, base_rgb))

        # Vertical grid line at px=200 -> sx=100 (away from edge tags at y=360)
        self.assertGreater(_dist(img.getpixel((100, 360))), 20)
        # Origin tag area near top-left
        top_left_diffs = sum(1 for x in range(2, 40) for y in range(2, 16) if _dist(img.getpixel((x, y))) > 30)
        self.assertGreater(top_left_diffs, 20)
        # Top edge label near px=400 -> sx=200
        top_lbl_diffs = sum(1 for x in range(195, 240) for y in range(2, 16) if _dist(img.getpixel((x, y))) > 30)
        self.assertGreater(top_lbl_diffs, 20)
        # Left edge label near py=400 -> sy=200
        left_lbl_diffs = sum(1 for x in range(2, 36) for y in range(195, 220) if _dist(img.getpixel((x, y))) > 30)
        self.assertGreater(left_lbl_diffs, 20)

    def test_03_shot_grid_png_and_no_upscale(self):
        from PIL import Image

        def fake_grab(hwnd, region, printwindow, desktop):
            p = _make_temp_png(640, 480, (40, 40, 40))
            return p, 0, 0

        with mock.patch.object(self.hb.uia, "_grab", side_effect=fake_grab):
            res = self.hb.shot_grid({"max_width": 1280, "format": "png", "grid_step": 100})

        self.assertTrue(res["ok"])
        self.assertEqual(res["format"], "png")
        self.assertEqual(res["orig_size"], [640, 480])
        self.assertEqual(res["scaled_size"], [640, 480])
        self.assertAlmostEqual(res["scale"], 1.0, places=6)
        raw = base64.b64decode(res["img_b64"])
        self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(Image.open(io.BytesIO(raw)).size, (640, 480))

    def test_04_drag_xy_and_scroll(self):
        events = []

        class FakeUser32:
            def SetCursorPos(self, x, y):
                events.append(("move", x, y))

            def mouse_event(self, flags, dx, dy, data, extra):
                events.append(("mouse", flags, data))

        with mock.patch.object(self.hb, "user32", FakeUser32()), \
             mock.patch.object(self.hb.time, "sleep", side_effect=lambda s: events.append(("sleep", round(s, 4)))):
            r_drag = self.hb.drag_xy(100, 200, 300, 400, button="left", steps=4, duration_ms=80)
            self.assertTrue(r_drag["ok"])
            self.assertEqual(r_drag["steps"], 4)
            self.assertEqual(events[0], ("move", 100, 200))
            self.assertEqual(events[2], ("mouse", 0x0002, 0))
            moves_during = [e for e in events if e[0] == "move"]
            self.assertEqual(moves_during, [
                ("move", 100, 200),
                ("move", 150, 250),
                ("move", 200, 300),
                ("move", 250, 350),
                ("move", 300, 400),
            ])
            self.assertEqual(events[-1], ("mouse", 0x0004, 0))

            events.clear()
            r_scroll_plain = self.hb.scroll(-120)
            self.assertEqual(r_scroll_plain, {"ok": True, "delta": -120})
            self.assertEqual(events, [("mouse", 0x0800, -120)])

            events.clear()
            r_scroll_xy = self.hb.scroll(120, x=500, y=600)
            self.assertEqual(r_scroll_xy, {"ok": True, "delta": 120, "x": 500, "y": 600})
            self.assertEqual(events, [("move", 500, 600), ("sleep", 0.02), ("mouse", 0x0800, 120)])

    def test_05_batch_all_ops_and_wait_clamp(self):
        trace = []
        sleeps = []

        class FakeUser32:
            def GetForegroundWindow(self):
                return 777

            def ShowWindow(self, h, n):
                trace.append(("show", h, n))

            def keybd_event(self, *a):
                pass

            def SetForegroundWindow(self, h):
                trace.append(("setfg", h))
                return 1

            def SetCursorPos(self, x, y):
                trace.append(("pos", x, y))

            def mouse_event(self, flags, dx, dy, data, extra):
                trace.append(("me", flags, data))

        steps = [
            {"op": "activate", "hwnd": 777},
            {"op": "move_xy", "x": 10, "y": 20},
            {"op": "click_xy", "x": 30, "y": 40, "button": "left"},
            {"op": "drag_xy", "x1": 10, "y1": 10, "x2": 50, "y2": 50, "steps": 2, "duration_ms": 0},
            {"op": "scroll", "delta": -120, "x": 60, "y": 70},
            {"op": "text", "text": "hi"},
            {"op": "chord", "chord": "ctrl+a"},
            {"op": "chords", "chords": ["ctrl+c", "ctrl+v"]},
            {"op": "wait", "ms": -50},
            {"op": "wait", "ms": 99999},
            {"op": "ui_click", "hwnd": 777, "index": 3},
            {"op": "ui_set", "hwnd": 777, "index": 4, "text": "abc"},
        ]

        def _fake_wait_int(ms):
            sleeps.append(round(float(ms) / 1000.0, 4))
            return False

        patches = [
            mock.patch.object(self.hb, "user32", FakeUser32()),
            mock.patch.object(self.hb, "send_text", side_effect=lambda t: (trace.append(("text", t)), len(t))[1]),
            mock.patch.object(self.hb, "send_chord", side_effect=lambda c: (trace.append(("chord", c)), 2)[1]),
            mock.patch.object(self.hb.time, "sleep", side_effect=lambda s: sleeps.append(round(s, 4))),
        ]
        if hasattr(self.hb, "TAKEOVER"):
            patches.append(mock.patch.object(self.hb.TAKEOVER, "wait_interruptible", side_effect=_fake_wait_int))
        if hasattr(self.hb, "bg_input"):
            patches.append(mock.patch.object(
                self.hb.bg_input,
                "brief_focus",
                side_effect=lambda h, **kw: (trace.append(("setfg", h)), {"ok": True, "hwnd": int(h)})[1],
            ))
        with patches[0], patches[1], patches[2], patches[3]:
            import contextlib
            with contextlib.ExitStack() as stack:
                for p in patches[4:]:
                    stack.enter_context(p)
                res = self.hb.batch({"steps": steps, "expect_fg_hwnd": 777, "stop_on_error": True})

        self.assertTrue(res["ok"])
        self.assertEqual(res["completed"], len(steps))
        self.assertEqual(res["total"], len(steps))
        self.assertIsNone(res["aborted_reason"])
        self.assertEqual([r["op"] for r in res["results"]], [s["op"] for s in steps])
        self.assertEqual(res["results"][8]["result"]["ms"], 0)
        self.assertEqual(res["results"][9]["result"]["ms"], 10000)
        self.assertIn(10.0, sleeps)
        self.assertTrue(any(t == ("text", "hi") for t in trace))
        self.assertEqual([t[1] for t in trace if t[0] == "chord"], ["ctrl+a", "ctrl+c", "ctrl+v"])

    def test_06_batch_stop_on_error_and_too_many_steps(self):
        too_many = self.hb.batch({"steps": [{"op": "wait", "ms": 0}] * 31})
        self.assertFalse(too_many["ok"])
        self.assertEqual(too_many["aborted_reason"], "too_many_steps")
        self.assertEqual(too_many["total"], 31)

        with mock.patch.object(self.hb.time, "sleep", return_value=None):
            stopped = self.hb.batch({
                "steps": [
                    {"op": "wait", "ms": 0},
                    {"op": "no_such_op"},
                    {"op": "wait", "ms": 0},
                ],
                "stop_on_error": True,
            })
            self.assertFalse(stopped["ok"])
            self.assertEqual(stopped["completed"], 1)
            self.assertEqual(len(stopped["results"]), 2)
            self.assertEqual(stopped["aborted_reason"], "unknown_op")

            cont = self.hb.batch({
                "steps": [
                    {"op": "wait", "ms": 0},
                    {"op": "no_such_op"},
                    {"op": "wait", "ms": 0},
                ],
                "stop_on_error": False,
            })
            self.assertFalse(cont["ok"])
            self.assertEqual(cont["completed"], 2)
            self.assertEqual(len(cont["results"]), 3)
            self.assertIsNone(cont["aborted_reason"])

    def test_07_batch_expect_fg_abort_and_return_shot_grid(self):
        fg_seq = iter([1001, 2002])

        class FakeUser32:
            def GetForegroundWindow(self):
                return next(fg_seq)

            def SetCursorPos(self, x, y):
                pass

            def mouse_event(self, *a):
                pass

        def fake_grab(hwnd, region, printwindow, desktop):
            return _make_temp_png(1600, 900, (50, 50, 50)), 10, 20

        with mock.patch.object(self.hb, "user32", FakeUser32()), \
             mock.patch.object(self.hb.uia, "_grab", side_effect=fake_grab), \
             mock.patch.object(self.hb.time, "sleep", return_value=None):
            res = self.hb.batch({
                "steps": [
                    {"op": "click_xy", "x": 100, "y": 100},
                    {"op": "click_xy", "x": 200, "y": 200},
                ],
                "expect_fg_hwnd": 1001,
                "return_shot_grid": True,
                "shot_args": {"max_width": 800, "grid_step": 100},
            })

        self.assertFalse(res["ok"])
        self.assertEqual(res["completed"], 1)
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["aborted_reason"], "fg_changed")
        self.assertIn("shot_grid", res)
        self.assertTrue(res["shot_grid"]["ok"])
        self.assertEqual(res["shot_grid"]["origin"], [10, 20])
        self.assertEqual(res["shot_grid"]["scaled_size"], [800, 450])

    def test_08_http_and_fast_gui_cli(self):
        old_token = self.hb.TOKEN
        old_allowed = self.hb.ALLOWED
        self.hb.TOKEN = "dummy-ephemeral-token-only"
        self.hb.ALLOWED = {"127.0.0.1", "::1"}

        def fake_grab(hwnd, region, printwindow, desktop):
            return _make_temp_png(1920, 1080, (30, 60, 90)), 100, 50

        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.hb.Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            env = os.environ.copy()
            env["UIA_BRIDGE_BASE"] = f"http://127.0.0.1:{port}"
            env["UIA_BRIDGE_TOKEN"] = "dummy-ephemeral-token-only"
            env["PYTHONIOENCODING"] = "utf-8"
            with tempfile.TemporaryDirectory() as td, \
                 mock.patch.object(self.hb.uia, "_grab", side_effect=fake_grab), \
                 mock.patch.object(self.hb.time, "sleep", return_value=None):
                p_h = subprocess.run([PYTHON_EXE, FAST_GUI, "health"], env=env, capture_output=True, text=True, encoding="utf-8", check=True)
                h = json.loads(p_h.stdout)
                self.assertTrue(h["ok"])
                for _feat in ("batch", "shot_grid", "drag_xy"):
                    self.assertIn(_feat, h["features"])

                out_sg = os.path.join(td, "grid.jpg")
                p_sg = subprocess.run(
                    [PYTHON_EXE, FAST_GUI, "shot-grid", "--out", out_sg, "--max-width", "1280", "--grid-step", "100"],
                    env=env, capture_output=True, text=True, encoding="utf-8", check=True,
                )
                sg_meta = json.loads(p_sg.stdout)
                self.assertTrue(sg_meta["ok"])
                self.assertNotIn("img_b64", p_sg.stdout)
                self.assertEqual(sg_meta["origin"], [100, 50])
                self.assertEqual(sg_meta["scaled_size"], [1280, 720])
                self.assertTrue(os.path.isfile(out_sg))
                with open(out_sg, "rb") as f:
                    self.assertTrue(f.read(3) == b"\xff\xd8\xff")

                out_b = os.path.join(td, "after.jpg")
                steps_json = json.dumps([{"op": "wait", "ms": 0}, {"op": "wait", "ms": 0}])
                p_b = subprocess.run(
                    [PYTHON_EXE, FAST_GUI, "batch", "--steps-json", steps_json, "--return-shot-out", out_b],
                    env=env, capture_output=True, text=True, encoding="utf-8", check=True,
                )
                b_meta = json.loads(p_b.stdout)
                self.assertTrue(b_meta["ok"])
                self.assertEqual(b_meta["completed"], 2)
                self.assertNotIn("img_b64", p_b.stdout)
                self.assertTrue(os.path.isfile(out_b))
                self.assertEqual(b_meta["shot_grid"]["out"], os.path.abspath(out_b))
        finally:
            srv.shutdown()
            srv.server_close()
            self.hb.TOKEN = old_token
            self.hb.ALLOWED = old_allowed

    def test_09_server_is_locked_live_and_mocked(self):
        if not ONLINE_SERVER or not os.path.isfile(ONLINE_SERVER):
            self.skipTest("optional external server.py not set (UIA_SERVER_PY)")
        with open(ONLINE_SERVER, "r", encoding="utf-8") as f:
            ast.parse(f.read(), filename=ONLINE_SERVER)
        py_compile.compile(ONLINE_SERVER, doraise=True)

        spec = importlib.util.spec_from_file_location("server_test_mod", ONLINE_SERVER)
        srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(srv)

        # Live unlocked desktop must report False (not handle-comparison false positive)
        self.assertIs(srv._is_locked(), False)

        # Mocked desktop states
        def _run_case(handle_val, info_ok, desk_name):
            closed = []

            class FakeUser32:
                def OpenInputDesktop(self, flags, inherit, access):
                    return handle_val

                def GetUserObjectInformationW(self, h, idx, buf, length, needed):
                    if not info_ok:
                        return 0
                    buf.value = desk_name
                    return 1

                def CloseDesktop(self, h):
                    closed.append(h)
                    return 1

            with mock.patch.object(srv, "_user32", FakeUser32()):
                locked = srv._is_locked()
            return locked, closed

        self.assertEqual(_run_case(0, True, "Default"), (True, []))
        self.assertEqual(_run_case(123, True, "Winlogon"), (True, [123]))
        self.assertEqual(_run_case(124, True, "Screen-saver"), (True, [124]))
        self.assertEqual(_run_case(125, False, "Default"), (True, [125]))
        self.assertEqual(_run_case(126, True, "Default"), (False, [126]))

    def test_10_bridge_client_get_bridge_shot_paths(self):
        old_token = self.hb.TOKEN
        old_allowed = self.hb.ALLOWED
        self.hb.TOKEN = "dummy-ephemeral-token-only"
        self.hb.ALLOWED = {"127.0.0.1", "::1"}

        def fake_grab(hwnd, region, printwindow, desktop):
            return _make_temp_png(320, 200, (12, 34, 56)), 0, 0

        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.hb.Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td, \
                 mock.patch.object(self.hb.uia, "_grab", side_effect=fake_grab):
                abs_existing = os.path.join(td, "abs_shot.png")
                abs_nested = os.path.join(td, "nested", "dir", "abs_nested.png")
                rel_plain = "rel_shot.png"
                rel_sub = os.path.join("rel_sub", "shot2.png")

                ps_cmd = (
                    "$ErrorActionPreference='Stop';"
                    "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
                    f"Set-Location -LiteralPath '{td}';"
                    f". '{BRIDGE_CLIENT_PS1}';"
                    "$script:BridgeToken='dummy-ephemeral-token-only';"
                    f"$script:BridgeBase='http://127.0.0.1:{port}';"
                    f"$p1 = Get-BridgeShot -OutFile '{abs_existing}' | Select-Object -Last 1;"
                    f"$p2 = Get-BridgeShot -OutFile '{abs_nested}' | Select-Object -Last 1;"
                    f"$p3 = Get-BridgeShot -OutFile '{rel_plain}' | Select-Object -Last 1;"
                    f"$p4 = Get-BridgeShot -OutFile '{rel_sub}' | Select-Object -Last 1;"
                    "Write-Output (@($p1,$p2,$p3,$p4) | ConvertTo-Json -Compress)"
                )
                proc = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
                expected = [
                    abs_existing,
                    abs_nested,
                    os.path.join(td, rel_plain),
                    os.path.join(td, rel_sub),
                ]
                for ep in expected:
                    self.assertTrue(os.path.isfile(ep), f"missing output file: {ep}\nstdout={proc.stdout}")
                    with open(ep, "rb") as f:
                        self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n", f"bad PNG magic: {ep}")
        finally:
            srv.shutdown()
            srv.server_close()
            self.hb.TOKEN = old_token
            self.hb.ALLOWED = old_allowed

    def test_11_vision_recognize_and_pipeline_graceful_degradation(self):
        if not VISION_RECOGNIZE_PY or not os.path.isfile(VISION_RECOGNIZE_PY):
            self.skipTest("optional external vision-recognize.py not set")
        with open(VISION_RECOGNIZE_PY, "r", encoding="utf-8") as f:
            ast.parse(f.read(), filename=VISION_RECOGNIZE_PY)
        py_compile.compile(VISION_RECOGNIZE_PY, doraise=True)

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"

        with tempfile.TemporaryDirectory() as td:
            img_p = _make_temp_png(320, 200, (10, 20, 30))
            try:
                out1 = os.path.join(td, "vis_fast.json")
                p1 = subprocess.run(
                    [PYTHON_EXE, VISION_RECOGNIZE_PY, "--offline", "--image", img_p,
                     "--target", "测试按钮", "--mode", "fast", "--save-dir", os.path.join(td, "s1"),
                     "--out", out1, "--json"],
                    env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                self.assertEqual(p1.returncode, 0, f"stderr={p1.stderr}\nstdout={p1.stdout}")
                j1 = json.loads(p1.stdout)
                self.assertIs(j1["ok"], False)
                self.assertIs(j1["degraded"], True)
                self.assertEqual(j1["error"], "grounding_models_retired")
                self.assertIn("/shot_grid", j1["hint"])
                self.assertIn("/batch", j1["hint"])
                self.assertIn("qwen3_2b", j1["available_models"])
                self.assertIn("paddle", j1["available_models"])

                out2 = os.path.join(td, "vis_auto.json")
                p2 = subprocess.run(
                    [PYTHON_EXE, VISION_RECOGNIZE_PY, "--offline", "--image", img_p,
                     "--target", "测试按钮", "--mode", "autonomous", "--strong-verify",
                     "--save-dir", os.path.join(td, "s2"), "--out", out2, "--json"],
                    env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                self.assertEqual(p2.returncode, 0, f"stderr={p2.stderr}\nstdout={p2.stdout}")
                j2 = json.loads(p2.stdout)
                self.assertIs(j2["ok"], False)
                self.assertIs(j2["degraded"], True)

                ps_vr = (
                    "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
                    f"& '{VISION_RECOGNIZE_PS1}' -Target '测试按钮' -Image '{img_p}' -Offline "
                    f"-SaveDir '{os.path.join(td, 's3')}' -Json"
                )
                p3 = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_vr],
                    env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                self.assertEqual(p3.returncode, 0, f"stderr={p3.stderr}\nstdout={p3.stdout}")
                j3 = json.loads(p3.stdout)
                self.assertIs(j3["degraded"], True)

                ps_pipe = (
                    "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
                    f"& '{PIPELINE_PS1}' -Model 'C:\\dsh\\models\\Qwen3-VL-8B-Instruct' "
                    f"-OutDir '{os.path.join(td, 'pipe')}' -NoBrain -Json; "
                    "exit $LASTEXITCODE"
                )
                p4 = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_pipe],
                    env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                self.assertIn(p4.returncode, (0, 5), f"rc={p4.returncode} stderr={p4.stderr}\nstdout={p4.stdout}")
                j4 = json.loads(p4.stdout)
                self.assertEqual(j4["model"], r"C:\dsh\models\Qwen3-VL-2B-Instruct")
                self.assertIsNotNone(j4["model_fallback"])
                self.assertEqual(j4["model_fallback"]["reason"], "retired_heavy_vision_model")
            finally:
                if os.path.exists(img_p):
                    os.remove(img_p)

    def test_12_ps1_utf8_bom_and_ast_parser(self):
        ps1_files = [p for p in (
            BRIDGE_CLIENT_PS1,
            VISION_RECOGNIZE_PS1,
            PIPELINE_PS1,
            FRAME_WATCH_PS1,
            PADDLE_OCR_PS1,
        ) if p and os.path.isfile(p)]
        for p in ps1_files:
            with open(p, "rb") as f:
                head = f.read(3)
            self.assertEqual(head, b"\xef\xbb\xbf", f"missing UTF-8 BOM: {p}")

        check_list = ",".join(f"'{p}'" for p in ps1_files)
        ps_cmd = (
            "$ErrorActionPreference='Stop';"
            f"$files=@({check_list});"
            "$bad=@();"
            "foreach($f in $files){"
            "$t=$null;$e=$null;"
            "[void][System.Management.Automation.Language.Parser]::ParseFile($f,[ref]$t,[ref]$e);"
            "if($e -and $e.Count -gt 0){$bad += \"$f ($($e.Count)): $($e[0].Message)\"}"
            "};"
            "if($bad.Count -gt 0){Write-Error ($bad -join '; '); exit 1};"
            "Write-Output 'AST_OK'"
        )
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
        self.assertIn("AST_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
