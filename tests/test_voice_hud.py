#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Offline unit tests for voice/voice_hud.py (no GUI window, no live 8792/8799 dependency)."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from voice import voice_hud as vh


class TestScreenOpsVoiceHud(unittest.TestCase):
    def test_window_style_contract_no_topmost_no_activate(self):
        c = vh.validate_window_contract()
        self.assertTrue(c["has_noactivate"])
        self.assertTrue(c["has_toolwindow"])
        self.assertTrue(c["has_layered"])
        self.assertFalse(c["has_topmost"], "WS_EX_TOPMOST must NOT be set")
        self.assertEqual(c["show_cmd"], vh.SW_SHOWNOACTIVATE)
        self.assertEqual(c["hide_cmd"], vh.SW_HIDE)
        self.assertEqual(c["mouse_activate_return"], vh.MA_NOACTIVATE)

    def test_relative_default_token_path_and_env_priority(self):
        self.assertFalse(os.path.isabs(vh.DEFAULT_BRIDGE_TOKEN_FILE))
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as tf:
            tf.write("dummy-file-tok-123\n")
            path = tf.name
        try:
            with mock.patch.dict(os.environ, {"BRIDGE_TOKEN": "dummy-env-tok-999", "SCREENOPS_TOKEN_FILE": path}, clear=False):
                self.assertEqual(vh.load_bridge_token(), "dummy-env-tok-999")
                self.assertEqual(vh.token_source_label(), "env:BRIDGE_TOKEN")
            with mock.patch.dict(os.environ, {"BRIDGE_TOKEN": "", "UIA_BRIDGE_TOKEN": "", "SCREENOPS_TOKEN_FILE": path}, clear=False):
                self.assertEqual(vh.load_bridge_token(), "dummy-file-tok-123")
                self.assertEqual(vh.token_source_label(), "env_file:SCREENOPS_TOKEN_FILE")
        finally:
            os.remove(path)

    def test_derive_all_5_states(self):
        self.assertEqual(vh.derive_hud_state(None, None, [])["key"], "idle")
        self.assertEqual(vh.derive_hud_state({"state": "minimal", "gaming": False}, {"busy": False}, [], mic_listening=True)["key"], "listening")
        self.assertEqual(vh.derive_hud_state({"state": "minimal", "gaming": False}, {"busy": True, "active_op": "batch"}, [])["key"], "executing")
        self.assertEqual(vh.derive_hud_state({"state": "minimal", "gaming": False}, {"busy": False, "takeover": {"paused": True, "reason": "voice_stop"}}, [])["key"], "stopped")
        self.assertEqual(vh.derive_hud_state({"state": "minimal", "gaming": True, "game_reason": "fullscreen:game.exe"}, {"busy": True}, [])["key"], "gaming")

    def test_auto_hide_idle_active_feedback_and_gaming_wake(self):
        ctrl = vh.HudVisibilityController(auto_hide=True, idle_hide_s=3.0)
        idle_snap = vh.derive_hud_state({"state": "minimal", "gaming": False}, {"busy": False}, [], now=10.0)
        self.assertEqual(ctrl.step(idle_snap, 10.0), vh.SW_SHOWNOACTIVATE)
        self.assertIsNone(ctrl.step(idle_snap, 12.9))
        self.assertEqual(ctrl.step(idle_snap, 13.0), vh.SW_HIDE)
        self.assertFalse(ctrl.visible)

        listen_snap = vh.derive_hud_state(
            {"state": "minimal", "gaming": False, "hud_event": {"seq": 1, "phase": "listening", "text": "录音中", "ts": 15.0}},
            {"busy": False},
            [],
            now=15.0,
        )
        self.assertEqual(ctrl.step(listen_snap, 15.0), vh.SW_SHOWNOACTIVATE)
        self.assertTrue(ctrl.visible)

        # Gaming hidden by default, 2.0s prompt on explicit voice wake
        g_ctrl = vh.HudVisibilityController(auto_hide=True, idle_hide_s=3.0)
        g_quiet = vh.derive_hud_state({"gaming": True, "game_reason": "cs2.exe"}, {"busy": False}, [], now=50.0)
        self.assertIsNone(g_ctrl.step(g_quiet, 50.0))
        self.assertFalse(g_ctrl.visible)

        g_wake = vh.derive_hud_state(
            {"gaming": True, "game_reason": "cs2.exe", "hud_event": {"seq": 2, "phase": "listening", "ts": 55.0}},
            {"busy": False},
            [],
            now=55.0,
        )
        self.assertIn("游戏静默中", g_wake["detail"])
        self.assertEqual(g_ctrl.step(g_wake, 55.0), vh.SW_SHOWNOACTIVATE)
        self.assertIsNone(g_ctrl.step(g_wake, 56.9))
        self.assertEqual(g_ctrl.step(g_quiet, 57.0), vh.SW_HIDE)
        self.assertFalse(g_ctrl.visible)

    def test_poller_and_dry_run_no_token_leak(self):
        seen_headers = {}

        class DaemonHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = json.dumps({"state": "minimal", "gaming": False}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class BridgeHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                seen_headers[self.path.split("?")[0]] = self.headers.get("X-Bridge-Token", "")
                payload = (
                    {"ok": True, "busy": True, "active_op": "click", "takeover": {"paused": False}}
                    if self.path.startswith("/state")
                    else {"ok": True, "events": [{"seq": 3, "type": "run_start"}], "last_seq": 3, "count": 1}
                )
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        d_srv = ThreadingHTTPServer(("127.0.0.1", 0), DaemonHandler)
        b_srv = ThreadingHTTPServer(("127.0.0.1", 0), BridgeHandler)
        threading.Thread(target=d_srv.serve_forever, daemon=True).start()
        threading.Thread(target=b_srv.serve_forever, daemon=True).start()
        try:
            with mock.patch.dict(os.environ, {"BRIDGE_TOKEN": "dummy-secret-value-do-not-print"}, clear=False):
                poller = vh.HudPoller(daemon_port=d_srv.server_address[1], bridge_port=b_srv.server_address[1])
                snap = poller.poll_once()
                self.assertEqual(snap["key"], "executing")
                self.assertEqual(seen_headers.get("/state"), "dummy-secret-value-do-not-print")

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = vh.main(["--dry-run", "--no-net"])
                out = buf.getvalue()
                self.assertEqual(rc, 0)
                self.assertNotIn("dummy-secret-value-do-not-print", out)
                parsed = json.loads(out)
                self.assertTrue(parsed["ok"])
                self.assertTrue(parsed["auto_hide"])
        finally:
            d_srv.shutdown()
            d_srv.server_close()
            b_srv.shutdown()
            b_srv.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
