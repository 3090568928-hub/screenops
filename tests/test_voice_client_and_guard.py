#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Offline unit tests for voice/bridge_v3_client.py and voice/safety_guard.py (no live 8792/8799)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from voice import bridge_v3_client as bvc
from voice import safety_guard as sg


class FakeClock:
    def __init__(self, start: float = 100.0):
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, delta_s: float) -> None:
        self.t += float(delta_s)


class MockBridgeServer:
    def __init__(self, expected_token: str):
        self.expected_token = expected_token
        self.lock = threading.Lock()
        self.busy = False
        self.paused = False
        self.state_delay_s = 0.0
        self.echo_token_on_error = False
        self.events: list[dict] = []
        self.seq = 0
        self.calls: list[dict] = []
        self._srv: ThreadingHTTPServer | None = None

    def push_event(self, ev_type: str, data: dict | None = None) -> None:
        with self.lock:
            self.seq += 1
            self.events.append({"seq": self.seq, "type": ev_type, "data": data or {}})

    def start(self) -> str:
        owner = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, code: int, obj: dict) -> None:
                raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(raw)
                except OSError:
                    pass

            def _handle(self, method: str) -> None:
                parsed = urlparse(self.path)
                path = parsed.path
                qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode("utf-8")) if (method == "POST" and n > 0) else {}
                tok = self.headers.get("X-Bridge-Token", "")
                if tok != owner.expected_token:
                    err = "unauthorized got=" + tok if owner.echo_token_on_error else "unauthorized"
                    self._send(401, {"ok": False, "error": err})
                    return

                with owner.lock:
                    owner.calls.append({"method": method, "path": path, "qs": qs, "body": body})
                    delay = owner.state_delay_s if path == "/state" else 0.0
                if delay > 0:
                    time.sleep(delay)

                if path == "/state":
                    with owner.lock:
                        payload = {
                            "ok": True,
                            "busy": owner.busy,
                            "active_op": "batch" if owner.busy else None,
                            "takeover": {"paused": owner.paused, "reason": "api_stop" if owner.paused else None},
                            "event_seq": owner.seq,
                        }
                    self._send(200, payload)
                    return

                if path == "/stop":
                    reason = str(body.get("reason") or "voice_stop")
                    with owner.lock:
                        was_busy = owner.busy
                        owner.busy = False
                        owner.paused = True
                    owner.push_event("takeover_stop", {"reason": reason})
                    self._send(200, {"ok": True, "stopped": was_busy, "reason": reason})
                    return

                if path == "/resume":
                    with owner.lock:
                        cleared = owner.paused
                        owner.paused = False
                    self._send(200, {"ok": True, "cleared": cleared, "takeover": {"paused": False}})
                    return

                if path == "/events":
                    since = int(qs.get("since") or 0)
                    limit = int(qs.get("limit") or 100)
                    with owner.lock:
                        evs = [e for e in owner.events if e["seq"] > since][:limit]
                        lseq = owner.seq
                    self._send(200, {"ok": True, "events": evs, "last_seq": lseq, "count": len(evs)})
                    return

                if path == "/fail_leak":
                    self._send(500, {"ok": False, "error": "boom X-Bridge-Token=" + owner.expected_token})
                    return

                self._send(404, {"ok": False, "error": "not_found"})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self._srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        host, port = self._srv.server_address
        return f"http://{host}:{port}"

    def stop(self) -> None:
        if self._srv is not None:
            self._srv.shutdown()
            self._srv.server_close()

    def count_calls(self, path: str) -> int:
        with self.lock:
            return sum(1 for c in self.calls if c["path"] == path)


