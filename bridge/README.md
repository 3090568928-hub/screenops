# 回环 HTTP UIA 控屏桥（`bridge/`，v1.5.0）

基于 Python 标准库、`ctypes` 与 `Pillow` 的可选鉴权 HTTP 控屏服务，将 Windows 交互桌面（Session 1）的 UIA / OCR / 截图 / 批处理 / 后台输入能力封装为默认仅限本机回环访问的接口。

## 核心能力（v1.5.0）

- **后台低打扰输入（`bg_input.py`，v1.5.0 新增）**：提供 `bg_input`（`bg_click` / `bg_keys`）与 `brief_focus` 路径，按窗口类型（Win32 原生、GroupBox 穿透、Chromium/Embedded WebView、UWP DirectUI 等）选取最小打扰投递方式。禁用 `SetKeyboardState`、主进程 MSAA/oleacc 与 `keybd_event(0x12)`；内置 80ms `SendMessageTimeoutW` 假死探活、全屏免打扰门禁与代理栈进程硬保护（`sing-box.exe`、`proxybridge.exe`、`v2rayn.exe`、`perappproxy.exe` 及前缀 `perappproxy`）。
- **跨模块 `SendInput` 隔离修复（v1.5.0）**：`http_bridge.py` 与 `takeover_guard.py` 均使用独立 `ctypes.WinDLL("user32")` / `ctypes.WinDLL("kernel32")` 实例，并将 `SendInput.argtypes` 设为 `ctypes.c_void_p`，根治跨模块 `INPUT` 结构体冲突；注入鼠标移动/点击时同步刷新 `_last_pt`，避免误触发人工接管暂停。
- **物理键鼠接管瞬停（`takeover_guard.py`）**：后台 `WH_MOUSE_LL` / `WH_KEYBOARD_LL` 低级钩子严格过滤注入事件（`LLMHF_INJECTED` / `LLKHF_INJECTED`）。物理鼠标移动 `>= 12px`、按下鼠标键或敲击物理 `Esc`/按键即刻中止 `/batch` 或 `/drag_xy`（`human_takeover`）并异步释放 11 个修饰键。
- **隐私窗口拦截与截屏打码（`privacy_guard.py`）**：按 `mtime_ns` 热加载 `privacy_policy.json`（模板见 `privacy_policy.example.json`），对单窗口请求返回 `privacy_excluded`，对全屏 `/shot` 与 `/shot_grid` 自动以 `[PRIVACY REDACTED]` 涂黑并返回 `redacted_regions`。终端与编辑器进程豁免标题关键词误伤。
- **Win32 JobObject 超时隔离（`uia_helper.py`）**：`/dump` 默认在绑定 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 的子进程中执行，按 `timeout_ms` 强制回收子进程与孙进程树（`uia_timeout`），并将 `IsPassword` 元素脱敏为 `protected: true`、`n: "[PROTECTED]"`。

## HTTP API 端点清单

除鉴权失败返回 `401`（`ip_not_allowed` / `bad_token`）外，免锁快路径直接绕过执行锁 `LOCK`，确保重型操作期间仍可实时读取状态或急停。

| 分类 | 路由 | 绕过 `LOCK` | 参数 / 说明 |
| :--- | :--- | :---: | :--- |
| **控制与观测** | `GET /health` | 是 | 返回 `ok`、`pid`、`session`、`port`、`time`、`features`（不回显 `USERNAME`） |
| | `GET /state` | 是 | 返回 `busy`、`active_run_id`、`active_op`、`takeover`、`foreground`、`privacy`、`event_seq` |
| | `GET /events` | 是 | 200 条环形事件队列（支持 `since`、`limit`） |
| | `POST /stop` | 是 | 中止在途 `/batch` 或 `/drag_xy`（支持 `reason`，默认 `api_stop`） |
| | `POST /resume` | 是 | 清除接管暂停状态 |
| | `GET/POST /hit_test` | 是 | 快速坐标命中探测（`x`、`y`、`timeout_ms`，非法坐标返回 `400`） |
| **截图与批处理** | `POST /shot` | 否 | 截图并返回 `png_b64`、`origin`、`size`、`redacted_regions` |
| | `POST /shot_grid` | 否 | 带真实绝对坐标网格的缩放截图 |
| | `POST /batch` | 否 | 顺序批处理（支持 `steps`、`expect_fg_hwnd`、`stop_on_error`、`return_shot_grid`） |
| **后台与焦点输入** | `POST /activate` | 否 | 默认走 `bg_input.brief_focus`（传 `brief_focus: false` 回退旧路径） |
| | `POST /brief_focus` | 否 | 短暂聚焦并可选内联执行 `x`/`y`、`chord`/`chords`、`text` |
| | `POST /bg_click` | 否 | 后台定向点击（支持叶子窗口穿透） |
| | `POST /bg_keys` | 否 | 后台定向键盘输入 |
| **坐标与键鼠** | `POST /click_xy` | 否 | 物理坐标点击（`x`、`y`、`button`） |
| | `POST /move_xy` | 否 | 物理坐标移动（`x`、`y`） |
| | `POST /drag_xy` | 否 | 可中断平滑拖拽（`x1`、`y1`、`x2`、`y2`、`button`、`steps`、`duration_ms`） |
| | `POST /scroll` | 否 | 指定坐标滚轮（`delta`、`x`、`y`） |
| | `POST /keys` | 否 | 发送 `chord`、`chords` 或 Unicode `text` |
| **UIA 转发路由** | `POST /windows` | 否 | 转发 `uia.win_list` |
| | `POST /dump` | 否 | JobObject 隔离抓取控件树并脱敏密码框 |
| | `POST /click` | 否 | 隐私校验后转发 `uia.ui_click` |
| | `POST /set` | 否 | 隐私校验后转发 `uia.ui_set` |
| | `POST /diff` | 否 | 隐私校验后转发 `uia.ui_diff` |
| | `POST /ocr` | 否 | 隐私校验后转发 `uia.ocr_read` |
| | `POST /ocr_find` | 否 | 隐私校验后转发 `uia.ocr_find` |
| | `POST /detect` | 否 | 隐私校验后转发 `uia.ui_detect` |
| | `POST /screen_diff` | 否 | 转发 `uia.screen_diff` |

