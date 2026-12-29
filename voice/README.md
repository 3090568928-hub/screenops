# Voice Desktop Control v3 (`voice/`)

Pure Python stdlib (+ Win32 `ctypes`) closed-loop voice control primitives for **ScreenOps**, pairing directly with the loopback [UIA HTTP Bridge v3](../bridge/README.md). Zero third-party Python dependencies.

## Components

| Module | Responsibility |
|---|---|
| `bridge_v3_client.py` | Loopback-only (`127.0.0.1` / `localhost` / `::1`) HTTP client bypassing system proxies. Low-latency `/state` (`50ms`), `/stop` (`50ms`), guarded `/resume` (calls `POST /resume` **only** when `/state` reports `paused=true`), and `/events` (`500ms`), with `_RedactedSecret` zero-leak formatting. |
| `safety_guard.py` | Four mandatory desktop safety guardrails: fullscreen/game announce-only block, high-risk 2-step confirmation (`8s` TTL) + network-proxy hard-deny, multi-step `ExecutionBudget` (`<= 3` steps & `<= 10s` with `/stop` trip), and ASR transcript length/confidence filter. Supports custom JSON policy extensions. |
| `instant_match.py` | Bilingual (Chinese + English) low-latency desktop shortcut parser covering emergency stop, audio output switching (`toggle` / `headphones` / `speakers` / `multi`), volume control, window/desktop switching, scrolling/paging, repeat (`again` / `再来一次`), and browser/editor chords. |
| `voice_hud.py` | Pure Win32 GDI Layered Window status HUD (`pythonw.exe` compatible). Strictly `WS_EX_NOACTIVATE \| WS_EX_TOOLWINDOW \| WS_EX_LAYERED` (**never** `WS_EX_TOPMOST`), `SW_SHOWNOACTIVATE`, and `MA_NOACTIVATE`. Auto-hides (`SW_HIDE`) after `3.0s` idle, stays hidden during fullscreen games unless explicitly woken for a `2.0s` prompt (`游戏静默中`), and surfaces immediately on `listening` / `executing` / `stopped` / completion feedback. |

## Token Configuration

Credentials are never hardcoded or printed. Both `bridge_v3_client.py` and `voice_hud.py` resolve `X-Bridge-Token` in priority order:

1. `BRIDGE_TOKEN` (or `UIA_BRIDGE_TOKEN`) environment variable
2. File path specified by `SCREENOPS_TOKEN_FILE` environment variable
3. Relative local token file `bridge/.screenops_token` (or `.screenops_token`)

```powershell
$env:BRIDGE_TOKEN = '<your-ephemeral-loopback-token>'
python .\voice\voice_hud.py --dry-run --no-net
pythonw .\voice\voice_hud.py --auto-hide --idle-hide-s 3.0
```

## Custom Safety Rules Extension

Extend `SafetyGuard` via dictionary or external JSON policy file without modifying source code:

```json
{
  "confirm_timeout_s": 8.0,
  "max_steps": 3,
  "max_duration_s": 10.0,
  "high_risk_verbs": [
    { "verb": "清空回收站", "pattern": "清空回收站|empty\\s+recycle\\s+bin" }
  ],
  "hard_deny_patterns": [
    "修改防火墙|disable\\s+firewall"
  ],
  "game_patterns": [
    "my_custom_game\\.exe"
  ]
}
```

```python
from voice.safety_guard import SafetyGuard

guard = SafetyGuard.from_policy_file("my_voice_policy.json")
decision = guard.evaluate_command_risk("清空回收站")
# -> {"decision": "confirm_required", "verb": "清空回收站", ...}
```

## Offline Unit Tests

All tests run 100% offline using ephemeral `127.0.0.1:0` mock servers (no live `8792` or `8799` daemon required):

```powershell
python -m unittest discover -s tests -p "test_voice_*.py" -v
```
