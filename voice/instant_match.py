#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Bilingual (Chinese + English) instant desktop command matcher (pure Python stdlib).

Covers high-frequency low-latency voice shortcuts:
  - Emergency stop (/stop) & guarded resume / high-risk 2nd confirmation
  - Audio output switching (toggle / speakers / headphones / multi) & system volume
  - Window switching (cycle / named target / show desktop)
  - Page up/down, smooth scrolling, repeat ('again' / '再来一次'), and tab/browser chords
  - Direct keyboard chord ('press ...'), short text entry ('type ...'), pointer click, and open target
  - Extensible via optional `extra_rules` list
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable, Iterable, Optional

TRAD = str.maketrans({
    "頁": "页", "滾": "滚", "動": "动", "標": "标", "籤": "签", "縮": "缩", "點": "点", "擊": "击",
    "輸": "输", "開": "开", "銷": "销", "後": "后", "進": "进", "尋": "寻", "閱": "阅", "讀": "读",
    "選": "选", "擇": "择", "關": "关", "閉": "闭", "視": "视", "覽": "览", "換": "换", "這": "这",
    "來": "来", "記": "记", "憶": "忆", "錄": "录", "確": "确", "認": "认", "傳": "传", "刪": "删",
    "購": "购", "買": "买", "錢": "钱", "銀": "银", "寫": "写", "鍵": "键", "盤": "盘", "聲": "声",
    "畫": "画", "內": "内", "網": "网", "載": "载", "轉": "转", "號": "号", "碼": "码", "語": "语",
    "說": "说", "話": "话", "檔": "档", "夾": "夹", "資": "资", "體": "体", "釋": "释", "顯": "显",
    "機": "机", "啟": "启", "暫": "暂", "靜": "静", "響": "响", "調": "调", "態": "态", "狀": "状",
    "復": "复", "繼": "继", "續": "续", "殺": "杀", "無": "无", "雙": "双", "揚": "扬",
})

PAGE_NOTCHES = 10
KEY_NAMES = {
    "ctrl", "control", "alt", "shift", "win", "enter", "return", "tab", "esc", "escape",
    "backspace", "delete", "del", "space", "up", "down", "left", "right", "home", "end",
    "pgup", "pgdn", "insert", "ins", "capslock", "printscreen",
} | {"f%d" % i for i in range(1, 13)}
SINGLE_KEY = re.compile(r"^[a-z0-9=\-\[\];',./`\\]$")


def norm(raw: Any) -> str:
    t = ("" if raw is None else str(raw)).strip()
    t = re.sub(r"^(请帮我|请|帮我|麻烦你|麻烦)\s*", "", t)
    t = re.sub(r"(?i)^(please\s+|hey\s+screenops[,\s]+|screenops[,\s]+|can you\s+|could you\s+)+", "", t)
    t = t.translate(TRAD).strip()
    t = re.sub(r"[。！!?.？\s]+$", "", t)
    return t


def chord_ok(chord: str) -> bool:
    parts = [p.strip().lower() for p in chord.split("+") if p.strip()]
    if not parts or len(parts) > 4:
        return False
    for p in parts:
        if p in KEY_NAMES:
            continue
        if len(p) == 1 and SINGLE_KEY.match(p):
            continue
        return False
    return True


def scroll(dir_: str, notches: int, page: bool = False) -> dict[str, Any]:
    notches = max(1, min(30, int(notches)))
    dy = notches * 120
    delta = -dy if dir_ == "down" else dy
    return {
        "kind": "scroll",
        "lines": ["scroll 0 0 0 %d" % delta],
        "fastpath": True,
        "meta": {"dir": dir_, "notches": notches, "delta": delta, "page": page},
    }


def shortcut(chord: str, kind: str) -> dict[str, Any]:
    return {"kind": kind, "lines": ["press " + chord], "fastpath": True, "meta": {"chord": chord}}


