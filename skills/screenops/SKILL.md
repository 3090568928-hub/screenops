---
name: screenops
description: Operate the Windows desktop from PowerShell — capture screens, enumerate windows and UIA controls, click, type, send keys, scroll, drag, OCR, and wait for windows or text. Use on any Windows 10/11 box with only built-in PowerShell 5.1, when you must see or drive a GUI.
---

# ScreenOps

Zero-dependency Windows GUI control. Everything here works with the system's own
PowerShell 5.1, UIAutomation, GDI and WinRT OCR.

## Pick the right entry point

| Situation | Use |
|---|---|
| Native Win32 / WPF / WinForms / Chromium window | `tree` then `click -name` (UIA, survives layout shifts) |
| Canvas, game, Electron self-drawn surface, UIA empty | `shot-grid` → read true pixel labels → `click -x/-y` |
| Multi-step GUI sequence where popup focus loss would misclick | `batch -steps-file ... -expect-hwnd/-expect-title` (aborts immediately on `foreground_mismatch`) |
| Need to confirm an action landed | every action returns a result object; follow with `shot-grid`, `shot`, or `ocr` |
| Waiting for something slow | `wait -window` / `wait -text`, never `Start-Sleep` |
| Text is on screen but no UIA exposes it | `ocr` |

## The five rules that prevent most failures

1. **Typing goes to the focused control, not to a window.** Always click into the
   input first: `type -text "..." -w "窗口" -click x,y`.
2. **Verify focus landed.** `focus` returns the window record; compare
   `Handle` with the foreground window, or just `shot` afterwards.
3. **Never trust `tree` indexes across calls.** `Index` is a snapshot ordinal and
   shifts when the window repaints. Use `-name` or AutomationId in scripts.
4. **Elevated windows need an elevated shell.** A non-admin process cannot send
   input to an admin window. Symptom: clicks do nothing, no error.
5. **Coordinates are physical pixels**, because the module sets DPI awareness at
   load. If a target machine has mixed per-monitor scaling, normalize scaling first.

## Canonical loop

```powershell
screenops doctor                                   # 9 checks; all must PASS
screenops windows -title "目标" -json              # find the window
screenops tree -w "目标" -max 60                   # inspect controls
screenops click -name "确定" -w "目标" -json       # act by control name
screenops shot -w "目标" -o out.png                # verify visually
screenops ocr -w "目标" -text                      # or verify by text
```

## Command reference

```
shot      [-w W] [-o F] [-r x,y,w,h] [-jpg] [-cursor]
shot-grid [-w W] [-o F] [-r x,y,w,h] [-max-width N] [-quality N] [-grid-step N] [-minor-step N] [-jpg|-png]
batch     [-steps JSON | -steps-file F] [-expect-hwnd N] [-expect-title T] [-dry-run] [-return-shot-grid]
windows   [-title T] [-all] [-minimized]
tree      [-w W] [-name N] [-type Button|Edit|Document|MenuItem|...] [-max N] [-offscreen] [-exact]
click     [-x X -y Y] | [-name N] | [-index I] [-w W] [-button left|right|middle] [-count N] [-exact] [-noinvoke]
type      -text T [-w W] [-click x,y] [-delay ms]
key       -chord "ctrl+s" [-w W]
scroll    [-x X -y Y] [-notches N | -delta N] [-h]
drag      -from x,y -to x,y | -x1 X1 -y1 Y1 -x2 X2 -y2 Y2 [-steps N] [-duration ms] [-button left|right|middle]
cursor
ocr     [-w W] [-r x,y,w,h] [-lang en-US|zh-Hans-CN] [-text]
wait    -window T [-timeout s] [-gone]   |   -text T [-w W] [-timeout s] [-gone]
focus | min | max | restore | close   -w W
move    -w W -x X -y Y [-width Wd] [-height Ht]
set     -name N -value V [-w W]
value   -name N [-w W]
doctor  [-quiet]
skill
```

`-json` on any command returns parseable output — prefer it when you need to
branch on results.

## Recipes

**Fill a form**
```powershell
screenops focus -w "新建订单"
screenops click -name "客户名称"
screenops type -text "华为技术有限公司"
screenops key -chord tab
screenops type -text "20261209"
screenops click -name "提交"
screenops wait -text "保存成功" -timeout 30
```

**Click a button found only by OCR**
```powershell
$hit = screenops ocr -w "安装程序" -json | ConvertFrom-Json |
       Where-Object Text -match '下一步' | Select-Object -First 1
screenops click -x ($hit.X + 10) -y ($hit.Y + 5)
```

**Batch: snapshot every window**
```powershell
screenops windows -json | ConvertFrom-Json | ForEach-Object {
    screenops shot -hwnd $_.Handle -o "shots\$($_.Process)-$($_.Pid).png"
}
```

**Coordinate-grid capture + foreground-guarded batch**
```powershell
screenops shot-grid -max-width 1280 -grid-step 200 -quality 80 -o grid.jpg -json
screenops batch -steps-file steps.json -expect-title "Target App" -dry-run -json
screenops batch -steps-file steps.json -expect-hwnd 123456 -return-shot-grid -json
```

**Wait for a long install, then confirm visually**
```powershell
screenops wait -text "完成" -w "安装向导" -timeout 900
screenops shot -w "安装向导" -o done.png
```

## Failure triage

| Symptom | First check |
|---|---|
| `No window title matching` | `windows -all`; Chinese titles may use full-width `（）` |
| `No control named X` | `tree -w W` and copy the exact `Name`, including suffixes like `格式(O)` |
| click returns ok but nothing happens | target elevated? UAC prompt over it? try `click -x/-y -noinvoke` |
| typed text missing | focus was not in the edit control; add `-click x,y` |
| `ocr` empty | region too small, or thin font; enlarge region or upscale the app |
| coordinates offset | mixed DPI scaling across monitors |
| `禁止运行脚本` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or run via `screenops.cmd` |
| UIA tree is 3 nodes deep and empty | app draws custom UI; fall back to screenshots + coordinates |

## Do not

- Do not `Start-Sleep` where `wait` works.
- Do not reuse an `Index` from an earlier `tree` call.
- Do not assume `-Window` focuses the edit field — it focuses the window.
- Do not run input against the desktop while the user is actively typing elsewhere.

## Optional HTTP UIA Bridge v3 (`bridge/`, v1.3.0)

When using the optional authenticated HTTP bridge (`bridge/http_bridge.py`):
- **Takeover stop**: physical mouse move `>=12px`, click, or `Esc` interrupts `/batch` and `/drag_xy` immediately (`human_takeover`) and releases modifiers.
- **Privacy guard**: excluded password/security windows are blocked (`privacy_excluded`) and redacted (`[PRIVACY REDACTED]`) on fullscreen `/shot` and `/shot_grid`.
- **JobObject UIA dump**: `/dump` defaults to isolated timeout execution with `IsPassword` redaction (`[PROTECTED]`).
- **Voice barge-in APIs** (bypass execution lock): `POST /stop`, `GET /state`, `GET /events?since=0&limit=100`, `POST /resume`.

