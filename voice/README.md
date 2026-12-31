# 语音控屏闭环与无焦浮窗（`voice/`，v1.4.0）

纯 Python 标准库 + Win32 `ctypes` 实现的桌面语音控屏闭环组件，零第三方 Python 依赖，直接对接回环 [HTTP UIA 控屏桥](../bridge/README.md)。

## 核心模块

| 模块 | 主要职责 |
| :--- | :--- |
| `bridge_v3_client.py` | 仅限本机回环（`127.0.0.1` / `localhost` / `::1`）且绕过系统代理；提供低延迟 `state`（`50ms`）、`stop`（`50ms`）、先核验 `paused=true` 再调用 `POST /resume` 的受保护 `resume` 及 `events`（`500ms`）；内置 `_RedactedSecret` 确保日志、异常与 `repr` 零令牌泄漏 |
| `safety_guard.py` | 四道强制桌面安全护栏与 `ExecutionBudget` 熔断器，支持通过字典或外部 JSON 策略文件动态扩展 |
| `instant_match.py` | 中英双语高频桌面控制短路词解析（急停、确认/取消/恢复、音频输出切换、音量增减/静音/百分比、窗口/桌面切换、翻页滚轮、`再来一次`/`again` 重复与常用快捷键），支持 `extra_rules` 扩展 |
| `voice_hud.py` | 纯 Win32 GDI 分层状态浮窗（兼容 `pythonw.exe` 无控制台托管），严格不抢焦点并支持空闲自动隐身与游戏态静默 |

## 四道安全护栏默认参数（`safety_guard.py`）

| 护栏 | 默认常量 / 阈值 | 触发与处置行为 |
| :--- | :--- | :--- |
| **全屏与游戏免打扰** | 排除桌面与任务栏外壳，可追加 `game_patterns` | 处于全屏或游戏进程前台时仅允许播报提示，阻断所有键鼠与切窗注入 |
| **高危二次确认与代理硬禁令** | `DEFAULT_CONFIRM_TIMEOUT_S = 8.0` | 关机/重启/删除/清空/格式化/释放显存/结束进程须 8 秒内二次确认；系统网络代理/隧道启停指令始终硬拒绝 |
| **多步执行预算熔断** | `DEFAULT_MAX_STEPS = 3`、`DEFAULT_MAX_DURATION_S = 10.0` | `ExecutionBudget.check_before_step()` 超出步数或时长上限立即触发 `/stop` 熔断 |
| **ASR 转写质量过滤** | `DEFAULT_MIN_CHARS = 2`、`DEFAULT_MIN_CONFIDENCE = 0.5` | `filter_transcript()` 自动丢弃空文本、去标点过短或低置信度噪声识别 |

### 自定义 JSON 策略扩展

无需修改源码即可加载自定义规则文件：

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
```

## 令牌解析与 HUD 参数

`bridge_v3_client.py` 与 `voice_hud.py` 按以下优先级解析 `X-Bridge-Token`（不在源码硬编码或日志打印）：

1. 环境变量 `BRIDGE_TOKEN`（或 `UIA_BRIDGE_TOKEN`）
2. 环境变量 `SCREENOPS_TOKEN_FILE` 指向的文件路径
3. 仓内相对路径 `bridge/.screenops_token`（或当前目录 `.screenops_token`）

`voice/voice_hud.py` 主要命令行参数：

| 参数 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `--daemon-port` | `8792` | 语音守护状态查询端口 |
| `--bridge-port` | `8799` | UIA 桥接服务端口 |
| `--token-file` | 自动按上述顺序解析 | 显式指定令牌文件路径 |
| `--interval` | `0.25` | 状态轮询间隔（秒） |
| `--auto-hide` / `--no-auto-hide` | 默认 `--auto-hide` | 空闲或游戏态自动执行 `SW_HIDE` 隐藏 |
| `--idle-hide-s` | `3.0` | 空闲态自动隐身延迟（秒） |
| `--duration` | `0.0` | 运行指定秒数后自动退出（用于冒烟测试） |
| `--dry-run` / `--no-net` | 关闭 | 打印脱敏契约与状态检查后退出，不发起 HTTP 请求 |

**窗口样式契约**：强制锁定 `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED`（严禁 `WS_EX_TOPMOST`）、`SW_SHOWNOACTIVATE` 与 `MA_NOACTIVATE`。游戏态默认保持隐藏，显式唤醒时短暂提示“游戏静默中”（`2.0s`）。

```powershell
$env:BRIDGE_TOKEN = '<your-ephemeral-loopback-token>'
python -B .\voice\voice_hud.py --dry-run --no-net
pythonw .\voice\voice_hud.py --auto-hide --idle-hide-s 3.0
```

## 离线单元测试

全部测试基于随机回环端口（`127.0.0.1:0`）Mock 运行，不依赖在线 `8792` 或 `8799` 守护进程：

```powershell
python -B -m unittest discover -s tests -p "test_voice_*.py" -v
```

---

<details>
<summary>English Summary</summary>

Pure Python stdlib + Win32 `ctypes` voice control primitives pairing with the loopback UIA bridge: `bridge_v3_client.py` (loopback-only, proxy-bypass, `_RedactedSecret`, guarded `resume()`), `safety_guard.py` (4 mandatory rails + JSON policy extensions), `instant_match.py` (bilingual desktop shortcuts), and `voice_hud.py` (non-activating, auto-hiding Win32 GDI layered HUD, never `WS_EX_TOPMOST`). Run `python -B -m unittest discover -s tests -p "test_voice_*.py" -v` for offline verification.

</details>
