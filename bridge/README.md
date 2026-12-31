# UIA HTTP Bridge v3 (`bridge/`)

Optional Python HTTP bridge (stdlib + `ctypes` + Pillow) that exposes interactive Windows UIA / OCR / screenshot / batch controls over an authenticated loopback-only HTTP API.

## Key Capabilities (v3)

- **Background Input & Low-Disruption Control (`bg_input.py`, v1.5.0)**: Supports `bg_input` and `brief_focus` capabilities (controlled by `UIA_BRIDGE_P0_ENABLED`, enabled by default), plus a fast `/hit_test` route and cross-module-safe `ctypes.WinDLL` / `c_void_p` `SendInput` bindings.
- **Takeover Guard (`takeover_guard.py`)**: Background `WH_MOUSE_LL` / `WH_KEYBOARD_LL` hooks strictly filtering out injected input (`LLMHF_INJECTED` / `LLKHF_INJECTED`). Any physical mouse movement `>= 12px`, click, `Esc`, or keypress immediately sets `stop_event`, aborts active `/batch` or `/drag_xy` runs (`human_takeover`), and releases all 11 modifier keys.
- **Privacy Guard (`privacy_guard.py` + `privacy_policy.example.json`)**: Hot-reloads `privacy_policy.json` by `mtime_ns` (falling back to built-in defaults). Blocks single-window inspection/actions targeting excluded password/security windows (`privacy_excluded`), exempts terminals/editors from title-keyword matches, and blacks out overlapping excluded windows on fullscreen `/shot` and `/shot_grid` (`[PRIVACY REDACTED]`, returns `redacted_regions`).
- **UIA JobObject Isolation (`uia_helper.py`)**: Runs `/dump` by default in a child process attached to a Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`), enforcing `timeout_ms` (`500..15000`, default `3500`) and killing hung child/grandchild trees cleanly (`uia_timeout`). Redacts `IsPassword` elements as `protected: true`, `n: "[PROTECTED]"`.
- **Low-Latency Voice / Barge-In Control**: Routes bypassing the execution `LOCK`:
  - `POST /stop` `{reason?}` — immediately interrupts active `/batch` or `/drag_xy` (`api_stop`, `voice_barge_in`, etc.).
  - `GET /state` — lightweight snapshot (`busy`, `active_run_id`, `active_op`, `takeover`, `foreground`, `privacy`, `event_seq`).
  - `GET /events?since=0&limit=100` — structured 200-entry ring buffer (`batch_start`, `batch_step`, `batch_done`, `takeover_pause`, `stop_requested`, `privacy_blocked`, `privacy_redacted`, `uia_timeout`).
  - `POST /resume` — clears paused state flag (new `/batch` runs also auto-reset `stop_event` when idle).

## Quick Start

1. Copy `privacy_policy.example.json` to `privacy_policy.json` and customize if needed.
2. Provide your UIA backend `server.py` directory via `UIA_SERVER_DIR` (or place next to `http_bridge.py`).
3. Configure auth & allowlist via environment variables (defaults to loopback `127.0.0.1,::1` and auto-generates `.screenops_token` or reads `SCREENOPS_TOKEN_FILE` if `UIA_BRIDGE_TOKEN` / `BRIDGE_TOKEN` is unset):
   ```powershell
   $env:UIA_BRIDGE_PORT  = '8799'
   $env:UIA_BRIDGE_ALLOW = '127.0.0.1,::1'
   $env:UIA_BRIDGE_TOKEN = '<your-random-token>'
   python .\bridge\http_bridge.py
   ```
4. CLI & PowerShell clients:
   ```powershell
   python .\bridge\fast_gui.py health
   python .\bridge\fast_gui.py state
   python .\bridge\fast_gui.py stop --reason voice_barge_in
   python .\bridge\fast_gui.py events --since 0 --limit 50
   ```
   ```powershell
   . .\bridge\bridge-client.ps1
   Invoke-BridgeHealth
   Get-BridgeState
   Stop-Bridge -Reason 'voice_barge_in'
   Get-BridgeEvents -Since 0 -Limit 50
   ```

## Offline Unit Tests

```powershell
python -B -m unittest discover -s bridge -p "test_*.py" -v
```

Includes `test_bridge_p0.py`, `test_bridge_v2.py`, and `test_bridge_v3.py`. All core tests run fully offline with mocked UIA/window backends (no live port `8799` required).
