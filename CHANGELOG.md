# Changelog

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
