# Capabilities and architecture

## Layers

```
screenops.cmd / screenops.ps1            command line, argument parsing, -json output
        │
ScreenOps.psm1                           19 public functions
        │
        ├── ScreenOps.Native   (ScreenOpsNative.cs, compiled via Add-Type -Path at Import-Module time)
        │     user32: EnumWindows, GetWindowTextW, GetWindowRect,
        │             IsIconic/IsZoomed/IsWindowVisible, PrintWindow,
        │             SetWindowPos, ShowWindow, PostMessage(WM_CLOSE),
        │             SetCursorPos, GetCursorPos, SetProcessDPIAware,
        │             SendInput, AttachThreadInput, BringWindowToTop
        │     gdi32 (via System.Drawing): CopyFromScreen, Bitmap.Save,
        │             RenderGrid (scaled major/minor coordinate overlay)
        │
        └── ScreenOps.Ui       (C#, wraps UI Automation)
              AutomationElement.FromHandle, TreeWalker walk, TreeScope.FindAll,
              InvokePattern, ValuePattern, GetClickablePoint, BoundingRectangle

OCR path:  Bitmap → MemoryStream(PNG) → InMemoryRandomAccessStream → DataWriter
           → BitmapDecoder → SoftwareBitmap → OcrEngine.RecognizeAsync
           (WinRT IAsyncOperation bridged to .NET Task via AsTask)
```

No external process, no COM registration, no install outside the user profile.

## Function inventory

| Function | Layer | Notes |
|---|---|---|
| `Get-ScreenShot` | GDI + user32 | full screen / window / region; PNG or JPEG with quality |
| `Get-ScreenShotGrid` | GDI + user32 | downscaled capture with real absolute-coordinate major/minor grid overlay; returns JSON-ready dimensions and scale |
| `Get-ScreenWindow` | user32 | visible top-level windows, filter by title substring |
| `Get-ScreenControl` | UIA | bounded tree walk, or filtered find by name/type |
| `Get-ScreenCursor` | user32 | physical pixels |
| `Get-ScreenOcr` | WinRT | per-line text with screen-absolute rect |
| `Wait-ScreenWindow` | user32 poll | appears / disappears |
| `Wait-ScreenText` | OCR poll | appears / disappears |
| `Set-ScreenCursor` | user32 | absolute move |
| `Invoke-ScreenClick` | UIA + user32 | invoke → clickable point → rect centre fallback |
| `Invoke-ScreenDrag` | SendInput | interpolated path, `-X1/-Y1/-X2/-Y2` aliases, `-DurationMs`, Left/Right/Middle button with `try/finally` release |
| `Invoke-ScreenScroll` | SendInput | wheel notches (`-Delta` alias), horizontal option, explicit `-X/-Y` supporting negative multi-monitor coordinates |
| `Invoke-ScreenBatch` | PowerShell + SendInput + user32 | sequential atomic execution of up to 30 steps, `-DryRun` validation, per-step foreground HWND/title anti-misclick guard, optional trailing `-ReturnShotGrid` |
| `Send-ScreenText` | SendInput | `KEYEVENTF_UNICODE`, CR/LF/TAB as real keys |
| `Send-ScreenKey` | SendInput | chord parsing, key-down then reverse key-up |
| `Set-ScreenValue` | UIA | ValuePattern, no keystrokes, no focus change |
| `Set-ScreenWindowState` | user32 | focus / minimize / maximize / restore / close |
| `Move-ScreenWindow` | user32 | position and size, no activation |
| `Test-ScreenOps` | all | nine-layer self check |

## Selection strategy in `Invoke-ScreenClick`

```
-name given?
  ├─ try UIA InvokePattern.Invoke()      → Method = "invoke"       (background, no pointer)
  ├─ else GetClickablePoint()            → Method = "click-point"  (pointer, real move)
  └─ else BoundingRectangle centre       → Method = "point"
No name → raw coordinates                → Method = "point"
```

`invoke` never touches the pointer and never steals focus — prefer it. Some
apps (Chromium menu items, many Qt widgets) refuse InvokePattern; the fallback is
automatic, and the returned `Method` tells you which path was used.

## Bounds and limits

| Limit | Value | Where |
|---|---|---|
| UIA tree depth | 24 | `Ui.Walk` |
| UIA nodes returned | `-Max` (default 400, find uses 4000) | function parameter |
| `Find` results | 200 | `Ui.Find` |
| Batch steps | 30 | `Invoke-ScreenBatch` |
| Batch foreground guard | checked before every input-mutating op (`click`, `double_click`, `right_click`, `move`, `drag`, `scroll`, `type`, `key`) | `Invoke-ScreenBatch` |
| Screen capture | whole virtual desktop | `CaptureScreen(0,0,0,0)` |
| Window capture | window rect, PrintWindow with full content | `CaptureWindow` |

## DPI

`SetProcessDPIAware()` runs at module import. Consequences:

- Coordinates from screenshots, UIA `BoundingRectangle`, and the pointer all agree.
- On mixed-DPI multi-monitor setups the *virtual screen* is still one coordinate
  space, but Windows may report stale rectangles for windows moved across monitors.
  Re-query the window after moving it.

## Security / permission boundaries

ScreenOps runs with the caller's token. It cannot:

- see or drive the secure desktop (UAC consent, Ctrl+Alt+Del, lock screen)
- send input to a window owned by a higher-integrity process
- read another user's session

It does not: modify the registry beyond the optional user `Path`, install
services, or write outside the user profile.

## Optional HTTP UIA Bridge v3 (`bridge/`, v1.3.0)

In addition to the zero-dependency PowerShell module, `bridge/` provides an
optional loopback-only authenticated Python HTTP server (`http_bridge.py`) with:

- **Physical takeover guard** (`takeover_guard.py`): `WH_MOUSE_LL` / `WH_KEYBOARD_LL`
  hooks filtering out injected input (`LLMHF_INJECTED` / `LLKHF_INJECTED`);
  physical displacement `>= 12px`, click, `Esc`, or keypress interrupts active
  `/batch` and `/drag_xy` runs and releases 11 modifier keys.
- **Privacy guard** (`privacy_guard.py`, `privacy_policy.example.json`):
  hot-reloaded process/title blacklist with terminal/editor exemptions, blocking
  direct excluded-window requests (`privacy_excluded`) and blacking out
  overlapping excluded windows in fullscreen captures (`redacted_regions`).
- **UIA JobObject isolation** (`uia_helper.py`): runs `/dump` in a child process
  assigned to a Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) with
  clamped `timeout_ms` (`500..15000`) and `IsPassword` redaction (`[PROTECTED]`).
- **Voice barge-in APIs**: lock-bypassing `POST /stop`, `GET /state`,
  `GET /events` (200-entry ring buffer), and `POST /resume`.

