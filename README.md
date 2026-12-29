# ScreenOps

**用 PowerShell 5.1 直接操作 Windows 屏幕:截图、窗口/控件发现、鼠标键盘注入、内置 OCR。零第三方依赖。**

Windows 10/11 自带的 UIAutomation、GDI、SendInput 和 WinRT OCR 就够了 —— 不装 Python,不装 Node,不装 AutoHotkey,不下载任何 exe。装完就是一条 `screenops` 命令。

```
screenops windows                             # 列出所有可见窗口
screenops shot-grid -o .\grid.jpg -json       # 带真实屏幕绝对坐标网格的截图（多模态直读）
screenops tree -w "记事本"                     # 读窗口的控件树(UIA)
screenops click -name "格式(O)" -w "记事本"     # 按控件名点击,不用猜坐标
screenops batch -steps-file .\steps.json -expect-title "记事本" -return-shot-grid -json
screenops type -text "你好 world"              # 中文/emoji 都能打
screenops ocr -w "记事本" -text                # 把窗口文字读成文本
```

---

## 为什么是它

给"机器上没装任何运行时"的 Windows 用。典型场景:

- 目标机只有系统自带的 PowerShell 5.1
- 要在没有 UI 自动化框架的机器上做 GUI 回归、批量操作、抢单、填表
- 要让 AI agent 能"看屏幕、点屏幕",但不想引入一堆依赖
- 想在没有管理员权限的机器上跑(装到用户目录,不碰 `Program Files`)

能做的:
- **读**:全屏/窗口/区域截图(PNG/JPEG)、**真实绝对坐标网格截图(`shot-grid`)**、窗口枚举、UIA 控件树、控件查找、OCR(中英)
- **写**:坐标点击、控件名点击、双击、右键、中键、平滑拖拽(`-DurationMs`/左中右键)、定点滚轮(支持多屏负坐标)、Unicode 文本输入、组合键、**前台窗口守卫原子批处理(`batch`，最多 30 步 + `-DryRun`)**
- **等**:等窗口出现/消失、等 OCR 文字出现/消失
- **管**:聚焦、最小化、最大化、还原、关闭、移动、缩放窗口

不能做的(诚实说明):
- 不能操作 UAC 提权后的安全桌面、登录界面、锁屏
- 不能绕过某些游戏/反作弊的全屏独占(它们屏蔽 SendInput)
- 不能在没有安装对应 OCR 语言包的 Windows 上识别该语言(系统自带 en-US 和 zh-Hans-CN 通常够)
- 不是 RPA 平台,没有录制回放、流程设计器、截图对比

---

## 安装

### 方式零:两条路一起装(推荐)

如果你想让目标机既能被 DSH 的 AI 直接操作屏幕(带蓝色横幅、Esc 中断),又能在没有 DSH 的情况下用命令行操作屏幕:

```powershell
# 下载解压后,在仓库根目录执行
.\setup.ps1
```

它会**只装缺的**,已经装过的自动跳过:

| 步骤 | 装什么 | 效果 |
|---|---|---|
| 1 | `@momasiku/dsh-pilot` | DSH 里的 `desktop_control` / `desktop_sequence` / `screen_view` + 蓝色操作横幅 |
| 2 | `dsh-computer-use-win` | DSH 里的 wincu 26 个工具(UIA、OCR、browserTab) |
| 3 | ScreenOps | 独立 `screenops` 命令,不依赖 DSH |
| 4 | ScreenOps 技能 | 拷进 `%USERPROFILE%\.dsh\skills`,DSH 可直接加载 |

先看它会做什么,不含任何修改:

```powershell
.\setup.ps1 -DryRun
```

只要其中一条路的开关:

```powershell
.\setup.ps1 -SkipDsh          # 只装 ScreenOps
.\setup.ps1 -SkipScreenOps    # 只装 DSH 插件
.\setup.ps1 -NoSkill          # 不碰 DSH 技能目录
.\setup.ps1 -AddToPath        # 顺带让 screenops 在 cmd.exe 里可用
```

装完重启 DSH(新插件需要重新加载),然后新开一个 PowerShell 窗口。

### 方式一:下载引导脚本安装(只装 ScreenOps)