class TestBridgeV3ClientAndSafetyGuard(unittest.TestCase):
    DUMMY_SECRET = "dummy-ephemeral-secret-998877"

    def setUp(self):
        self.mock_srv = MockBridgeServer(self.DUMMY_SECRET)
        self.base_url = self.mock_srv.start()
        self.client = bvc.BridgeV3Client(
            base_url=self.base_url,
            token=self.DUMMY_SECRET,
            default_timeout_ms=100,
            events_timeout_ms=500,
        )

    def tearDown(self):
        self.mock_srv.stop()

    def test_token_priority_and_relative_default(self):
        self.assertFalse(os.path.isabs(bvc.DEFAULT_TOKEN_FILE))
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as tf:
            tf.write("dummy-file-token-abc\n")
            tf_path = tf.name
        try:
            self.assertEqual(
                bvc.load_bridge_token(env={"BRIDGE_TOKEN": "dummy-env-tok-1", "SCREENOPS_TOKEN_FILE": tf_path}),
                "dummy-env-tok-1",
            )
            self.assertEqual(
                bvc.load_bridge_token(env={"SCREENOPS_TOKEN_FILE": tf_path}),
                "dummy-file-token-abc",
            )
        finally:
            os.remove(tf_path)

    def test_non_loopback_rejected_and_zero_secret_leak(self):
        remote = bvc.BridgeV3Client(base_url="http://198.51.100.10:8799", token=self.DUMMY_SECRET)
        r = remote.state()
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], "non_loopback_host")

        self.mock_srv.echo_token_on_error = True
        buf_out = io.StringIO()
        with contextlib.redirect_stdout(buf_out):
            blobs = [
                repr(self.client),
                str(self.client),
                repr(self.client._secret),
                str(self.client._secret),
                json.dumps(self.client.state()),
                json.dumps(self.client.stop()),
                json.dumps(self.client.resume()),
                json.dumps(self.client.events()),
                json.dumps(self.client.get_json("/fail_leak")),
            ]
            bad = bvc.BridgeV3Client(base_url=self.base_url, token=self.DUMMY_SECRET + "-wrong")
            blobs.append(json.dumps(bad.state()))
        combined = "\n".join(blobs + [buf_out.getvalue()])
        self.assertNotIn(self.DUMMY_SECRET, combined)

    def test_guarded_resume_only_calls_post_when_paused(self):
        self.mock_srv.paused = False
        r1 = self.client.resume(timeout_ms=100, state_timeout_ms=100)
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["resumed"])
        self.assertTrue(r1["skipped"])
        self.assertEqual(self.mock_srv.count_calls("/resume"), 0)

        self.mock_srv.paused = True
        r2 = self.client.resume(timeout_ms=100, state_timeout_ms=100)
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["resumed"])
        self.assertTrue(r2["cleared"])
        self.assertEqual(self.mock_srv.count_calls("/resume"), 1)

        # Timeout on /state -> must NOT call /resume
        self.mock_srv.paused = True
        self.mock_srv.state_delay_s = 0.15
        r3 = self.client.resume(timeout_ms=100, state_timeout_ms=30)
        self.assertFalse(r3["ok"])
        self.assertFalse(r3["resumed"])
        self.assertEqual(r3["reason"], "state_unavailable")
        self.assertEqual(self.mock_srv.count_calls("/resume"), 1)

    def test_safety_guard_fullscreen_and_shell_exemption(self):
        fg = {
            "hwnd": 2001,
            "class_name": "UnrealWindow",
            "title": "Game",
            "process": "app.exe",
            "rect": [0, 0, 1920, 1080],
            "monitor_rect": [0, 0, 1920, 1080],
            "is_desktop": False,
            "is_shell": False,
            "is_game": False,
        }
        guard = sg.SafetyGuard(foreground_provider=lambda: dict(fg))
        res = guard.check_action_in_fullscreen("click")
        self.assertFalse(res["allowed"])
        self.assertTrue(res["announce_only"])
        self.assertTrue(guard.check_action_in_fullscreen("voice_vram_status")["allowed"])

        # Desktop/Shell covering monitor is NOT blocked
        fg.update({"class_name": "Progman", "is_desktop": True, "is_shell": True})
        self.assertTrue(guard.check_action_in_fullscreen("click")["allowed"])

    def test_high_risk_two_step_confirm_timeout_and_proxy_hard_deny(self):
        clk = FakeClock(500.0)
        guard = sg.SafetyGuard(clock=clk, confirm_timeout_s=8.0)

        # Proxy / VPN commands always hard-denied even if confirmed
        for cmd in ("切代理", "重启代理", "关闭系统代理", "switch proxy", "restart vpn"):
            d = guard.evaluate_command_risk(cmd)
            self.assertEqual(d["decision"], "deny", cmd)
            self.assertFalse(d["allow_confirm"])
            self.assertFalse(guard.has_pending())
        self.assertFalse(guard.confirm_pending()["confirmed"])

        # High-risk verb expires after > 8s
        r1 = guard.evaluate_command_risk("释放显存")
        self.assertEqual(r1["decision"], "confirm_required")
        clk.advance(8.5)
        exp = guard.confirm_pending()
        self.assertFalse(exp["confirmed"])
        self.assertEqual(exp["decision"], "expired")

        # Confirmed within 8s -> succeeds once
        r2 = guard.evaluate_command_risk("关机")
        self.assertEqual(r2["decision"], "confirm_required")
        clk.advance(3.0)
        ok = guard.confirm_pending()
        self.assertTrue(ok["confirmed"])
        self.assertEqual(ok["verb"], "关机")
        self.assertFalse(guard.confirm_pending()["confirmed"])

    def test_custom_policy_file_and_runtime_rule_extension(self):
        policy_obj = {
            "confirm_timeout_s": 5.0,
            "high_risk_verbs": [{"verb": "清空回收站", "pattern": r"清空回收站|empty\s+recycle"}],
            "hard_deny_patterns": [r"关闭防火墙|disable\s+firewall"],
            "game_patterns": [r"my_custom_sim\.exe"],
        }
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as tf:
            json.dump(policy_obj, tf, ensure_ascii=False)
            pfile = tf.name
        try:
            clk = FakeClock(10.0)
            fg = {"hwnd": 99, "class_name": "SimWnd", "process": "my_custom_sim.exe", "rect": [50, 50, 800, 600], "monitor_rect": [0, 0, 1920, 1080]}
            guard = sg.SafetyGuard.from_policy_file(pfile, clock=clk, foreground_provider=lambda: fg)
            self.assertEqual(guard.confirm_timeout_s, 5.0)
            self.assertEqual(guard.evaluate_command_risk("关闭防火墙")["decision"], "deny")
            self.assertEqual(guard.evaluate_command_risk("清空回收站")["decision"], "confirm_required")
            self.assertTrue(guard.check_fullscreen()["blocked"])
        finally:
            os.remove(pfile)

    def test_execution_budget_steps_and_duration_circuit_breaker(self):
        clk = FakeClock(1000.0)
        stops: list[str] = []
        guard = sg.SafetyGuard(clock=clk, max_steps=3, max_duration_s=10.0)

        b1 = guard.new_budget(stop_fn=lambda r: stops.append(r) or {"ok": True})
        for _ in range(3):
            self.assertTrue(b1.check_before_step()["allowed"])
            self.assertTrue(b1.record_step_done()["allowed"])
        fourth = b1.check_before_step()
        self.assertFalse(fourth["allowed"])
        self.assertEqual(fourth["reason"], "max_steps_exceeded")
        self.assertEqual(stops, ["max_steps_exceeded"])

        b2 = guard.new_budget(stop_fn=lambda r: stops.append(r) or {"ok": True})
        self.assertTrue(b2.check_before_step()["allowed"])
        clk.advance(10.5)
        over = b2.record_step_done()
        self.assertFalse(over["allowed"])
        self.assertEqual(over["reason"], "max_duration_exceeded")
        self.assertEqual(stops[-1], "max_duration_exceeded")

    def test_transcript_filter_rules(self):
        self.assertFalse(sg.filter_transcript("")["accepted"])
        self.assertEqual(sg.filter_transcript("  ，。！？ ")["reason"], "empty_after_punctuation")
        self.assertEqual(sg.filter_transcript("停。")["reason"], "too_short")
        self.assertEqual(sg.filter_transcript("切回桌面", confidence=0.45)["reason"], "low_confidence")
        self.assertTrue(sg.filter_transcript("切回桌面", confidence=None)["accepted"])
        self.assertTrue(sg.filter_transcript("切回桌面", confidence=0.88)["accepted"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