def scroll_amount(rest: str) -> tuple[Optional[int], Optional[bool]]:
    r = rest.strip()
    if not r:
        return 3, False
    r = re.sub(r"^[的地得]\s*", "", r)
    if re.match(r"^(一下|一点|一点点|一些|一小点|一点点儿|a\s+little\s+bit|a\s+little|a\s+bit|slightly)$", r, re.I):
        return 1, False
    if re.match(r"^(很多|一大截|一大堆|一大段|a\s+lot)$", r, re.I):
        return 6, False
    if re.match(r"^(一页|1页|整页|一屏|一整页|一满页|a\s+page|one\s+page|page)$", r, re.I):
        return PAGE_NOTCHES, True
    if re.match(r"^(半页|半屏|half\s+a\s+page|half\s+page)$", r, re.I):
        return round(PAGE_NOTCHES / 2), True
    m = re.match(r"^(\d{1,2})\s*(页|pages?)$", r, re.I)
    if m:
        return int(m.group(1)) * PAGE_NOTCHES, True
    m = re.match(r"^(\d{1,3})\s*(次|行|格|下|notches?|lines?|steps?)$", r, re.I)
    if m:
        return int(m.group(1)), False
    m = re.match(r"^(\d{1,3})$", r)
    if m:
        return int(m.group(1)), False
    return None, None