在目标机 PowerShell 里下载引导脚本并执行:

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/3090568928-hub/screenops/main/get-screenops.ps1 -OutFile .\get-screenops.ps1
.\get-screenops.ps1 -AddToPath
```

它会下载仓库 zip、解压到 `%USERPROFILE%\screenops`、执行安装、跑自检。

### 方式二:下载 zip 手动装

```powershell
Invoke-WebRequest https://github.com/3090568928-hub/screenops/archive/refs/heads/main.zip -OutFile screenops.zip
Expand-Archive screenops.zip -DestinationPath $env:USERPROFILE
cd $env:USERPROFILE\screenops-main
.\install.ps1 -AddToPath
```

### 方式三:git clone

```powershell
git clone https://github.com/3090568928-hub/screenops.git
cd screenops
.\install.ps1 -AddToPath
```

### 安装脚本做什么

| 动作 | 位置 |
|---|---|
| 复制模块 | `%USERPROFILE%\Documents\WindowsPowerShell\Modules\ScreenOps` |
| 安装命令 | `%USERPROFILE%\.screenops\screenops.cmd` + `screenops.ps1` |
| 可选加 PATH | 用户环境变量 `Path`(仅 `-AddToPath`) |
| 可选加 profile 函数 | `$PROFILE.CurrentUserAllHosts` 里的 `# >>> screenops >>>` 块 |
| 自检 | 立即跑一遍 `Test-ScreenOps`,九项全 PASS 才算成功 |

全部在用户目录内,不需要管理员。卸载:

```powershell
.\uninstall.ps1
```

### 执行策略

Windows 默认可能禁止运行脚本。若报 "禁止运行脚本":

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

或单次绕过:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

`screenops.cmd` 已经内置 `-ExecutionPolicy Bypass`,通过它调用不受策略影响。

---

## 快速开始

```powershell
# 环境体检
screenops doctor

# 看现在有哪些窗口
screenops windows

# 只找标题含 Edge 的
screenops windows -title Edge

# 截图(全屏 / 某窗口 / 某区域)
screenops shot -o .\all.png
screenops shot -w "记事本" -o .\note.png
screenops shot -r 100,100,800,600 -o .\crop.jpg -quality 85

# 读控件树,找那个叫"确定"的按钮
screenops tree -w "对话框"
screenops tree -w "对话框" -name "确定" -type Button

# 点它(优先用 UIA InvokePattern 后台触发,失败才走坐标点击)
screenops click -name "确定" -w "对话框"

# 点坐标
screenops click -x 640 -y 400
screenops click -x 640 -y 400 -button right -count 2
```

### 真实坐标网格截图与前台防误点批处理（v1.2.0 新增）

给多模态大模型看屏幕并执行连续动作时，最怕两件事：一是缩放后模型算错坐标，二是弹窗抢焦点后后续步骤全部误点。

```powershell
# 1. 生成带真实绝对坐标刻度的网格截图（即使按 MaxWidth 缩放，标签仍是真实物理像素）
screenops shot-grid -max-width 1280 -grid-step 200 -quality 80 -o .\grid.jpg -json

# 2. 原子批处理执行（最多 30 步）：先 -dry-run 校验参数与前台守卫，再正式执行
screenops batch -steps-file .\steps.json -expect-title "记事本" -dry-run -json
screenops batch -steps-file .\steps.json -expect-hwnd 123456 -return-shot-grid -json
```

`steps.json` 示例（支持 `click`、`double_click`、`right_click`、`move`、`drag`、`scroll`、`type`、`key`、`sleep`、`shot_grid`）：

```json
[
  { "op": "click", "x": 640, "y": 400 },
  { "op": "type", "text": "hello world" },
  { "op": "drag", "x1": 300, "y1": 500, "x2": 700, "y2": 500, "steps": 20, "duration_ms": 240 },
  { "op": "scroll", "x": 640, "y": 400, "notches": -3 },
  { "op": "key", "chord": "ctrl+s" }
]
```

每一步会改输入状态的动作前都会重新校验 `-expect-hwnd` / `-expect-title`；一旦前台窗口被弹窗或切屏抢走，立刻中止并返回 `{ ok: false, aborted_at, reason: "foreground_mismatch", expected, actual_hwnd, actual_title, completed_steps }`。

