# Troubleshooting

先跑:

```powershell
screenops doctor
```

九项里任何一项 FAIL,先修那一项,别往下猜。

```
Check        Result Detail
PowerShell   PASS   v5.1.19041.6456 (Desktop)
Native layer PASS   C# P/Invoke loaded
UIAutomation PASS   control tree + patterns
Capture      PASS   virtual screen 2560x1440
GDIScreen    PASS   bitmap ok
EnumWindows  PASS   12 visible windows
Pointer      PASS   cursor 0,0
OCR          PASS   languages: en-US,zh-Hans-CN
UITree       PASS   20 nodes in foreground
```

---

## 安装 / 加载

### `无法加载文件 ... 因为在此系统上禁止运行脚本`

执行策略挡的。

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

或者不改进执行策略,直接用 `screenops.cmd`(内置 Bypass),或:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

### `无法添加类型。出现编译错误`

`Add-Type` 在编译内嵌 C# 时缺引用。1.0.0 已显式引用
`System, System.Core, System.Drawing, System.Windows.Forms, WindowsBase, UIAutomationClient, UIAutomationTypes`。
若仍失败,通常是系统缺少 WindowsBase(极精简的 Windows Server Core / Nano)。改用完整版 Windows。

### `Import-Module : 未能加载文件或程序集 UIAutomationClient`

系统缺 .NET Framework 的 WPF/UIA 组件。修:

```powershell
# 管理员 PowerShell
Enable-WindowsOptionalFeature -Online -FeatureName NetFx3 -All -NoRestart
```

### `无法将"ScreenOps"项识别为 cmdlet`

模块没装进当前 PowerShell 版本的模块路径:

- PowerShell 5.1 → `Documents\WindowsPowerShell\Modules\ScreenOps`
- PowerShell 7 → `Documents\PowerShell\Modules\ScreenOps`

两者不是同一个目录。在 7 里跑 install.ps1 只会装进 7 的路径。要两边都能用,各跑一次。

查路径:

```powershell
$env:PSModulePath -split ';'
```

---

## 窗口找不到

### `No window title matching 'xxx'`

按顺序排查:

```powershell
screenops windows -all          # 连隐藏窗口一起列
screenops windows -minimized    # 连最小化的
```

常见原因:

1. **标题里有全角括号**。记事本叫 `无标题 - 记事本`,而菜单项是 `格式(O)` 用的是半角。
2. **标题会变**。浏览器标题随页面变。用 `screenops windows | Where-Object Title -match 'Edge'`。
3. **窗口属于另一个会话**。服务/计划任务里跑的进程看不到交互式桌面的窗口。
4. **窗口还没创建**。用 `wait -window` 而不是立刻查。

### 匹配到多个窗口,点错了

`Get-ScreenWindow -Title` 取第一个匹配。要多窗口精确打击,用 HWND:

```powershell
$candidates = screenops windows -title Edge -json | ConvertFrom-Json
$candidates | Format-Table HandleHex, Title
screenops click -hwnd 0x330ACC -name "登录"
```

### 窗口标题是空的

某些程序(WPF 启动早期、部分 Electron)顶层窗口在初始化时标题为空。用 `-all` 列出来后按 `Process` + `Pid` 定位。

---

## 控件找不到

### `No control named 'xxx' in window 0x...`

先看真实名字:

```powershell
screenops tree -w "目标窗口" -max 100
```

注意名字里常带快捷键后缀:

| 你写的 | 实际的 |
|---|---|
| `格式` | `格式(O)` |
| `确定` | `确定` 或 `OK` |
| `Sign in` | `Sign in` 或 `登录` |

用模糊匹配(默认)通常能命中;`-exact` 才要求完全相等。

### UIA 树只有三四层,空空如也

应用在自绘 UI,没实现 UIA provider。典型:游戏、部分 Qt 老版本、某些 Electron 配置、Java Swing 未开辅助功能。

退路:

```powershell
screenops shot -w "目标" -o t.png     # 人眼看图找坐标
screenops click -x 640 -y 400          # 按坐标点
screenops ocr -w "目标"                # 靠文字定位
```

### 索引点了不对的东西

`Index` 是**那一次遍历**的序号。窗口重绘、列表滚动、异步加载后全部错位。

生产脚本禁止用 index。用 `-name`,或 `AutomationId`(需要 `tree` 输出里看)。

---

## 点击没反应

### 全都没反应,连坐标点击也无效

按可能性排序:

1. **目标以管理员身份运行**。普通进程无法向高完整性窗口注入输入。用管理员 PowerShell 跑 ScreenOps。
2. **UAC 安全桌面在最上层**。任何程序都点不到,包括你。
3. **全屏独占游戏**。DirectInput / Raw Input 屏蔽了 SendInput。除非游戏允许,否则无解。
4. **远程桌面 / 虚拟机会话断开**。没有交互式会话时输入无处可去。保持 RDP 窗口连接,或用 `tscon` 保持会话。
5. **目标窗口被另一个置顶窗口挡住**。`screenops windows` 看 Z 序,先最小化挡路的。

### 返回 `Method = no-pattern` 或 `click-point` 但没效果

`no-pattern` 表示元素既不支持 InvokePattern 也拿不到 ClickablePoint。此时它会抛错;如果没抛,说明走了坐标回退,但坐标落在不可点区域(比如被透明遮罩盖住)。

试:

```powershell
screenops click -name "按钮" -w "目标" -noinvoke   # 强制走鼠标而不是 UIA invoke
```

有些控件响应鼠标但不响应 UIA Invoke(反之亦然),两种都试。

