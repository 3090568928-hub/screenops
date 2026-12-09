# Cookbook

Practical patterns. Every snippet is PowerShell 5.1 compatible.

---

## 1. 只截某个控件,不用猜坐标

```powershell
Import-Module ScreenOps
$w = Get-ScreenWindow -Title '记事本' | Select-Object -First 1
$edit = Get-ScreenControl -Hwnd $w.Handle -ControlType Document | Select-Object -First 1
Get-ScreenShot -Region $edit.X, $edit.Y, $edit.Width, $edit.Height -Path .\editor.png
```

## 2. 等一个按钮出现再点

```powershell
# 按钮没出现前不要点,点了会打到别的东西上
Wait-ScreenText -Window '安装向导' -Text '下一步' -TimeoutSeconds 120
Invoke-ScreenClick -Window '安装向导' -Name '下一步'
```

## 3. 填一整套表单

```powershell
$w = '新建客户'
Set-ScreenWindowState -Window $w -State Focus | Out-Null

$fields = @(
    @{ Name = '客户名称'; Value = '华为技术有限公司' }
    @{ Name = '联系人';   Value = '张三' }
    @{ Name = '电话';     Value = '13800138000' }
)

foreach ($f in $fields) {
    # 优先 ValuePattern:不抢焦点、不敲键、瞬间生效
    try   { Set-ScreenValue -Window $w -Name $f.Name -Value $f.Value }
    catch {
        # 没有 ValuePattern 的控件:点进去再打字
        Invoke-ScreenClick -Window $w -Name $f.Name
        Send-ScreenText -Text $f.Value
    }
}

Invoke-ScreenClick -Window $w -Name '保存'
Wait-ScreenText -Window $w -Text '保存成功' -TimeoutSeconds 20
```

**为什么优先 `Set-ScreenValue`**:`ValuePattern.SetValue` 是 UIA 原语,不依赖焦点、不受输入法干扰、不受键盘钩子影响。只有当控件不暴露 ValuePattern 时才退回"点击 + 打字"。

## 4. 处理弹窗(不确定何时出现)

```powershell
# 主流程跑着,同时盯弹窗 —— 用后台任务
$watch = Start-Job -ScriptBlock {
    Import-Module ScreenOps
    Wait-ScreenWindow -Title '确认' -TimeoutSeconds 300
}
# ... 主流程 ...
if ($watch.State -eq 'Completed') {
    Invoke-ScreenClick -Window '确认' -Name '是'
}
```

单线程也可以:每步动作后顺手探一下

```powershell
function Clear-Popups {
    $p = Get-ScreenWindow -Title '确认'
    if ($p) { Invoke-ScreenClick -Hwnd $p[0].Handle -Name '是' -NoInvoke }
}
```

## 5. 批量截图所有窗口(做证据/巡检)

```powershell
$out = '.\shots'
New-Item -ItemType Directory -Path $out -Force | Out-Null
Get-ScreenWindow | ForEach-Object {
    $name = ($_.Process + '-' + $_.Pid + '.png') -replace '[\\/:*?"<>|]', '_'
    try { Get-ScreenShot -Hwnd $_.Handle -Path (Join-Path $out $name) | Out-Null } catch { }
}
```

## 6. 从屏幕文字里找坐标并点击

```powershell
$lines = Get-ScreenOcr -Window '记事本'
$btn = $lines | Where-Object { $_.Text -match '保存' } | Select-Object -First 1
if ($btn) {
    Invoke-ScreenClick -X ($btn.X + [int]($btn.Width / 2)) -Y ($btn.Y + [int]($btn.Height / 2))
}
```

## 7. 把表格区域 OCR 出来存 CSV

```powershell
$rows = Get-ScreenOcr -Region 200,300,1200,600
$rows | Select-Object Text, X, Y, Width, Height |
    Export-Csv .\ocr.csv -NoTypeInformation -Encoding UTF8
```

## 8. 快捷键驱动的应用(如 Photoshop / Excel)

```powershell
Set-ScreenWindowState -Window 'Excel' -State Focus | Out-Null
Send-ScreenKey -Chord 'ctrl+home'
Send-ScreenKey -Chord 'ctrl+shift+end'
Send-ScreenKey -Chord 'ctrl+c'
Start-Sleep -Milliseconds 300
$data = Get-Clipboard
```

注意:`Send-ScreenKey` 发的是全局按键,窗口必须在前台。`Set-ScreenWindowState -State Focus` 会校验并尝试挂接前台线程。

## 9. 拖拽排序(列表项)

```powershell
$items = Get-ScreenControl -Window '任务列表' -ControlType ListItem
$from = $items[0]; $to = $items[3]
Invoke-ScreenDrag -FromX ($from.X + 40) -FromY ($from.Y + 10) `
                  -ToX   ($to.X + 40)   -ToY   ($to.Y + 10) -Steps 20 -StepMs 15
```

`-Steps` 太小会被某些控件当成点击而不是拖拽,列表类控件建议 ≥ 15。

## 10. 无人值守:失败重试 + 截图留证

```powershell
function Try-Act {
    param([scriptblock]$Action, [int]$Retries = 3, [string]$Name = 'step')
    for ($i = 1; $i -le $Retries; $i++) {
        try { & $Action; return $true }
        catch {
            Write-Warning "$Name attempt $i failed: $($_.Exception.Message)"
            Get-ScreenShot -Path ".\fail-$Name-$i.png" | Out-Null
            Start-Sleep -Seconds 1
        }
    }
    throw "$Name failed after $Retries attempts"
}

Try-Act -Name 'click-save' -Action { Invoke-ScreenClick -Window '记事本' -Name '保存' }
```

## 11. 多显示器

```powershell
# 虚拟屏幕整体(主屏坐标可能为负)
Get-ScreenShot -Path .\all-monitors.png

# 副屏(假设在左边,x 为负)
Get-ScreenShot -Region -1920,0,1920,1080 -Path .\left.png
```

## 12. 给别的程序当"手":从 cmd / 计划任务调用

```bat
@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%USERPROFILE%\.screenops\screenops.ps1" focus -w "我的程序"
powershell -NoProfile -ExecutionPolicy Bypass -File "%USERPROFILE%\.screenops\screenops.ps1" click -name "开始"
```

计划任务里要勾选 **"只在用户登录时运行"**,否则没有交互式桌面,什么都点不到。
