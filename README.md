# Windows 桌面自动化与安全控屏套件（ScreenOps）

> 面向 AI Agent 与自动化脚本的三层递进式 Windows 桌面控屏体系：零依赖 PowerShell 核心层、回环 HTTP UIA 桥接层与语音控屏安全闭环层。

[![CI](https://github.com/3090568928-hub/screenops/actions/workflows/ci.yml/badge.svg)](https://github.com/3090568928-hub/screenops/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/release-v1.5.0-38bdf8)](CHANGELOG.md)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20%7C%20PowerShell%205.1%2B-475569)](#系统要求与权限边界)
[![License: MIT](https://img.shields.io/badge/license-MIT-475569)](LICENSE)

## 项目定位与核心价值

Windows 桌面自动化在工程实践中通常面临两类难题：目标机缺少 Python / Node.js 运行时导致工具难以部署，以及面向 AI Agent 开放控屏能力时缺乏物理接管急停、隐私窗口打码、防误点焦点守卫和跨进程冲突隔离。

ScreenOps 以三层按需启用的架构解决上述问题：

1. **核心层（`ScreenOps/`）**：仅依赖 Windows 10/11 自带的 PowerShell 5.1、UIAutomation、GDI、`SendInput` 与 WinRT OCR，零第三方依赖即可完成截图、坐标网格标注、控件树读取、OCR 与原子批处理。
2. **桥接层（`bridge/`，v1.5.0）**：可选的回环鉴权 HTTP UIA 服务，提供免执行锁的 `/stop` `/state` `/events` 控制通道、低打扰后台输入（`bg_input` / `brief_focus`）、物理键鼠接管瞬停、隐私窗口黑块打码与 Win32 JobObject 子进程超时隔离。
3. **语音层（`voice/`，v1.4.0）**：纯 Python 标准库 + Win32 `ctypes` 的语音控屏闭环组件，内置四道强制安全护栏、中英双语高频指令短路匹配以及不抢焦点、空闲自动隐身的分层状态浮窗（HUD）。

## 目录导航

- [系统架构图](#系统架构图)
- [三大组件能力矩阵](#三大组件能力矩阵)
- [模块一：零依赖 PowerShell 控屏 CLI（ScreenOps）](#模块一零依赖-powershell-控屏-cliscreenops)
- [模块二：回环 HTTP UIA 控屏桥（bridge，v1.5.0）](#模块二回环-http-uia-控屏桥bridgev150)
- [模块三：语音控屏闭环与无焦浮窗（voice，v1.4.0）](#模块三语音控屏闭环与无焦浮窗voicev140)
- [目录结构与离线单测](#目录结构与离线单测)
- [系统要求与权限边界](#系统要求与权限边界)
- [常见问题排障](#常见问题排障)
- [English Documentation](#english-documentation)

## 系统架构图

```mermaid
flowchart TB
    subgraph L3["第三层：语音控屏闭环与 HUD (voice/, v1.4.0)"]
        VC["bridge_v3_client.py (回环直连 / 令牌脱敏)"]
        SG["safety_guard.py (四道安全护栏 / 3步10秒熔断)"]
        IM["instant_match.py (中英双语高频短路匹配)"]
        HUD["voice_hud.py (Win32 无焦自动隐身浮窗)"]
    end

    subgraph L2["第二层：回环 HTTP UIA 控屏桥 (bridge/, v1.5.0)"]
        HB["http_bridge.py (127.0.0.1 鉴权 / 免锁快路径)"]
        BG["bg_input.py (bg_input / brief_focus / 80ms 探活)"]
        TG["takeover_guard.py (WH_MOUSE_LL / WH_KEYBOARD_LL 瞬停)"]
        PG["privacy_guard.py (窗口拦截 / 全屏截屏打码)"]
        UH["uia_helper.py (JobObject 隔离 / 密码框脱敏)"]
        CLI2["fast_gui.py / bridge-client.ps1"]
    end

    subgraph L1["第一层：零依赖核心模块 (ScreenOps/, PS 5.1+)"]
        PSCLI["cli/screenops.ps1 (CLI + -json 输出)"]
        MOD["ScreenOps.psm1 (19 个导出函数)"]
        NAT["ScreenOpsNative.cs (DPI / GDI / SendInput / UIA)"]
    end

    OS["Windows 10/11 交互桌面 (UIAutomation / GDI / WinRT OCR)"]

    IM --> SG --> VC
    HUD -->|"GET /state (绕过执行锁)"| HB
    VC -->|"POST /stop · /resume · GET /state · /events"| HB
    CLI2 --> HB
    HB --> BG
    HB --> TG
    HB --> PG
    HB --> UH
    BG --> OS
    TG --> OS
    PG --> OS
    UH --> OS
    PSCLI --> MOD --> NAT --> OS
```

## 三大组件能力矩阵

| 组件 | 运行依赖 | 核心场景 | 主要能力 | 安全与稳定性特性 |
| :--- | :--- | :--- | :--- | :--- |
| **`ScreenOps/`**（核心层） | Windows 10/11 自带 PowerShell 5.1 + .NET Framework 4.7+（零第三方依赖） | 无 Python/Node 环境下的桌面回归、填表与 Agent 读屏 | 19 个导出函数、`shot-grid` 物理坐标网格图、30 步原子 `batch`、WinRT OCR、条件等待、9 项自检 | 加载时 `SetProcessDPIAware()`；每步前强制校验前景窗口防误点；用户目录安装无需管理员权限 |
| **`bridge/`**（v1.5.0） | Python 3.10+ 标准库 + `ctypes` + `Pillow`（另配 UIA `server.py`） | 需低延迟 HTTP 控屏、语音急停打断与低打扰后台输入的宿主 | 6 个免锁快路径 + 12 个分发路由 + 9 个 UIA 转发路由；`bg_input` / `brief_focus`；`/hit_test`；`fast_gui.py` 与 `bridge-client.ps1` | 默认绑定 `127.0.0.1`、拒绝空令牌、`hmac.compare_digest` 鉴权、`/health` 不回显用户名、物理接管瞬停、隐私打码、JobObject 超时回收、跨模块 `SendInput` 隔离 |
| **`voice/`**（v1.4.0） | 纯 Python 3.10+ 标准库 + Win32 `ctypes`（零第三方包） | 免手语音指令驱动桌面与实时非打扰状态呈现 | 回环鉴权客户端、四道安全护栏与 JSON 策略扩展、中英高频短路词解析、Win32 分层自动隐身 HUD | 非回环 URL 硬拒绝、`_RedactedSecret` 零令牌泄漏、全屏/游戏静默、高危 8 秒二次确认、代理操作硬拒绝、`WS_EX_NOACTIVATE`（禁 `WS_EX_TOPMOST`） |

## 模块一：零依赖 PowerShell 控屏 CLI（ScreenOps）

### 全部 19 个导出函数与 CLI 命令速查

模块导出函数以 `ScreenOps/ScreenOps.psd1` 为准，CLI 入口为 `ScreenOps/cli/screenops.ps1`（全局加 `-json` 输出结构化对象）：

| 分类 | 导出函数（19 个） | CLI 子命令 | 说明 |
| :--- | :--- | :--- | :--- |
| **读屏与截屏** | `Get-ScreenShot` | `shot` | 全屏、窗口或区域截图（PNG / JPEG）；优先 `PrintWindow`，全黑时回退 `CopyFromScreen` |
| | `Get-ScreenShotGrid` | `shot-grid` / `shot_grid` | 带真实物理像素绝对坐标刻度的网格截图，缩放不失真 |
| | `Get-ScreenWindow` | `windows` | 枚举可见顶层窗口（支持 `-title`、`-all`） |
| | `Get-ScreenControl` | `tree` / `value` | 读取 UIA 控件树（限深度 24），支持按名称/类型筛选 |
| | `Get-ScreenCursor` | `cursor` | 返回当前鼠标物理像素坐标 |
| | `Get-ScreenOcr` | `ocr` | 调用 WinRT OCR（中英文），输出文字行与屏幕绝对坐标 |
| **输入与批处理** | `Set-ScreenCursor` | — | 直接移动指针到指定物理像素坐标 |
| | `Invoke-ScreenClick` | `click` | 坐标、名称或索引点击；优先后台 `InvokePattern`，依次回退 `ClickablePoint` 与边界中心 |
| | `Invoke-ScreenDrag` | `drag` | 平滑插值拖拽（支持 `-DurationMs` 与 Left/Right/Middle，`try/finally` 确保释放按键） |
| | `Invoke-ScreenScroll` | `scroll` | 定点滚轮与水平滚动（支持多显示器负坐标） |
| | `Invoke-ScreenBatch` | `batch` | 最多 30 步的原子 GUI 批处理，每步前校验前台窗口守卫 |
| | `Send-ScreenText` | `type` | `SendInput` + `KEYEVENTF_UNICODE` 逐字符输入（兼容中文与代理对），建议配合 `-click x,y` 聚焦 |
| | `Send-ScreenKey` | `key` | 发送组合键（如 `ctrl+s`、`alt+tab`、`f5`、`ctrl+shift+esc`） |
| | `Set-ScreenValue` | `set` | 通过 `ValuePattern` 直接写入控件值，不抢焦点、不模拟敲键 |
| **条件等待** | `Wait-ScreenWindow` | `wait -window` | 等待窗口出现或消失（`-gone`） |
| | `Wait-ScreenText` | `wait -text` | 轮询 OCR 等待指定文字出现或消失（`-gone`） |
| **窗口管理** | `Set-ScreenWindowState` | `focus` / `min` / `max` / `restore` / `close` | 聚焦（`AttachThreadInput` 辅助）、最小化、最大化、还原或关闭窗口 |
| | `Move-ScreenWindow` | `move` | 移动或调整窗口尺寸，不激活窗口 |
| **诊断与指引** | `Test-ScreenOps` | `doctor` | 运行九项运行环境与 Win32/UIA/OCR 自检 |
| | — | `skill` / `help` | 打印面向 AI Agent 的速查指引（`skills/screenops/SKILL.md`）与命令行帮助 |

### 真实物理坐标网格截图（`shot-grid`）

多模态模型读屏时常因图像缩放导致像素坐标计算偏差。`ScreenOps.Native.RenderGrid` 在按 `-max-width` 缩放图像的同时，将原始屏幕物理像素坐标直接绘制在网格交线上，从而确保缩放后的标签依然对应真实点击坐标。

- 常用参数：`-max-width`（默认 `1280`）、`-grid-step`（默认 `200`）、`-minor-step`（辅助细线，默认 `0`）、`-quality`（JPEG 质量，默认 `80`）、`-png` / `-jpg`、`-r x,y,w,h`、`-o <path>`。
- 返回 JSON 字段包含：`path`、`screen_width`、`screen_height`、`image_width`、`image_height`、`scale`、`bytes` 等。

### 前景守卫原子批处理（`batch`）

单次支持顺序执行 **1–30 步** GUI 操作，支持以下全部 **10 种**步骤类型：`click`、`double_click`、`right_click`、`move`、`drag`、`scroll`、`type`、`key`、`sleep`、`shot_grid`。

- 使用 `-dry-run` 仅执行参数校验与守卫检测，不注入任何真实输入；
- 附加 `-return-shot-grid` 在批次结束后自动附带一张最新网格图供复核；
- 每一步变更输入状态的动作前都会重新校验 `-expect-hwnd` / `-expect-title`，一旦被弹窗抢占焦点立即中止并返回结构化对象：

```json
{
  "ok": false,
  "aborted_at": 2,
  "reason": "foreground_mismatch",
  "expected": { "hwnd": 123456, "title": "记事本" },
  "actual_hwnd": 654321,
  "actual_title": "系统提示",
  "completed_steps": 2
}
```

### 快速安装与常用命令

```powershell
# 1. 克隆并安装至当前用户目录（无需管理员权限，screenops.cmd 内置 ExecutionPolicy Bypass）
git clone https://github.com/3090568928-hub/screenops.git
cd screenops
.\install.ps1 -AddToPath

# 卸载命令：.\uninstall.ps1
# 如需联合环境检测与安装辅助：.\setup.ps1 -DryRun

# 2. 自检、窗口枚举与网格截屏
screenops doctor
screenops windows -json
screenops shot-grid -max-width 1280 -grid-step 200 -quality 80 -o .\grid.jpg -json

# 3. 控件树查询与点击、带聚焦坐标的 Unicode 文本输入
screenops tree -w "记事本" -name "确定" -type Button
screenops click -name "格式(O)" -w "记事本"
screenops type -text "订单号 A1234" -w "记事本" -click 700,400

# 4. 前台守卫批处理（先演练再执行）与 OCR 等待
screenops batch -steps-file .\steps.json -expect-title "记事本" -dry-run -json
screenops batch -steps-file .\steps.json -expect-hwnd 123456 -return-shot-grid -json
screenops ocr -w "记事本" -text
screenops wait -text "完成" -timeout 120

# 5. 输出面向 AI Agent 的速查技能文档
screenops skill
```

## 模块二：回环 HTTP UIA 控屏桥（bridge，v1.5.0）

`bridge/` 为需要远程/跨进程低延迟控屏、语音急停打断与后台输入的宿主提供鉴权 HTTP 服务（默认严格绑定 `127.0.0.1:8799`）。详见 [bridge/README.md](bridge/README.md)。

### 完整 HTTP API 端点清单

全部路由依据 `bridge/http_bridge.py` 实际定义整理；除鉴权失败返回 `401` 外，免锁快路径直接绕过执行锁 `LOCK`，确保重型批处理或卡顿期间急停与状态查询仍可毫秒级响应：

| 分类 | 路由 | 绕过 `LOCK` | 说明 |
| :--- | :--- | :---: | :--- |
| **控制与观测** | `GET /health` | 是 | 健康检查（返回 `ok`/`pid`/`session`/`port`/`time`/`features`，不回显 `USERNAME`） |
| | `GET /state` | 是 | 轻量状态快照（`busy`、`active_run_id`、`active_op`、`takeover`、`foreground`、`privacy`、`event_seq`） |
| | `GET /events` | 是 | 200 条环形事件缓冲（查询参数 `since`、`limit`） |
| | `POST /stop` | 是 | 立即中止在途 `/batch` 或 `/drag_xy`（支持 `reason`，如 `voice_barge_in`、`api_stop`） |
| | `POST /resume` | 是 | 清除接管暂停标志（`TAKEOVER.resume()`） |
| | `GET/POST /hit_test` | 是 | 快速坐标命中窗口探测（参数 `x`、`y`、`timeout_ms`，异常坐标返回 `400`） |
| **截图与批处理** | `POST /shot` | 否 | 单窗口或全屏截图（全屏自动调用 `PRIVACY.redact_image` 涂黑隐私窗口） |
| | `POST /shot_grid` | 否 | 带真实绝对坐标网格的缩放截图（全屏同样执行隐私打码） |
| | `POST /batch` | 否 | 多步顺序执行（受 `takeover_guard` 与前景窗口校验保护） |
| **后台与焦点输入** | `POST /activate` | 否 | 默认走 `bg_input.brief_focus`（传 `brief_focus: false` 可回退旧路径） |
| | `POST /brief_focus` | 否 | 带 80ms 探活与安全门禁的短暂聚焦及内联点击/快捷键/文本输入 |
| | `POST /bg_click` | 否 | 后台定向点击（含叶子窗口穿透与控件分类策略） |
| | `POST /bg_keys` | 否 | 后台定向键盘输入（组合键自动识别是否需短聚焦） |
| **坐标与键鼠** | `POST /click_xy` | 否 | 物理像素坐标点击（支持 `button`） |
| | `POST /move_xy` | 否 | 物理像素坐标移动 |
| | `POST /drag_xy` | 否 | 可中断平滑拖拽（`x1`/`y1`/`x2`/`y2`/`button`/`steps`/`duration_ms`） |
| | `POST /scroll` | 否 | 指定坐标滚轮事件（`delta`/`x`/`y`） |
| | `POST /keys` | 否 | 发送 `chord`、`chords` 或 Unicode `text` |
| **UIA 转发路由** | `POST /windows` | 否 | 转发 `uia.win_list` |
| | `POST /dump` | 否 | 经 `uia_helper` 在 JobObject 隔离超时子进程中抓取控件树并脱敏密码框 |
| | `POST /click` | 否 | 隐私校验后转发 `uia.ui_click` |
| | `POST /set` | 否 | 隐私校验后转发 `uia.ui_set` |
| | `POST /diff` | 否 | 隐私校验后转发 `uia.ui_diff` |
| | `POST /ocr` | 否 | 隐私校验后转发 `uia.ocr_read` |
| | `POST /ocr_find` | 否 | 隐私校验后转发 `uia.ocr_find` |
| | `POST /detect` | 否 | 隐私校验后转发 `uia.ui_detect` |
| | `POST /screen_diff` | 否 | 转发 `uia.screen_diff` |

### v1.5.0 后台低打扰输入（`bg_input.py`）

- **`brief_focus` / `bg_click` / `bg_keys`**：针对不同窗口类别（Win32 原生、GroupBox 容器穿透、Chromium/Embedded WebView、UWP DirectUI 等）选取最低打扰的投递方式，严禁使用 `SetKeyboardState`、主进程 MSAA/oleacc 或 `keybd_event(0x12)`。
- **双窗口 80ms 探活与全屏门禁**：通过 `SendMessageTimeoutW`（`PROBE_TIMEOUT_MS = 80`）在挂接前检测目标窗口是否假死；经 `SHQueryUserNotificationState` 拦截 `QUNS_BUSY` / `QUNS_RUNNING_D3D_FULL_SCREEN` / `QUNS_PRESENTATION_MODE` 全屏场景（可按需 `force_fullscreen`）。
- **代理进程硬保护**：内置 `PROXY_STACK_PROCESSES`（`sing-box.exe`、`proxybridge.exe`、`v2rayn.exe`、`perappproxy.exe` 及前缀 `perappproxy`），拒绝后台注入以防误触网络代理栈。
- **`UIA_BRIDGE_P0_ENABLED` 特性开关**：默认为 `1`（启用 `brief_focus` 与 `bg_input` 特性并在 `/health.features` 回报）；设为 `0` / `false` / `no` / `off` 可一键回退至旧版路径。
- **`SendInput` 跨模块冲突根治**：`http_bridge.py` 与 `takeover_guard.py` 改用独立 `ctypes.WinDLL("user32")` / `ctypes.WinDLL("kernel32")` 实例，并将 `SendInput.argtypes` 统一声明为 `[wintypes.UINT, ctypes.c_void_p, ctypes.c_int]`，消除多模块各自定义 `INPUT` 结构体引发的 `ArgumentError`；同时在注入鼠标移动/点击事件时同步刷新 `_last_pt`，避免误触发人工接管暂停。

### 三道运行时防护

1. **物理键鼠接管瞬停（`takeover_guard.py`）**：后台 `WH_MOUSE_LL` / `WH_KEYBOARD_LL` 低级钩子严格过滤注入标志（`LLMHF_INJECTED` / `LLKHF_INJECTED`）；物理鼠标累计移动 `>= 12px`、按下任意鼠标键或敲击物理 `Esc`/按键时立即置位停止事件，中止 `/batch` 或 `/drag_xy`（`human_takeover`）并异步释放全部 11 个修饰键。
2. **隐私窗口拦截与截屏打码（`privacy_guard.py`）**：按 `mtime_ns` 热加载 `privacy_policy.json`（模板见 `bridge/privacy_policy.example.json`），拦截密码管理器与安全中心等单窗口查询/操作（`privacy_excluded`），豁免终端与编辑器进程的标题关键字误伤；全屏 `/shot` 与 `/shot_grid` 自动以 `[PRIVACY REDACTED]` 涂黑覆盖隐私窗口并返回 `redacted_regions`。
3. **Win32 JobObject 超时隔离与密码脱敏（`uia_helper.py`）**：`/dump` 默认在绑定 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 的子进程内执行并按 `timeout_ms` 强制清理子进程与孙进程树（`uia_timeout`），同时将 `IsPassword` 元素脱敏为 `protected: true`、`n: "[PROTECTED]"`。

### 环境变量配置与客户端速查

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `UIA_BRIDGE_HOST` | `127.0.0.1` | 服务端监听地址（默认仅回环） |
| `UIA_BRIDGE_PORT` | `8799` | 服务端监听端口 |
| `UIA_BRIDGE_ALLOW` | `127.0.0.1,::1` | 允许访问的来源 IP 白名单（逗号分隔） |
| `UIA_BRIDGE_TOKEN` / `BRIDGE_TOKEN` | 未设置 | 显式令牌（若变量存在但为空，服务直接 `SystemExit` 拒启） |
| `UIA_BRIDGE_TOKEN_FILE` / `SCREENOPS_TOKEN_FILE` | `bridge/.screenops_token` | 令牌文件路径（空文件同样拒启；不存在时自动生成随机令牌） |
| `UIA_BRIDGE_P0_ENABLED` | `1` | `bg_input` / `brief_focus` 特性开关（`0`/`false`/`no`/`off` 关闭） |
| `UIA_SERVER_DIR` | 未设置 | 外部 UIA 后端 `server.py` 所在目录 |
| `UIA_BRIDGE_BASE` | `http://127.0.0.1:8799` | `fast_gui.py` 默认连接地址 |

- **Python CLI（`bridge/fast_gui.py`）**：子命令 `health`、`state`、`stop`、`events`、`shot-grid`、`batch`。
- **PowerShell 客户端（`bridge/bridge-client.ps1`）**：`Invoke-BridgeHealth`、`Stop-Bridge`、`Get-BridgeState`、`Get-BridgeEvents`、`Get-BridgeWindows`、`Get-BridgeDump`、`Click-Bridge`、`Set-BridgeValue`、`Get-BridgeShot`、`Get-BridgeGridShot`、`Invoke-BridgeBatch`、`Activate-BridgeWindow`、`Click-BridgeAt`、`Send-BridgeText`、`Send-BridgeChord`、`Get-BridgeOcr`、`Resolve-BridgeTarget`、`Click-BridgeTarget`。

## 模块三：语音控屏闭环与无焦浮窗（voice，v1.4.0）

纯 Python 标准库 + Win32 `ctypes` 实现，零第三方 Python 依赖，直接对接 `bridge/` 回环鉴权接口。详见 [voice/README.md](voice/README.md)。

| 模块 | 核心职责 |
| :--- | :--- |
| `voice/bridge_v3_client.py` | 仅允许 `127.0.0.1` / `localhost` / `::1` 且绕过系统代理；低延迟 `/state`（`50ms`）、`/stop`（`50ms`）、先查后放行的受保护 `/resume` 及 `/events`（`500ms`）；`_RedactedSecret` 确保日志/异常/`repr` 零令牌泄漏 |
| `voice/safety_guard.py` | 四道强制安全护栏（全屏/游戏免打扰、高危二次确认 + 代理硬禁令、执行预算熔断、ASR 过滤），支持 JSON 策略文件动态扩展 |
| `voice/instant_match.py` | 中英双语高频桌面控制短路匹配（急停、确认/取消/恢复、音频输出切换、音量增减/静音/百分比、窗口与桌面切换、翻页滚轮、`再来一次`/`again` 重复与快捷键） |
| `voice/voice_hud.py` | 纯 Win32 GDI 分层状态浮窗（兼容 `pythonw.exe` 无控制台运行），状态变更即时无焦浮现 |

### 四道安全护栏参数

| 护栏 | 默认阈值（`safety_guard.py`） | 行为说明 |
| :--- | :--- | :--- |
| 全屏/游戏免打扰 | 排除桌面与任务栏外壳，支持 `game_patterns` 扩展 | 全屏或命中游戏进程时仅播报提示，禁止注入键鼠或切窗动作 |
| 高危二次确认与代理硬禁令 | `confirm_timeout_s = 8.0` | 关机/重启/删除/清空/格式化/释放显存/结束进程须 8 秒内二次确认；系统网络代理/隧道启停指令始终硬拒绝 |
| 多步执行预算熔断（`ExecutionBudget`） | `max_steps = 3`、`max_duration_s = 10.0` | 超出步数或时长上限立即触发 `/stop` 熔断 |
| ASR 转写过滤 | `min_chars = 2`、`min_confidence = 0.5` | 自动丢弃空文本、去标点过短或低置信度噪声识别 |

### 无焦自动隐身 HUD

- 窗口样式严格锁定 `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED`（严禁 `WS_EX_TOPMOST`），配合 `SW_SHOWNOACTIVATE` 与 `MA_NOACTIVATE`，绝不抢占前景焦点。
- 默认开启 `--auto-hide`，空闲超过 `--idle-hide-s 3.0` 秒后执行 `SW_HIDE` 隐藏；游戏态默认保持隐藏，仅在显式唤醒时短暂提示“游戏静默中”（`2.0s`）。

```powershell
$env:BRIDGE_TOKEN = '<your-ephemeral-loopback-token>'
python -B .\voice\voice_hud.py --dry-run --no-net
pythonw .\voice\voice_hud.py --auto-hide --idle-hide-s 3.0
```

## 目录结构与离线单测

```text
screenops/
├── .github/workflows/ci.yml        # GitHub Actions Windows 离线 CI
├── ScreenOps/
│   ├── ScreenOps.psd1              # 模块清单（v1.5.0，19 个导出函数）
│   ├── ScreenOps.psm1              # PowerShell 核心逻辑
│   ├── ScreenOpsNative.cs          # C# 原生封装（DPI / GDI / SendInput / UIA）
│   └── cli/screenops.ps1           # CLI 入口（支持 -json）
├── bridge/
│   ├── http_bridge.py              # 回环鉴权 HTTP 服务（v1.5.0）
│   ├── bg_input.py                 # 后台低打扰输入与 brief_focus
│   ├── takeover_guard.py           # 物理键鼠接管瞬停钩子
│   ├── privacy_guard.py            # 隐私窗口拦截与截屏打码
│   ├── privacy_policy.example.json # 隐私策略示例
│   ├── uia_helper.py               # JobObject 超时隔离与密码框脱敏
│   ├── fast_gui.py                 # Python CLI 客户端
│   ├── bridge-client.ps1           # PowerShell 客户端函数库
│   ├── test_bridge_p0.py           # P0 离线单测（16 项）
│   ├── test_bridge_v2.py           # v2 离线单测
│   ├── test_bridge_v3.py           # v3 离线单测
│   └── README.md
├── voice/
│   ├── bridge_v3_client.py         # 回环鉴权客户端
│   ├── safety_guard.py             # 四道安全护栏与 ExecutionBudget
│   ├── instant_match.py            # 中英双语高频指令匹配
│   ├── voice_hud.py                # Win32 无焦自动隐身浮窗
│   └── README.md
├── tests/
│   ├── smoke.ps1                   # 记事本端到端冒烟脚本
│   ├── test_v2_features.ps1        # PowerShell 非破坏性单测（23 项）
│   ├── test_voice_client_and_guard.py
│   ├── test_voice_hud.py
│   └── test_voice_instant_match.py
├── docs/                           # capabilities.md / cookbook.md / troubleshooting.md
├── skills/screenops/SKILL.md       # Agent 速查指引
├── install.ps1 / uninstall.ps1 / setup.ps1 / get-screenops.ps1 / publish.ps1
├── CHANGELOG.md
└── README.md
```

全仓离线测试（共 **86** 项，含 `bridge` 45 + `tests` 18 + PowerShell 23，零真实端口 `8799` 依赖）：

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'

python -B -m unittest discover -s bridge -p "test_*.py" -v   # 45 项（含 2 项外部可选跳过）
python -B -m unittest discover -s tests -p "test_*.py" -v    # 18 项
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tests/test_v2_features.ps1  # 23 项
```

## 系统要求与权限边界

| 项目 | 要求 / 说明 |
| :--- | :--- |
| 操作系统 | Windows 10 1809+ 或 Windows 11 |
| PowerShell / .NET | 系统自带 PowerShell 5.1（或 7.x），.NET Framework 4.7+ |
| 可选层运行时 | `bridge/` 需 Python 3.10+ 与 `Pillow`；`voice/` 仅需 Python 3.10+ 标准库 |
| 磁盘占用 | 核心层 `< 1 MB`，用户目录安装无需管理员权限 |
| 权限与系统限制 | 无法操作 UAC 提权安全桌面、登录界面、锁屏桌面或屏蔽 `SendInput` 的全屏独占反作弊游戏；操作管理员窗口需自身同权提权 |
| OCR 语言依赖 | 取决于 Windows 本机已安装的 OCR 语言包（通常预装 `en-US` 与 `zh-Hans-CN`） |

## 常见问题排障

| 现象 | 常见原因 | 处理方式 |
| :--- | :--- | :--- |
| 提示禁止运行脚本 | PowerShell 执行策略限制 | 执行 `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`，或通过内置 `-ExecutionPolicy Bypass` 的 `screenops.cmd` 调用 |
| `No window title matching` | 标题不一致或窗口最小化 | 使用 `screenops windows -all` 查看完整标题（注意全角括号） |
| 点击或输入无效 | 目标为提权窗口或焦点不在输入框 | 对提权窗口使用管理员终端运行；输入文本建议配合 `-click x,y` 明确聚焦 |
| 截屏坐标整体偏移 | 多显示器 DPI 缩放不一致 | 模块加载已启用 DPI 感知；多屏环境建议统一各屏缩放比例并优先使用 `shot-grid` |
| `bridge/` 启动报 `FATAL: empty ... token` | 令牌环境变量或令牌文件为空 | 删除空令牌文件让服务自动生成，或通过 `UIA_BRIDGE_TOKEN` / `BRIDGE_TOKEN` 传入有效随机令牌 |
| `bridge/` 返回 `401 ip_not_allowed` | 来源地址不在白名单 | 默认仅放行 `127.0.0.1,::1`；如需调整请显式设置 `UIA_BRIDGE_ALLOW` |
| OCR 返回空结果 | 区域过小或字体过细 | 放大目标区域或先用 `shot` 导出图像确认内容清晰度与语言包 |

更多排查详情参见 [docs/troubleshooting.md](docs/troubleshooting.md)。

---

<details>
<summary>English Documentation</summary>

# ScreenOps (v1.5.0)

**Repository:** <https://github.com/3090568928-hub/screenops>

A three-layer Windows desktop automation and safe control toolkit built for AI agents and scripts:

1. **Zero-Dependency PowerShell Core (`ScreenOps/`, PS 5.1+)**: 19 exported functions powered solely by built-in UIAutomation, GDI, `SendInput`, and WinRT OCR. Includes physical-pixel coordinate grid screenshots (`shot-grid`), 30-step foreground-guarded atomic batching (`batch`, 10 ops, `-dry-run`, `foreground_mismatch` abort), smooth drag/scroll, Unicode text input, OCR waits, and `doctor` 9-item diagnostics.
2. **Loopback HTTP UIA Bridge (`bridge/`, v1.5.0)**: Optional authenticated HTTP server defaulting strictly to `127.0.0.1:8799` with `hmac.compare_digest` constant-time token auth, empty-token startup refusal, and no `USERNAME` disclosure on `/health`. Exposes lock-bypassing `/health`, `/state`, `/events`, `/stop`, `/resume`, and `/hit_test` routes, plus v1.5.0 low-disruption background input (`bg_input.py`: `bg_input`, `brief_focus`, 80ms `SendMessageTimeoutW` probe, fullscreen gate, proxy-stack hard protection, and `UIA_BRIDGE_P0_ENABLED` flag). Fixes cross-module `SendInput` struct conflicts via isolated `ctypes.WinDLL` handles and `c_void_p`. Includes `takeover_guard.py`, `privacy_guard.py`, and `uia_helper.py` (Win32 JobObject timeout isolation and password masking). See [bridge/README.md](bridge/README.md).
3. **Voice Control & Non-Activating HUD (`voice/`, v1.4.0)**: Pure Python stdlib + Win32 `ctypes` closed-loop client (`bridge_v3_client.py`), four safety rails (`safety_guard.py`: fullscreen/game quiet mode, 8s confirmation for destructive verbs with hard denial for proxy changes, 3-step/10s `ExecutionBudget` `/stop` breaker, ASR filter), bilingual command matcher (`instant_match.py`), and an auto-hiding non-activating layered HUD (`voice_hud.py`, `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED`, never `WS_EX_TOPMOST`). See [voice/README.md](voice/README.md).

## Quick Start & Tests

```powershell
# Per-user install (no admin required)
.\install.ps1 -AddToPath
screenops doctor
screenops shot-grid -max-width 1280 -grid-step 200 -quality 80 -o .\grid.jpg -json
screenops batch -steps-file .\steps.json -expect-title "Notepad" -dry-run -json

# Offline test suites (86 tests total, zero live port 8799 needed)
python -B -m unittest discover -s bridge -p "test_*.py" -v   # 45 tests (2 optional skipped)
python -B -m unittest discover -s tests -p "test_*.py" -v    # 18 tests
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tests/test_v2_features.ps1  # 23 tests
```

## License

[MIT](LICENSE)

</details>