### 双击被识别成两次单击

`-count 2` 内部是 down/up 间隔 15ms,通常够。若目标要求更快的双击,用两次 `click` 加 `-delay`;若要求更慢(某些老控件),拆成两次独立调用并加 `Start-Sleep -Milliseconds 120`。

---

## 输入问题

### 打出来的字跑别处去了

焦点不在输入框。窗口聚焦 ≠ 输入框聚焦。

```powershell
# 错误:只聚焦窗口
screenops type -text "abc" -w "记事本"

# 正确:聚焦窗口 + 点进输入框
screenops type -text "abc" -w "记事本" -click 700,400
```

### 中文变成问号 / 乱码

理论上不会:走的是 `KEYEVENTF_UNICODE`,绕过了键盘布局和输入法。若出现,检查:

- 目标程序是否只接受 ANSI(老 VB6/Delphi 程序)。这种程序对 Unicode 注入会丢字,只能改用剪贴板 + `ctrl+v`:

```powershell
Set-Clipboard -Value "中文内容"
Send-ScreenKey -Chord 'ctrl+v' -Window '目标'
```

### 输入法弹出来了

`KEYEVENTF_UNICODE` 不走 IME,正常不会触发。若目标程序自己调 IME,先 `Send-ScreenKey -Chord 'shift'` 切到英文,或直接切输入法状态。

### 回车变成了提交

`Send-ScreenText` 把 `\n` 转成真实 Enter 键。多行文本在单行输入框里会触发提交。要在多行框里换行,确认目标是多行控件(TextArea / 多行 Edit)。

---

## OCR 问题

### 返回空数组

按顺序:

1. **区域太小**。小于 ~30px 高的文字行经常识别不出。放大区域。
2. **对比度太低**。深色主题 + 灰字,OCR 引擎会放弃。先截图确认人眼能不能看清。
3. **字体太细 / 抗锯齿**。小字号 100% 缩放下尤其明显。把系统缩放调大或放大应用。
4. **语言包缺失**。`screenops doctor` 的 OCR 行会列出可用语言。缺中文时:

```powershell
# 设置 → 时间和语言 → 语言 → 添加语言 → 中文(简体),勾选"光学字符识别"
```

### 识别出"此 电 脑"这种带空格的

中文 OCR 会在字之间插空格,这是引擎行为。比较文本前先归一:

```powershell
$text = (screenops ocr -w "目标" -text) -replace '\s+', ''
if ($text -match '安装完成') { ... }
```

### 坐标对不上

`Get-ScreenOcr` 返回的 X/Y 已经是屏幕绝对坐标(内部加了窗口/区域偏移)。若你手动传了 `-Region`,`X/Y` 是相对整个屏幕的,不是相对区域左上角。

---

## 坐标 / DPI

### 所有坐标都偏,而且偏得很规律

多显示器 DPI 不一致。Windows 的虚拟屏幕在混合 DPI 下坐标语义混乱。

解法(任选):

1. 把所有显示器缩放设成相同百分比(推荐)。
2. 只用主显示器做自动化。
3. 每个动作前重新 `Get-ScreenWindow` 拿最新坐标,不要缓存。

### 截图尺寸和屏幕分辨率不一致

模块在加载时设了 `SetProcessDPIAware()`,应该一致。若不一致,说明有别的东西改了 DPI 上下文(某些宿主进程会强制 DPI 虚拟化)。检查:

```powershell
[ScreenOps.Native]::GetVirtualScreen()   # 期望 [0,0,2560,1440]
```

---

## 等待

### `wait -text` 一直超时,但文字明明在屏幕上

- 文字在**另一个窗口**里(弹窗)。wait 只扫指定窗口。去掉 `-w` 扫全屏。
- OCR 识别不准。用 `-text` 里更容易识别的短词,或换成 `wait -window`。
- 文字是**图片/图标**。OCR 读不到。

### `wait -window` 立刻返回,但窗口还没准备好

窗口句柄出现 ≠ 内容渲染完。两步走:

```powershell
Wait-ScreenWindow -Title '主界面' -TimeoutSeconds 60 | Out-Null
Start-Sleep -Milliseconds 800
Wait-ScreenText -Window '主界面' -Text '就绪' -TimeoutSeconds 30
```

---

## 性能

### `tree` 很慢(几秒)

UIA 跨进程遍历本身就慢。优化:

```powershell
screenops tree -w "目标" -name "确定"          # 直接 Find,不 dump 全树
screenops tree -w "目标" -max 60               # 限制节点数
```

### 循环里反复 `tree` 导致卡顿

缓存窗口句柄,别缓存控件;或者只在必要时读树。

---

## 上不了网 / 装不上

### `get-screenops.ps1` 下载失败

- 代理:TUN 模式或设置 `$env:HTTPS_PROXY`
- TLS:`[Net.ServicePointManager]::SecurityProtocol = 'Tls12'`
- 国内网络:直接用 GitHub 镜像下载 zip,或手动 `git clone` 后本地 `install.ps1`

### 杀软把 ps1 当威胁

火绒/360 会拦 PowerShell 脚本。加白名单目录:`%USERPROFILE%\.screenops` 和模块目录。

---

## 还是不行

收集这些再排查:

```powershell
screenops doctor | Out-String | Set-Content diag-doctor.txt
screenops windows -all | Out-String | Set-Content diag-windows.txt
screenops shot -o diag-screen.png
$PSVersionTable | Out-String | Set-Content diag-ps.txt
```

四个文件加上你执行的确切命令,就能定位绝大多数问题。
