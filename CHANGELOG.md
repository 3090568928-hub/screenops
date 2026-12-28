# Changelog

## 1.3.0 — 2026-12-28

新增可选的 HTTP UIA 控屏桥 v3（`bridge/`），在 100% 保留原有零依赖 PowerShell `ScreenOps` 模块兼容的同时，补齐物理接管瞬停、隐私窗口拦截打码、JobObject 超时隔离与低延迟语音打断控制底座。

**新增（`bridge/`）**
- `takeover_guard.py`：`WH_MOUSE_LL` / `WH_KEYBOARD_LL` 低级钩子，严格过滤注入事件（`LLMHF_INJECTED` / `LLKHF_INJECTED`）；物理鼠标累计移动 `>=12px`、鼠标按下、物理 `Esc`/按键即刻中止 `/batch` 或 `/drag_xy`（`human_takeover`）并异步释放 11 个修饰键。
- `privacy_guard.py` + `privacy_policy.example.json`：按 `mtime_ns` 热加载隐私窗口黑名单与豁免列表；单窗口请求拦截返回 `privacy_excluded`，全屏/区域 `/shot` 与 `/shot_grid` 自动涂黑遮罩（`[PRIVACY REDACTED]`）并返回 `redacted_regions`。
- `uia_helper.py`：基于 Win32 JobObject（`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`）隔离执行 `/dump` 并按 `timeout_ms` 回收子进程与孙进程树；识别 `IsPassword` 并脱敏为 `protected: true`, `n: "[PROTECTED]"`。
- `http_bridge.py`：新增绕过执行锁 `LOCK` 的低延迟控制与观测路由 `POST /stop`、`GET /state`、`GET /events`（200 条环形事件队列）、`POST /resume`；`/health` 更新为 7 项 features；修复 token 文件未关闭的 `ResourceWarning`。
- `fast_gui.py` / `bridge-client.ps1`：新增 `stop` / `state` / `events` CLI 子命令与 `Stop-Bridge` / `Get-BridgeState` / `Get-BridgeEvents` 函数。
- `test_bridge_v2.py` / `test_bridge_v3.py`：离线单测全绿，默认仅允许 `127.0.0.1,::1` 且无硬编码本机路径或私钥。

## 1.2.0 — 2026-12-26

新增真实坐标网格截图、前台防误点原子批处理、平滑拖拽与多屏定点滚轮增强，并补齐非破坏性测试套件与可移植路径修复。

**新功能**
- `Get-ScreenShotGrid`（CLI `shot-grid` / `shot_grid`）：基于 .NET `System.Drawing` 的 `ScreenOps.Native.RenderGrid`，绘制半透明主网格（默认 `200px`）与辅助细线（默认 `100px`），即使按 `-MaxWidth` 缩放，仍标注**真实屏幕绝对像素坐标**；返回含 `path`、`screen_width`、`screen_height`、`image_width`、`image_height`、`scale`、`bytes` 等字段的结构化对象。
- `Invoke-ScreenBatch`（CLI `batch`）：单次顺序执行最多 30 步 GUI 操作（支持 `click`、`double_click`、`right_click`、`move`、`drag`、`scroll`、`type`、`key`、`sleep`、`shot_grid`），支持 JSON 字符串或 `-StepsFile`、`-DryRun` 纯校验模拟与 `-ReturnShotGrid` 末尾附带网格截图。
- **前台窗口防误点守卫**：每一步会改输入状态的动作前校验 `-ExpectForegroundHwnd` / `-ExpectForegroundTitle`；一旦焦点被弹窗或切屏抢走立即中止，返回 `{ ok: false, aborted_at, reason: "foreground_mismatch", expected, actual_hwnd, actual_title, completed_steps }`。
- `Invoke-ScreenDrag` 增强：新增 `-X1/-Y1/-X2/-Y2` 别名、`-DurationMs`（自动换算每步延迟）、`-Button Left|Right|Middle`，并用 `try/finally` 保证异常时必定释放鼠标按键。
- `Invoke-ScreenScroll` 增强：按显式传参判定定点滚动（支持多显示器负坐标），新增 `-Delta` 别名，支持 `SupportsShouldProcess` (`-WhatIf`)。

