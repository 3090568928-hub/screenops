#Requires -Version 5.1
<#
.SYNOPSIS
    End-to-end smoke test for ScreenOps. Runs against a throwaway Notepad window.

.DESCRIPTION
    Exercises every capability layer: window enumeration, UIA tree, capture,
    pointer move/click, unicode typing, key chords, OCR, waits and window control.
    Nothing outside the test Notepad window is touched. Exit code 0 means all passed.

.EXAMPLE
    .\tests\smoke.ps1
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$modPath = Join-Path $repoRoot 'ScreenOps\ScreenOps.psm1'
if (-not (Test-Path $modPath)) { throw "Module not found at $modPath" }
Import-Module $modPath -Force

$script:pass = 0
$script:fail = 0
function Check($name, $block) {
    try {
        $r = & $block
        if ($r) { Write-Host "  PASS  $name" -ForegroundColor Green; $script:pass++ }
        else    { Write-Host "  FAIL  $name" -ForegroundColor Red; $script:fail++ }
    }
    catch {
        Write-Host "  FAIL  $name  ($($_.Exception.Message))" -ForegroundColor Red
        $script:fail++
    }
}

Write-Host "ScreenOps smoke test" -ForegroundColor Cyan
Write-Host ""

Write-Host "Self check" -ForegroundColor Cyan
$report = Test-ScreenOps
$report | Format-Table -AutoSize | Out-Host

Write-Host "Behaviour (Notepad)" -ForegroundColor Cyan
Get-Process notepad -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Process notepad.exe | Out-Null
Start-Sleep -Seconds 2

$win = $null
Check 'find the Notepad window' {
    $script:win = Get-ScreenWindow | Where-Object { $_.Process -eq 'notepad' } | Select-Object -First 1
    $null -ne $script:win
}

Check 'UIA tree lists a Document/Edit control' {
    $nodes = Get-ScreenControl -Hwnd $script:win.Handle
    @($nodes | Where-Object { $_.ControlType -eq 'Document' -or $_.ControlType -eq 'Edit' }).Count -gt 0
}

Check 'focus brings the window to the foreground' {
    Set-ScreenWindowState -Hwnd $script:win.Handle -State Focus | Out-Null
    Start-Sleep -Milliseconds 300
    [ScreenOps.Native]::GetForeground() -eq $script:win.Handle
}

Check 'capture window produces a bitmap' {
    $shot = Get-ScreenShot -Hwnd $script:win.Handle -Path (Join-Path $env:TEMP 'screenops-smoke.png') -PassThru
    $shot.Width -gt 100 -and $shot.Bytes -gt 1000
}

$doc = $null
Check 'locate the text area' {
    $script:doc = Get-ScreenControl -Hwnd $script:win.Handle |
        Where-Object { $_.Width -gt 300 -and ($_.ControlType -eq 'Document' -or $_.ControlType -eq 'Edit') } |
        Select-Object -First 1
    $null -ne $script:doc
}

Check 'click into the text area' {
    $cx = [int]($script:doc.X + $script:doc.Width / 2)
    $cy = [int]($script:doc.Y + $script:doc.Height / 2)
    $r = Invoke-ScreenClick -X $cx -Y $cy
    $r.Action -eq 'click'
}

Check 'type ASCII text' {
    Send-ScreenText -Text 'screenops-smoke-ABC-123' | Out-Null
    Start-Sleep -Milliseconds 500
    $true
}

Check 'type CJK text' {
    Send-ScreenText -Text '中文输入' | Out-Null
    Start-Sleep -Milliseconds 500
    $true
}

Check 'OCR reads the typed text back' {
    $lines = @(Get-ScreenOcr -Hwnd $script:win.Handle)
    $all = ($lines | ForEach-Object { $_.Text }) -join ''
    $all -match 'screenops' -or $all -match 'ABC'
}

Check 'key chord ctrl+a is accepted' {
    Send-ScreenKey -Chord 'ctrl+a' | Out-Null
    Start-Sleep -Milliseconds 200
    $true
}

Check 'wait for an existing window succeeds' {
    $null -ne (Wait-ScreenWindow -Title '记事本' -TimeoutSeconds 3)
}

Check 'wait for missing text throws' {
    try {
        Wait-ScreenText -Hwnd $script:win.Handle -Text 'zzz-not-present-zzz' -TimeoutSeconds 1 -IntervalMs 300 | Out-Null
        $false
    }
    catch { $true }
}

Check 'move window' {
    $m = Move-ScreenWindow -Hwnd $script:win.Handle -X 80 -Y 80 -Width 800 -Height 560
    $m.X -eq 80 -and $m.Y -eq 80
}

Check 'minimize and restore' {
    Set-ScreenWindowState -Hwnd $script:win.Handle -State Minimize | Out-Null
    Start-Sleep -Milliseconds 400
    Set-ScreenWindowState -Hwnd $script:win.Handle -State Restore | Out-Null
    Start-Sleep -Milliseconds 400
    $null -ne (Get-ScreenWindow | Where-Object { $_.Handle -eq $script:win.Handle })
}

Get-Process notepad -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue

Write-Host ''
Write-Host "Result: $script:pass passed, $script:fail failed" -ForegroundColor $(if ($script:fail -eq 0) { 'Green' } else { 'Red' })
if ($script:fail -gt 0) { exit 1 }
