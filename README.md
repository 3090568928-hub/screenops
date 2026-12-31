# Windows 零依赖桌面自动化与控屏工具（ScreenOps）

> 基于系统自带 PowerShell 5.1 的截图、控件树、OCR、批处理与可选语音控屏套件。

[![CI](https://github.com/3090568928-hub/screenops/actions/workflows/ci.yml/badge.svg)](https://github.com/3090568928-hub/screenops/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-475569)](LICENSE)

## 核心能力

- **零依赖原生能力**：仅依赖 Windows 10/11 自带的 PowerShell 5.1、UIAutomation、GDI、`SendInput`（Unicode 逐字符注入）与 WinRT OCR，不依赖 Python、Node.js 或第三方可执行文件。
- **真实坐标网格截图（`shot-grid`）**：按 `MaxWidth` 缩放时仍标注物理像素绝对坐标，便于多模态模型精确读屏与定位。
- **前景守卫原子批处理（`batch`）**：单批支持最多 30 步 GUI 动作（点击、拖拽、滚轮、输入、快捷键等）与 `-dry-run` 预览；每步前校验 `-expect-hwnd` / `-expect-title`，遇弹窗抢焦即刻中止并返回结构化状态。
- **可选回环 HTTP 桥接（`bridge/`，v1.5.0）与语音控屏（`voice/`，v1.4.0）**：`bridge/` 提供带令牌鉴权、物理键鼠瞬停、隐私窗口打码、后台输入（`bg_input` / `brief_focus`）、`/hit_test` 与 `/stop` `/state` `/events` `/resume` 接口（详见 [bridge/README.md](bridge/README.md)）；`voice/` 提供纯标准库 + Win32 `ctypes` 闭环客户端、四道安全守卫与无焦自动隐身 HUD（详见 [voice/README.md](voice/README.md)）。

## 快速开始

安装到当前用户目录，无需管理员权限（`screenops.cmd` 内置 `-ExecutionPolicy Bypass`）：

```powershell
git clone https://github.com/3090568928-hub/screenops.git
cd screenops
.\install.ps1 -AddToPath

# 九项环境自检与窗口枚举
screenops doctor
screenops windows -json

# 带真实绝对坐标刻度的截图与控件树检索
screenops shot-grid -max-width 1280 -grid-step 200 -quality 80 -o .\grid.jpg -json
screenops tree -w "记事本"
screenops click -name "格式(O)" -w "记事本"

# 前台窗口守卫原子批处理（先校验再执行）
screenops batch -steps-file .\steps.json -expect-title "记事本" -dry-run -json
screenops batch -steps-file .\steps.json -expect-title "记事本" -return-shot-grid -json

# 窗口文字 OCR 与条件等待
screenops ocr -w "记事本" -text
screenops wait -text "完成" -timeout 120
```

卸载执行 `.\uninstall.ps1`。面向 AI agent 的速查指引可通过 `screenops skill` 打印（位于 `skills/screenops/SKILL.md`）；常见问题见 [docs/troubleshooting.md](docs/troubleshooting.md)。

## 设计原则与安全边界

- **DPI 与焦点可靠性**：加载时启用 `SetProcessDPIAware()` 保证截图像素与点击坐标一致；输入文字前建议配合 `-click x,y` 明确聚焦输入框。
- **权限与系统边界**：无法操作 UAC 提权安全桌面、锁屏界面或屏蔽 `SendInput` 的全屏独占游戏；OCR 语言取决于本机已安装的 Windows 语言包。
- **桥接与语音安全边界**：`bridge/` 默认仅允许回环地址 `127.0.0.1,::1`；`voice/` 内置全屏/游戏免打扰守卫、高危动词 8 秒二次确认、系统代理操作硬拒绝、单轮 3 步 / 10 秒熔断器及严格 `WS_EX_NOACTIVATE`（无 `WS_EX_TOPMOST`）浮窗策略。
- **全结构化 JSON 输出**：全部 CLI 子命令支持 `-json` 便于脚本与 agent 解析；`tree` / `click -index` 为快照序号，生产脚本建议优先使用 `-name` 或 `AutomationId`。

---

<details>
<summary>English Documentation</summary>

# ScreenOps

**Repository:** <https://github.com/3090568928-hub/screenops>

Zero-dependency Windows GUI automation and screen inspection powered solely by built-in **PowerShell 5.1**, UIAutomation, GDI, `SendInput`, and WinRT OCR — no Python, Node.js, AutoHotkey, or external binaries required.

## Core Capabilities

- **Read**: full-screen/window/region screenshots (`shot`), real physical-pixel coordinate grid screenshots (`shot-grid`), top-level window enumeration (`windows`), UIA control tree (`tree`), and built-in WinRT OCR (`ocr`).
- **Act**: coordinate/name/index click (prefers UIA `InvokePattern`, falls back to click-point), smooth drag, scroll, Unicode `SendInput` text entry (`type`), key chords (`key`), `ValuePattern` set (`set`), and atomic multi-step batching (`batch`, up to 30 steps with `-dry-run` and foreground window guard).
- **Wait & Manage**: `wait` for window or OCR text appearance/disappearance; `focus`, `min`, `max`, `restore`, `close`, and `move` window actions.
- **Diagnostics**: `doctor` runs a 9-item self-check; all subcommands emit structured JSON with `-json`.

## Installation

Per-user installation (no administrator privileges required):

```powershell
git clone https://github.com/3090568928-hub/screenops.git
cd screenops
.\install.ps1 -AddToPath
```

Uninstall with `.\uninstall.ps1`. Modules are installed under `Documents\WindowsPowerShell\Modules\ScreenOps` and the CLI wrapper under `.screenops\screenops.cmd` (which passes `-ExecutionPolicy Bypass`).

## Quick Start

```powershell
screenops doctor
screenops windows -json
screenops shot-grid -max-width 1280 -grid-step 200 -quality 80 -o .\grid.jpg -json
screenops tree -w "Notepad"
screenops click -name "OK" -w "Dialog"
screenops type -text "hello world" -w "Notepad" -click 700,400
screenops batch -steps-file .\steps.json -expect-title "Notepad" -dry-run -json
screenops ocr -w "Notepad" -text
screenops wait -text "Done" -timeout 120
```

## Optional Components

- **`bridge/` (v1.5.0 HTTP UIA Bridge)**: Authenticated loopback-only (`127.0.0.1,::1`) HTTP control plane with physical input pause, privacy window masking, Win32 JobObject timeouts, background input (`bg_input` / `brief_focus`), `/hit_test`, and `/stop`, `/state`, `/events`, `/resume` endpoints. See [bridge/README.md](bridge/README.md).
- **`voice/` (v1.4.0 Voice Control Suite)**: Zero-third-party-dep Python stdlib + Win32 `ctypes` client with four safety layers (fullscreen/game quiet mode, 8s confirmation for destructive verbs with hard denial for proxy changes, 3-step/10s execution budget circuit breaker, ASR confidence filter) and a non-activating auto-hiding layered HUD (`WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED`, never `WS_EX_TOPMOST`). See [voice/README.md](voice/README.md).

## Requirements & Boundaries

- Windows 10 1809+ or Windows 11, PowerShell 5.1 (or 7.x), .NET Framework 4.7+, disk `< 1 MB`.
- Cannot drive elevated UAC prompts, secure/lock desktops, or fullscreen-exclusive games blocking `SendInput`.
- OCR language support depends on installed Windows OCR language packs.

## License

[MIT](LICENSE)

</details>