**修复与对齐**
- 模块版本（`ScreenOps.psd1` / `ScreenOps.psm1`）统一对齐为 `1.2.0`，导出函数扩展至 19 个。
- 将 C# 原生与 UIA 封装层拆分为独立的 `ScreenOps/ScreenOpsNative.cs`（通过 `Add-Type -Path` 编译），结构更清晰并减少杀毒软件误报。
- `setup.ps1`：移除硬编码个人目录路径，改用 `$env:LOCALAPPDATA`。
- CLI `screenops.ps1`：防御 `-h` 布尔标志误解析为 `hwnd`，完善 `drag`/`scroll` 参数兼容。
- 新增 `tests/test_v2_features.ps1` 非破坏性验证套件（零真实键鼠点击，覆盖网格缩放数学、30 步上限、DryRun、真实/模拟前台失配中止、拖拽/滚轮参数校验与 CLI JSON 输出）。

## 1.1.0 — 2026-12-09

新增 `setup.ps1`:一次运行覆盖两条屏幕操作路线。

- 检测并安装 DSH 桌面插件 `@momasiku/dsh-pilot`(提供 `desktop_control` /
  `desktop_sequence` / `screen_view` / 蓝色操作横幅)与 `dsh-computer-use-win`
  (提供 wincu 的 26 个工具)到指定 profile,已装则跳过
- 安装 ScreenOps 模块与 `screenops` 命令
- 把 `skills/screenops` 拷贝到 `%USERPROFILE%\.dsh\skills`,DSH 重启后即可作为技能加载
- `-DryRun` 打印计划不改动;`-SkipDsh` / `-SkipScreenOps` / `-NoSkill` 分别跳过
- 结尾输出逐项状态表(ok / failed / skipped / planned),任一 failed 时退出码为 1

文档:README 增加"方式零:两条路一起装",说明四个步骤与开关。

## 1.0.0 — 2026-12-09


首次发布。

**读**
- `Get-ScreenShot`:全屏 / 窗口 / 区域截图,PNG 与 JPEG(可调质量),窗口截图走 `PrintWindow(PW_RENDERFULLCONTENT)`,全黑时自动回退屏幕截取
- `Get-ScreenWindow`:可见顶层窗口枚举(句柄、标题、进程、位置尺寸、最小化/最大化)
- `Get-ScreenControl`:UIA 控件树,限深度 24,可按名字/控件类型筛选,支持包含离屏元素
- `Get-ScreenCursor`:物理像素坐标
- `Get-ScreenOcr`:WinRT OCR,中英文,按行返回文本 + 屏幕绝对坐标

**等**
- `Wait-ScreenWindow`:等窗口出现 / 消失
- `Wait-ScreenText`:等 OCR 文字出现 / 消失

**动作**
- `Invoke-ScreenClick`:UIA `InvokePattern` → `ClickablePoint` → `BoundingRectangle` 中心三级回退,支持左右中键、单击/双击、按名字/索引/坐标
- `Invoke-ScreenDrag`:插值路径拖拽
- `Invoke-ScreenScroll`:滚轮,支持水平
- `Send-ScreenText`:`SendInput` + `KEYEVENTF_UNICODE`,中文/符号安全,可先聚焦并点击输入框
- `Send-ScreenKey`:组合键解析(`ctrl+shift+esc`、`f5`、`alt+tab`)
- `Set-ScreenValue`:通过 `ValuePattern` 直接写控件值,不抢焦点不敲键
- `Set-ScreenWindowState`:聚焦 / 最小化 / 最大化 / 还原 / 关闭,聚焦走 `AttachThreadInput` 提升成功率并校验前台
- `Move-ScreenWindow`:移动与缩放,不激活窗口

**工具**
- `Test-ScreenOps`:九层自检
- `screenops` CLI:全部能力 + `-json` 输出
- `install.ps1` / `uninstall.ps1` / `get-screenops.ps1`:用户目录内安装,可选 PATH 与 profile 集成
- `tests/smoke.ps1`:端到端冒烟测试,用临时记事本窗口验证 13 项行为

**修复的已知坑**
- DPI 感知在模块加载时设置,保证截图坐标 = 物理像素 = 点击坐标
- OCR 的 `BoundingRect` 在 PowerShell 里会被当成集合,显式取首元素避免 `op_Addition` 错误
- CLI 不使用 `[CmdletBinding()]`,避免 `-o` / `-w` / `-h` 被 PowerShell 通用参数截获