## 环境变量与安全基线

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `UIA_BRIDGE_HOST` | `127.0.0.1` | 绑定监听地址 |
| `UIA_BRIDGE_PORT` | `8799` | 监听端口 |
| `UIA_BRIDGE_ALLOW` | `127.0.0.1,::1` | 来源 IP 白名单（逗号分隔） |
| `UIA_BRIDGE_TOKEN` / `BRIDGE_TOKEN` | 未设置 | 显式令牌（空值触发 `SystemExit` 拒启；请求头 `X-Bridge-Token` 经 `hmac.compare_digest` 恒定时间校验） |
| `UIA_BRIDGE_TOKEN_FILE` / `SCREENOPS_TOKEN_FILE` | `bridge/.screenops_token` | 令牌文件路径（空文件拒启；缺失时自动生成随机令牌） |
| `UIA_BRIDGE_P0_ENABLED` | `1` | `bg_input` / `brief_focus` 开关（设为 `0`/`false`/`no`/`off` 回退） |
| `UIA_SERVER_DIR` | 未设置 | 外部 UIA 后端 `server.py` 目录 |
| `UIA_BRIDGE_BASE` | `http://127.0.0.1:8799` | `fast_gui.py` 连接基地址 |

## 启动与客户端使用

```powershell
# 1. 可选：复制并编辑隐私策略
Copy-Item .\bridge\privacy_policy.example.json .\bridge\privacy_policy.json

# 2. 启动回环服务
$env:UIA_BRIDGE_HOST  = '127.0.0.1'
$env:UIA_BRIDGE_PORT  = '8799'
$env:UIA_BRIDGE_ALLOW = '127.0.0.1,::1'
$env:UIA_BRIDGE_TOKEN = '<your-random-token>'
python -B .\bridge\http_bridge.py

# 3. Python CLI（fast_gui.py 支持 health / state / stop / events / shot-grid / batch）
python -B .\bridge\fast_gui.py health
python -B .\bridge\fast_gui.py state
python -B .\bridge\fast_gui.py stop --reason voice_barge_in
python -B .\bridge\fast_gui.py events --since 0 --limit 50
```

PowerShell 客户端（`bridge/bridge-client.ps1`）导出：`Invoke-BridgeHealth`、`Stop-Bridge`、`Get-BridgeState`、`Get-BridgeEvents`、`Get-BridgeWindows`、`Get-BridgeDump`、`Click-Bridge`、`Set-BridgeValue`、`Get-BridgeShot`、`Get-BridgeGridShot`、`Invoke-BridgeBatch`、`Activate-BridgeWindow`、`Click-BridgeAt`、`Send-BridgeText`、`Send-BridgeChord`、`Get-BridgeOcr`、`Resolve-BridgeTarget`、`Click-BridgeTarget`。

## 离线单元测试

全部测试基于 Mock 后端运行，不依赖在线 `8799` 端口：

```powershell
python -B -m unittest discover -s bridge -p "test_*.py" -v
```

涵盖 `test_bridge_p0.py`（16 项，覆盖 `bg_input` / `brief_focus` / 80ms 探活 / 全屏与代理栈门禁 / `SendInput` 隔离）、`test_bridge_v2.py` 与 `test_bridge_v3.py`（共 45 项，其中 2 项外部可选集成按环境跳过）。

---

<details>
<summary>English Summary</summary>

Authenticated loopback-only (`127.0.0.1:8799`) HTTP UIA bridge (`stdlib + ctypes + Pillow`). v1.5.0 adds `bg_input.py` (`bg_click`, `bg_keys`, `brief_focus`, 80ms probe, fullscreen & proxy-stack guard, `UIA_BRIDGE_P0_ENABLED`), `/hit_test`, and cross-module-safe `ctypes.WinDLL` / `c_void_p` `SendInput` bindings while keeping constant-time `hmac.compare_digest` token auth, empty-token startup refusal, and no `USERNAME` disclosure on `/health`. Existing `takeover_guard.py`, `privacy_guard.py`, and `uia_helper.py` JobObject isolation remain intact. Run `python -B -m unittest discover -s bridge -p "test_*.py" -v` for offline verification.

</details>