def match_instant(
    raw: Any,
    last_file: str = "",
    repeat_window_s: int = 15,
    extra_rules: Optional[Iterable[tuple[Any, Callable[[re.Match[str]], dict[str, Any]]]]] = None,
) -> Optional[dict[str, Any]]:
    t = norm(raw)
    if not t:
        return None
    low = t.lower()

    # Optional user-supplied custom rules evaluated first
    if extra_rules:
        for pat, builder in extra_rules:
            rx = pat if isinstance(pat, re.Pattern) else re.compile(str(pat), re.I)
            m_ext = rx.match(t)
            if m_ext:
                return builder(m_ext)

    # 1. Emergency stop -> POST 127.0.0.1:8799/stop
    if re.match(
        r"^(急停|紧急停止|停下|停一下|停止|立刻停止|马上停止|立刻停下|马上停下|别动|不要动|住手|停手|全部停止|暂停操作|"
        r"stop|emergency\s+stop|halt|abort|freeze)$",
        low,
    ):
        return {
            "kind": "emergency_stop",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "stop", "reason": "voice_instant_stop"},
        }

    # 2. High-risk 2nd confirmation / cancel / guarded resume
    if re.match(r"^(确认|确认执行|确定|确定执行|我确认|是的确认|执行确认|confirm|confirm\s+execution)$", low):
        return {
            "kind": "confirm_high_risk",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "confirm"},
        }
    if re.match(r"^(取消|取消操作|取消执行|算了|不用了|不要执行|cancel|cancel\s+action)$", low):
        return {
            "kind": "cancel_high_risk",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "cancel"},
        }
    if re.match(r"^(恢复执行|恢复操作|继续执行|resume|resume\s+execution|continue\s+execution)$", low):
        return {
            "kind": "bridge_resume",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "resume"},
        }

    # 3. Release heavy voice VRAM -> high-risk (requires 2nd confirmation)
    if re.match(
        r"^(释放显存|清理显存|清空显存|卸掉大模型|卸载大模型|停重型语音|停止重型语音|停掉重型语音|关闭重型语音|释放gpu|释放显卡|"
        r"release\s+vram|free\s+vram|stop\s+heavy\s+models?)$",
        low,
    ):
        return {
            "kind": "release_vram",
            "lines": [],
            "fastpath": False,
            "high_risk": True,
            "meta": {"action": "release_vram", "protected": ["external_gpu_workloads"]},
        }

    # 4. Read-only voice / VRAM status
    if re.match(
        r"^(查语音|查一下语音|查看语音|语音状态|查语音状态|查看语音状态|语音服务状态|查显存|查一下显存|查看显存|显存状态|"
        r"查显存状态|查看显存状态|查语音显存|查语音和显存|语音显存状态|语音和显存状态|查模型状态|模型状态|"
        r"voice\s+status|vram\s+status|check\s+voice\s+status)$",
        low,
    ):
        return {
            "kind": "voice_vram_status",
            "lines": [],
            "fastpath": True,
            "read_only": True,
            "meta": {"action": "status"},
        }

    # 5. Generalized audio output switching (headphones / speakers / multi / toggle)
    if re.match(r"^(切耳机|切换耳机|切到耳机|耳机模式|用耳机|switch\s+to\s+headphones?|headset\s+mode)$", low):
        return {
            "kind": "speaker_switch",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "switch_speaker", "target": "headphones"},
        }
    if re.match(r"^(切外放|切换外放|切到外放|外放模式|扬声器模式|切到扬声器|switch\s+to\s+speakers?|speaker\s+mode)$", low):
        return {
            "kind": "speaker_switch",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "switch_speaker", "target": "speakers"},
        }
    if re.match(r"^(多音箱模式|切换多音箱|切到多音箱|开启多音箱|multi[\s-]?speaker\s+mode)$", low):
        return {
            "kind": "speaker_switch",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "switch_speaker", "target": "multi"},
        }
    if re.match(r"^(切音箱|切换音箱|换音箱|换个音箱|切换扬声器|切扬声器|切换音频输出|switch\s+speaker|toggle\s+audio)$", low):
        return {
            "kind": "speaker_switch",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "switch_speaker", "target": "toggle"},
        }

    # 6. System volume adjustment
    if re.match(r"^(静音|一键静音|关闭声音|关声音|取消静音|解除静音|打开声音|音量静音|mute|unmute|toggle\s+mute)$", low):
        return {
            "kind": "volume",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "mute", "steps": 1, "pct": None},
        }
    m = re.match(r"^(?:(?:把)?音量(?:调到|设到|设为|调成|设置为)|set\s+volume(?:\s+to)?)\s*(\d{1,3})\s*%?$", low)
    if m:
        pct = max(0, min(100, int(m.group(1))))
        return {
            "kind": "volume",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "set_pct", "steps": 0, "pct": pct},
        }
    m = re.match(
        r"^(?:调大音量|音量调大|加大音量|音量加大|调高音量|音量调高|提高音量|声音调大|声音大一点|大声一点|大声点|音量大一点|"
        r"音量加(?:\s*(\d{1,2}))?|volume\s+up(?:\s+(\d{1,2}))?|louder)$",
        low,
    )
    if m:
        raw_step = m.group(1) or m.group(2)
        steps = max(1, min(15, int(raw_step))) if raw_step else 2
        return {
            "kind": "volume",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "up", "steps": steps, "pct": None},
        }
    m = re.match(
        r"^(?:调小音量|音量调小|减小音量|音量减小|调低音量|音量调低|降低音量|声音调小|声音小一点|小声一点|小声点|音量小一点|"
        r"音量减(?:\s*(\d{1,2}))?|volume\s+down(?:\s+(\d{1,2}))?|quieter)$",
        low,
    )
    if m:
        raw_step = m.group(1) or m.group(2)
        steps = max(1, min(15, int(raw_step))) if raw_step else 2
        return {
            "kind": "volume",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "down", "steps": steps, "pct": None},
        }
    if re.match(r"^(调音量|调节音量|调整音量|adjust\s+volume)$", low):
        return {
            "kind": "volume",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "bare", "steps": 0, "pct": None},
        }

    # 7. Show desktop & window switching
    if re.match(r"^(切回桌面|回到桌面|返回桌面|显示桌面|回桌面|切换回桌面|回到主桌面|show\s+desktop)$", low):
        return {
            "kind": "show_desktop",
            "lines": [],
            "fastpath": True,
            "meta": {"action": "show_desktop"},
        }
    if re.match(r"^(切窗|切换窗口|换个窗口|切个窗口|下一个窗口|上一个窗口|切到上一个窗口|切回上一个窗口|switch\s+window|next\s+window)$", low):
        return {
            "kind": "switch_window",
            "lines": [],
            "fastpath": True,
            "meta": {"mode": "cycle", "target": ""},
        }

    # 8. Repeat previous scroll ('again' / '再来一次')
    if re.match(r"^(again|a\s+little\s+more|a\s+bit\s+more|do\s+it\s+again|one\s+more|再来一次|再来|再一次|重复|多一点|再多一点|再多一点吧|稍微多一点|再滚一点)$", low):
        if not last_file or not os.path.isfile(last_file):
            return None
        try:
            with open(last_file, "r", encoding="utf-8-sig") as fh:
                last = json.load(fh)
        except Exception:
            return None
        age = int(time.time() * 1000) - int(last.get("ts_ms") or 0)
        if age > repeat_window_s * 1000 or age < 0:
            return None
        n = int(last.get("notches") or 3)
        if re.search(r"little\s+more|bit\s+more|多一点|再多一点|稍微多一点|再滚一点", low):
            n = max(1, n // 2)
        return scroll(str(last.get("dir") or "down"), n, False)

    # 9. Page up / down & scrolling (English + Chinese)
    m = re.match(r"^page\s+(up|down)$", low)
    if m:
        return scroll("down" if m.group(1) == "down" else "up", PAGE_NOTCHES, True)
    if re.match(r"^(下一页|下页|下一屏|向下翻页|向下翻一页|next\s+page)$", low):
        return scroll("down", PAGE_NOTCHES, True)
    if re.match(r"^(上一页|上页|上一屏|向上翻页|向上翻一页|previous\s+page|prev\s+page)$", low):
        return scroll("up", PAGE_NOTCHES, True)

    m = re.match(r"^scroll\s+(up|down)\s+(?:(half)\s+(?:a\s+|of\s+a\s+)?|(a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)(?:page|screen)s?$", low)
    if m:
        d = m.group(1)
        if m.group(2):
            n = round(PAGE_NOTCHES / 2)
        else:
            w = m.group(3)
            num = int(w) if w.isdigit() else {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}.get(w, 1)
            n = num * PAGE_NOTCHES
        return scroll(d, n, True)
    m = re.match(r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,3})(?:\s+(?:times|notches|steps|lines))?|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$", low)
    if m:
        d = m.group(1)
        n = 3
        if m.group(2):
            n = int(m.group(2))
        elif m.group(3):
            w = m.group(3)
            n = 6 if re.search(r"lot|more", w) else 1
        return scroll(d, n, False)

    d = ""
    rest = ""
    m = re.match(r"^(?:滚动|滚|翻页|翻)\s*(向下|向上|往下|往上|下|上)(.*)$", t)
    if m:
        d, rest = m.group(1), m.group(2)
    if not d:
        m = re.match(r"^(向下|向上|往下|往上)\s*(?:滚动|滚|翻页|翻|动)?\s*(.*)$", t)
        if m:
            d, rest = m.group(1), m.group(2)
    if not d:
        m = re.match(r"^(翻)(一页|半页|一屏|\d+页)$", t)
        if m:
            d, rest = "往下", m.group(2)
    if d:
        n_opt, page_opt = scroll_amount(rest)
        if n_opt is None:
            return None
        return scroll("down" if "下" in d else "up", n_opt, bool(page_opt))

    # 10. Fixed browser / editor shortcuts
    table = [
        (r"^(next\s+tab|下一个标签|下一标签|下一个标签页|切换到下一个标签页?)$", "ctrl+tab", "next_tab"),
        (r"^(previous\s+tab|prev\s+tab|上一个标签|上一标签|上一个标签页|切换到上一个标签页?)$", "ctrl+shift+tab", "prev_tab"),
        (r"^(zoom\s+in|放大|放大页面)$", "ctrl+=", "zoom_in"),
        (r"^(zoom\s+out|缩小|缩小页面)$", "ctrl+-", "zoom_out"),
        (r"^(reload|refresh|刷新|刷新页面|重新加载)$", "ctrl+r", "reload"),
        (r"^((go\s+)?back|后退|返回上一页|返回)$", "alt+left", "back"),
        (r"^(go\s+forward|前进)$", "alt+right", "forward"),
        (r"^((open\s+(a\s+)?)?new\s+tab|新标签页|新标签|新建标签页?)$", "ctrl+t", "new_tab"),
        (r"^(undo|撤销|撤消)$", "ctrl+z", "undo"),
        (r"^(find|查找|页内查找|搜索本页)$", "ctrl+f", "find"),
    ]
    for rx, chord, kind in table:
        if re.match(rx, low):
            return shortcut(chord, kind)

    # 11. Switch window to named target (checked after tab shortcuts & proxy/audio exclusions)
    m = re.match(r"^(?:切窗到|切换窗口到|切换到|切到|切回)\s*([^\s，。！？,!?]{1,40}?)(?:窗口)?$", t)
    if m:
        target = m.group(1).strip()
        if target and not re.search(r"(代理|音箱|耳机|外放|扬声器|标签|桌面|模式)", target):
            return {
                "kind": "switch_window",
                "lines": [],
                "fastpath": True,
                "meta": {"mode": "target", "target": target},
            }
    m = re.match(r"(?i)^switch\s+(?:window\s+)?to\s+([A-Za-z0-9_. -]{1,40}?)(?:\s+window)?$", t)
    if m:
        target = m.group(1).strip()
        if target and not re.search(r"(?i)\b(proxy|vpn|speaker|headphones?|tab|desktop|mode)\b", target):
            return {
                "kind": "switch_window",
                "lines": [],
                "fastpath": True,
                "meta": {"mode": "target", "target": target},
            }

    # 12. Press keyboard chord
    m = re.match(r"^(?:press|按下|按一下|按)\s+(.+)$", t, re.I)
    if m:
        chord = re.sub(r"\s*\+\s*", "+", m.group(1).strip())
        if chord_ok(chord):
            return {"kind": "press", "lines": ["press " + chord], "fastpath": False, "meta": {"chord": chord}}
        return None

    # 13. Type text
    m = re.match(r"^(?:type|输入|打字|键入)\s+([\s\S]+)$", t, re.I)
    if m:
        body = m.group(1).strip()
        quoted = False
        if len(body) >= 2 and ((body[0] == body[-1] and body[0] in "\"'") or (body[0] == "\u201c" and body[-1] == "\u201d")):
            body = body[1:-1]
            quoted = True
        if not body or len(body) > 2000:
            return None
        if not quoted and re.search(r"(?i)\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]|然后|并且|但是|把|到|给|和|再", body):
            return None
        esc = body.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return {"kind": "type", "lines": ['type "' + esc + '"'], "fastpath": False, "meta": {"text": body}}

    # 14. Click at pointer
    click_btn = ""
    m = re.match(r"^(?:(double|right)[\s-]+)?click(?:\s+(?:here|there|it|that))?$", low)
    if m:
        click_btn = {"double": "double", "right": "right", None: "left"}.get(m.group(1), "left")
    elif t == "双击":
        click_btn = "double"
    elif t in ("右键", "点击右键", "呼出右键"):
        click_btn = "right"
    elif t in ("点击", "单击", "点一下", "点"):
        click_btn = "left"
    if click_btn:
        return {"kind": "click", "lines": ["click pointer " + click_btn], "fastpath": False, "meta": {"button": click_btn}}

    # 15. Open target
    m = re.match(r"^(?:open|打开)\s+([\s\S]+)$", t, re.I)
    if m:
        target = m.group(1).strip()
        if len(target) >= 2 and target[0] == target[-1] and target[0] in "\"'":
            target = target[1:-1]
        if not target or len(target) > 200:
            return None
        if re.search(r"(?i)\b(and|then|with|to|for|from|into|after|before|if|on|at)\b|[,;:!?]|然后|并且|把|再|和|给", target):
            return None
        esc = target.replace('"', '\\"')
        return {"kind": "open", "lines": ['open "' + esc + '"'], "fastpath": False, "meta": {"target": target}}

    return None