### 输入的坑,一次说清

键盘输入是发给**当前焦点**的,不是发给窗口的。所以正确姿势是"先点进输入框,再打字":

```powershell
# 一步到位:聚焦窗口 → 点输入框 → 打字
screenops type -text "订单号 A1234" -w "记事本" -click 700,400
```

模块 API 里是:

```powershell
Send-ScreenText -Window 'Notepad' -ClickAt @(700, 400) -Text '订单号 A1234'
```

如果只 `-Window` 不 `-ClickAt`,窗口会聚焦,但光标可能停在某个按钮上,打出来的字就丢了。这是所有 UI 自动化的头号故障原因。

### OCR

```powershell
# 整屏识别
screenops ocr

# 只识别窗口
screenops ocr -w "记事本"

# 只识别区域,只要纯文本
screenops ocr -r 0,0,1200,300 -text

# 指定语言
screenops ocr -lang zh-Hans-CN
```

输出每行带屏幕坐标,可以直接拿去点:

```powershell
$lines = Get-ScreenOcr -Window 'Notepad'
$hit = $lines | Where-Object { $_.Text -match '保存' } | Select-Object -First 1
Invoke-ScreenClick -X ($hit.X + 5) -Y ($hit.Y + 5)
```

### 等待,而不是 sleep

`sleep 5` 是赌博,`Wait-ScreenText` 才是干活:

```powershell
# 等安装完成提示出现,最多等 10 分钟
screenops wait -text "安装完成" -timeout 600

# 等某个窗口关掉
screenops wait -window "更新程序" -gone -timeout 120
```

---

## 命令速查

| 命令 | 作用 |
|---|---|
| `shot` | 截图到文件 |
| `shot-grid` | 真实屏幕绝对坐标网格截图（支持缩放 + JPEG/PNG，方便多模态直读） |
| `batch` | 最多 30 步原子批处理 GUI 操作（支持 `-dry-run`、前台防误点守卫、末尾附带网格图） |
| `windows` | 列出顶层窗口 |
| `tree` | 读 UIA 控件树 / 按名字和类型筛选 |
| `click` | 坐标点击 / 控件名点击 / 控件索引点击 |
| `type` | 输入 Unicode 文本 |
| `key` | 发组合键 `ctrl+s`、`alt+tab`、`f5` |
| `scroll` | 在某点滚轮 |
| `drag` | 拖拽 |
| `cursor` | 当前指针坐标 |
| `ocr` | 屏幕/窗口/区域 OCR |
| `wait` | 等窗口或等文字 |
| `focus` `min` `max` `restore` `close` | 窗口状态 |
| `move` | 移动/缩放窗口 |
| `set` | 用 ValuePattern 直接写控件值(不敲键) |
| `value` | 查控件 |
| `doctor` | 九项自检 |
| `skill` | 打印给 agent 用的速查表 |

全局加 `-json` 输出结构化数据,方便脚本和 agent 解析。

---

## 模块 API

如果要在脚本里直接调函数(而不是 CLI):

```powershell
Import-Module ScreenOps

# 读
Get-ScreenShot     [-Path] [-Window] [-Hwnd] [-Region x,y,w,h] [-Format png|jpg] [-PassThru]
Get-ScreenShotGrid [-OutputPath] [-Window] [-Hwnd] [-Region x,y,w,h] [-MaxWidth 1280] [-Quality 80] [-GridStep 200] [-MinorStep 0] [-Format jpg|png]
Get-ScreenWindow   [-Title] [-IncludeHidden] [-IncludeMinimized]
Get-ScreenControl  [-Window|-Hwnd] [-Max] [-Name] [-ControlType] [-IncludeOffscreen] [-Exact]
Get-ScreenCursor
Get-ScreenOcr      [-Window|-Hwnd] [-Region] [-Language] [-AsText]

# 等
Wait-ScreenWindow -Title -TimeoutSeconds [-Gone]
Wait-ScreenText   -Text [-Window|-Hwnd] [-TimeoutSeconds] [-IntervalMs] [-Gone]

# 动作
Set-ScreenCursor        -X -Y
Invoke-ScreenClick      -X -Y | -Name | -Index  [-Window|-Hwnd] [-Button] [-Count] [-Exact] [-NoInvoke]
Invoke-ScreenDrag       -FromX/-X1 -FromY/-Y1 -ToX/-X2 -ToY/-Y2 [-Steps 15] [-DurationMs 0] [-StepMs 12] [-Button Left|Right|Middle]
Invoke-ScreenScroll     [-X -Y] [-Notches/-Delta] [-Horizontal]
Invoke-ScreenBatch      [-Steps <array|json> | -StepsFile <path>] [-ExpectForegroundHwnd] [-ExpectForegroundTitle] [-DryRun] [-ReturnShotGrid]
Send-ScreenText         -Text [-Window|-Hwnd] [-ClickAt x,y] [-DelayMs]
Send-ScreenKey          -Chord [-Window|-Hwnd] [-HoldMs]
Set-ScreenValue         -Name -Value [-Window|-Hwnd] [-Exact]
Set-ScreenWindowState   -Window|-Hwnd -State Focus|Minimize|Maximize|Restore|Close
Move-ScreenWindow       -Window|-Hwnd -X -Y [-Width] [-Height]

# 诊断
Test-ScreenOps [-Quiet]
```

