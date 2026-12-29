#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Offline unit tests for voice/instant_match.py bilingual desktop shortcuts."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from voice import instant_match as im


class TestVoiceInstantMatch(unittest.TestCase):
    def test_emergency_stop_confirm_cancel_and_resume(self):
        for phrase in ("急停", "立刻停下", "别动", "emergency stop", "stop"):
            m = im.match_instant(phrase)
            self.assertIsNotNone(m, phrase)
            self.assertEqual(m["kind"], "emergency_stop")

        self.assertEqual(im.match_instant("确认")["kind"], "confirm_high_risk")
        self.assertEqual(im.match_instant("confirm")["kind"], "confirm_high_risk")
        self.assertEqual(im.match_instant("取消")["kind"], "cancel_high_risk")
        self.assertEqual(im.match_instant("恢复执行")["kind"], "bridge_resume")
        self.assertEqual(im.match_instant("resume execution")["kind"], "bridge_resume")

    def test_audio_output_and_volume_shortcuts(self):
        self.assertEqual(im.match_instant("切音箱")["meta"]["target"], "toggle")
        self.assertEqual(im.match_instant("switch speaker")["meta"]["target"], "toggle")
        self.assertEqual(im.match_instant("切耳机")["meta"]["target"], "headphones")
        self.assertEqual(im.match_instant("切外放")["meta"]["target"], "speakers")
        self.assertEqual(im.match_instant("多音箱模式")["meta"]["target"], "multi")

        self.assertEqual(im.match_instant("静音")["meta"]["action"], "mute")
        self.assertEqual(im.match_instant("调大音量")["meta"]["action"], "up")
        self.assertEqual(im.match_instant("volume down 4")["meta"]["steps"], 4)
        v50 = im.match_instant("把音量调到 50%")
        self.assertEqual(v50["meta"]["action"], "set_pct")
        self.assertEqual(v50["meta"]["pct"], 50)

    def test_window_desktop_and_tab_disambiguation(self):
        self.assertEqual(im.match_instant("切回桌面")["kind"], "show_desktop")
        self.assertEqual(im.match_instant("show desktop")["kind"], "show_desktop")
        self.assertEqual(im.match_instant("切窗")["meta"]["mode"], "cycle")
        self.assertEqual(im.match_instant("switch window")["meta"]["mode"], "cycle")

        tgt = im.match_instant("切到记事本")
        self.assertEqual(tgt["kind"], "switch_window")
        self.assertEqual(tgt["meta"]["target"], "记事本")

        tgt_en = im.match_instant("switch to Notepad")
        self.assertEqual(tgt_en["kind"], "switch_window")
        self.assertEqual(tgt_en["meta"]["target"], "Notepad")

        # Must NOT steal tab shortcuts or proxy commands
        self.assertEqual(im.match_instant("切换到下一个标签页")["kind"], "next_tab")
        self.assertIsNone(im.match_instant("切到全局代理"))

    def test_paging_scrolling_repeat_and_direct_actions(self):
        p_down = im.match_instant("下一页")
        self.assertEqual(p_down["kind"], "scroll")
        self.assertEqual(p_down["meta"]["delta"], -1200)
        self.assertTrue(p_down["meta"]["page"])

        p_up = im.match_instant("page up")
        self.assertEqual(p_up["meta"]["delta"], 1200)

        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as tf:
            json.dump({"ts_ms": int(time.time() * 1000), "dir": "down", "notches": 4}, tf)
            last_file = tf.name
        try:
            rep = im.match_instant("再来一次", last_file=last_file)
            self.assertEqual(rep["kind"], "scroll")
            self.assertEqual(rep["meta"]["notches"], 4)
            more = im.match_instant("a little more", last_file=last_file)
            self.assertEqual(more["meta"]["notches"], 2)
        finally:
            os.remove(last_file)

        self.assertEqual(im.match_instant("按下 ctrl + s")["lines"], ["press ctrl+s"])
        self.assertEqual(im.match_instant('输入 "hello world"')["meta"]["text"], "hello world")
        self.assertEqual(im.match_instant("双击")["meta"]["button"], "double")
        self.assertEqual(im.match_instant("打开 notepad")["meta"]["target"], "notepad")

    def test_status_vram_and_custom_extra_rules(self):
        vram = im.match_instant("释放显存")
        self.assertEqual(vram["kind"], "release_vram")
        self.assertTrue(vram["high_risk"])

        st = im.match_instant("语音状态")
        self.assertEqual(st["kind"], "voice_vram_status")
        self.assertTrue(st["read_only"])

        custom = im.match_instant(
            "截图保存",
            extra_rules=[(r"^截图保存$", lambda _m: {"kind": "custom_shot", "lines": [], "fastpath": True, "meta": {}})],
        )
        self.assertEqual(custom["kind"], "custom_shot")


if __name__ == "__main__":
    unittest.main(verbosity=2)