所有动作函数返回结构化对象(`Action`、`Target`、`Method`、`X`、`Y`…),可以判断成败、记日志。

---

## 实现要点

这些是踩过的坑,写在这里省得你重踩:

**DPI**:模块加载时立刻 `SetProcessDPIAware()`,让截图像素 = 屏幕物理像素 = 点击坐标。不这样做,4K + 150% 缩放下所有坐标会差 1.5 倍。

**窗口截图**:优先 `PrintWindow(PW_RENDERFULLCONTENT)`,能截到被遮挡的窗口;返回全黑图时自动回退 `CopyFromScreen`。

**焦点**:`SetForegroundWindow` 在后台进程上会被系统拒绝,所以用 `AttachThreadInput` 挂到前台线程再调,成功率显著提高。聚焦后校验 `GetForegroundWindow()` 是否真的是目标。

**UIA 点击**:先试 `InvokePattern.Invoke()`(后台触发,不移动鼠标,不抢焦点),没有该 pattern 才 `GetClickablePoint()` 点坐标,再不行用 BoundingRectangle 中心。返回值里 `Method` 告诉你走了哪条路(`invoke` / `click-point` / `point`)。

**文本输入**:不用 `SendKeys`(中文和特殊字符会挂),用 `SendInput` + `KEYEVENTF_UNICODE` 逐字符发,代理对也能过。`\n` 和 `\t` 转成真实按键,兼容性更好。

**OCR**:WinRT `OcrEngine`,走 `IAsyncOperation` 的 `AsTask` 桥接。图像必须先编码成内存 PNG 再喂给 `BitmapDecoder`,直接传 Bitmap 不行。行坐标用每行第一个词的 BoundingRect,已经是屏幕绝对坐标。

**控件索引会失效**:`tree` / `click -index` 里的 `Index` 是**本次遍历**的快照序号,窗口内容一变就错位。生产脚本用 `-name` 或 `AutomationId`,别用 index。

---

## 目标机要求

| 项 | 要求 |
|---|---|
| 系统 | Windows 10 1809+ / Windows 11 |
| PowerShell | 5.1(系统自带)或 7.x |
| .NET | .NET Framework 4.7+(Win10 自带) |
| 权限 | 普通用户即可;**操作以管理员身份运行的窗口**需要自身也提权 |
| 磁盘 | < 1 MB |
| 网络 | 仅安装时需要 |

不需要:Node、Python、.NET SDK、Visual Studio、管理员权限、任何第三方 exe。

---

## 排障

`screenops doctor` 会告诉你哪一层挂了。常见:

| 现象 | 原因 | 解法 |
|---|---|---|
| `禁止运行脚本` | 执行策略 | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`,或用 `screenops.cmd` |
| `No window title matching` | 标题记错 / 窗口最小化 | `screenops windows -all` 看全量,注意中文全角括号 |
| 点击没反应 | 目标是提权窗口 | 用管理员 PowerShell 运行 |
| 打字丢字 | 焦点不在输入框 | 加 `-click x,y` 先点进去 |
| OCR 返回空 | 区域太小 / 字体太细 / 缩放 | 放大区域,或先截图人工确认 |
| 坐标全偏 | 多显示器 DPI 不一致 | 系统设置里把所有显示器缩放设成一致 |

更多见 [docs/troubleshooting.md](docs/troubleshooting.md)。

---

## 给 AI agent 用

`skills/screenops/SKILL.md` 是一份可以直接塞进 agent 上下文的速查表,写清了"什么场景用哪条命令、哪个会踩坑"。`screenops skill` 可以随时打印它。

CLI 全部支持 `-json`,便于 agent 解析:

```powershell
screenops windows -json | ConvertFrom-Json | Where-Object Process -eq 'notepad'
screenops ocr -w "记事本" -json
```

### 可选：HTTP UIA Bridge v3（`bridge/`，v1.3.0 新增）

如需常驻鉴权 HTTP 控制通道（支持物理键鼠瞬停、隐私窗口拦截与全屏打码、Win32 JobObject 超时隔离及低延迟语音打断接口 `/stop` `/state` `/events` `/resume`），参见 [bridge/README.md](bridge/README.md)。默认仅允许本机回环 `127.0.0.1,::1`，不改变原有零依赖 PowerShell `ScreenOps` 模块的任何用法。

### 可选：语音控屏 v3 闭环组件（`voice/`，v1.4.0 新增）

基于纯 Python 标准库（+ Win32 `ctypes`）的桌面语音控屏闭环套件，零第三方 Python 依赖，直接对接 `bridge/` 回环鉴权接口（详见 [voice/README.md](voice/README.md)）：

- **`voice/bridge_v3_client.py`**：仅限本机回环（`127.0.0.1` / `localhost` / `::1`）且直连绕过系统代理的低延迟客户端；默认读取 `BRIDGE_TOKEN` / `SCREENOPS_TOKEN_FILE` 或相对路径 `bridge/.screenops_token`，内置 `_RedactedSecret` 杜绝令牌外泄；`/resume` 强制先查 `/state` 且仅在 `paused=true` 时放行。
- **`voice/safety_guard.py`**：四道强制安全边界（支持外部 JSON 策略扩展）：
  1. **全屏/游戏免打扰守卫**：前景窗口全屏覆盖显示器（排除桌面与任务栏外壳）或命中游戏进程时仅播报不注入任何键鼠/切窗动作；
  2. **高危动词二次确认与代理硬禁令**：关机/重启/删除/清空/格式化/释放显存/结束进程单句绝不直跑，需 `8` 秒内二次确认；系统网络代理/隧道启停指令始终硬拒绝（即使确认也不执行）；
  3. **多步执行熔断器（`ExecutionBudget`）**：单轮上限 `3` 步且总时长 `<= 10` 秒，超限立即触发 `/stop` 熔断；
  4. **ASR 转写置信度与短词过滤**：自动丢弃空文本、去标点后 `< 2` 字或置信度 `< 0.5` 的噪声识别。
- **`voice/instant_match.py`**：中英双语高频桌面控制短路词解析（紧急停止、音频输出设备切换、音量调节、切窗/显示桌面、翻页滚轮、`再来一次`/`again` 重复与常用快捷键）。
- **`voice/voice_hud.py`**：纯 Win32 GDI 分层浮窗（兼容 `pythonw.exe` 无控制台托管），严格锁定 `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED`（严禁 `WS_EX_TOPMOST`）与 `SW_SHOWNOACTIVATE` / `MA_NOACTIVATE`，绝不抢焦点；默认空闲 `3.0` 秒自动 `SW_HIDE` 隐身，游戏态默认隐藏（仅显式唤醒时短暂提示 `2.0` 秒“游戏静默中”），进入录音/执行/急停或刚完成指令反馈时即时无焦浮现。

---

## 许可

MIT。见 [LICENSE](LICENSE)。

## 相关

- 在 DeepSeek Harness 里,内置的 `desktop_control` / `screen_view` 提供了同一类能力(宿主内置,无需安装)。ScreenOps 的价值在于**任何 Windows 机器、任何 PowerShell、零依赖**都能跑。
- 需要读视频/录屏抽帧、抓瞬时闪屏,配 `media-context` MCP。
