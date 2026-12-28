#Requires -Version 5.1
<#
.SYNOPSIS
    Non-destructive unit & CLI tests for ScreenOps v1.2.0 features.

.DESCRIPTION
    Verifies module exports, Get-ScreenShotGrid rendering/scaling math,
    Invoke-ScreenBatch limits/DryRun/foreground_mismatch aborts (both live Win32
    impossible HWND/title and mocked mid-batch focus loss), Invoke-ScreenDrag /
    Invoke-ScreenScroll parameter validation, and CLI JSON output.
    Sends zero real mouse clicks, drags, scrolls, or keystrokes to the desktop.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$psdPath = Join-Path $repoRoot 'ScreenOps\ScreenOps.psd1'
$psmPath = Join-Path $repoRoot 'ScreenOps\ScreenOps.psm1'
$cliPath = Join-Path $repoRoot 'ScreenOps\cli\screenops.ps1'

if (-not (Test-Path $psdPath)) { throw "Manifest not found at $psdPath" }
Import-Module $psdPath -Force

$script:pass = 0
$script:fail = 0
$tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("screenops-v2test-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null

function Check {
    param([string]$Name, [scriptblock]$Block)
    try {
        $r = & $Block
        if ($r) {
            Write-Host "  PASS  $Name" -ForegroundColor Green
            $script:pass++
        }
        else {
            Write-Host "  FAIL  $Name" -ForegroundColor Red
            $script:fail++
        }
    }
    catch {
        Write-Host "  FAIL  $Name  ($($_.Exception.Message))" -ForegroundColor Red
        $script:fail++
    }
}

try {
    Write-Host "ScreenOps v1.2.0 non-destructive test suite" -ForegroundColor Cyan
    Write-Host ""

    # 1. Module metadata & exports
    Check 'ModuleVersion is >= 1.2.0 (1.3.0)' {
        $m = Get-Module ScreenOps
        $m.Version -ge [version]'1.2.0'
    }

    Check 'Exports all 19 functions including Get-ScreenShotGrid and Invoke-ScreenBatch' {
        $cmds = @((Get-Module ScreenOps).ExportedCommands.Keys)
        $cmds.Count -eq 19 -and ($cmds -contains 'Get-ScreenShotGrid') -and ($cmds -contains 'Invoke-ScreenBatch')
    }

    # 2. Get-ScreenShotGrid tests
    Check 'Get-ScreenShotGrid region downscale 640x480 -> maxWidth 320' {
        $out = Join-Path $tmpDir 'grid-downscale.jpg'
        $r = Get-ScreenShotGrid -Region @(0, 0, 640, 480) -MaxWidth 320 -GridStep 200 -Quality 80 -OutputPath $out
        $img = [System.Drawing.Image]::FromFile($r.path)
        try {
            $okDims = ($img.Width -eq 320 -and $img.Height -eq 240)
        }
        finally {
            $img.Dispose()
        }
        (Test-Path $r.path) -and $okDims -and
            $r.screen_width -eq 640 -and $r.screen_height -eq 480 -and
            $r.image_width -eq 320 -and $r.image_height -eq 240 -and
            [math]::Abs($r.scale - 0.5) -lt 0.0001 -and
            $r.bytes -gt 500 -and $r.minor_step -eq 100 -and $r.format -eq 'jpg'
    }

    Check 'Get-ScreenShotGrid does not upscale smaller region (PNG)' {
        $out = Join-Path $tmpDir 'grid-noupscale.png'
        $r = Get-ScreenShotGrid -Region @(10, 20, 400, 300) -MaxWidth 1280 -GridStep 200 -Format png -OutputPath $out
        $img = [System.Drawing.Image]::FromFile($r.path)
        try {
            $okDims = ($img.Width -eq 400 -and $img.Height -eq 300)
        }
        finally {
            $img.Dispose()
        }
        $okDims -and $r.scale -eq 1.0 -and $r.origin_x -eq 10 -and $r.origin_y -eq 20 -and $r.format -eq 'png' -and $r.bytes -gt 500
    }

    Check 'Get-ScreenShotGrid full virtual screen maxWidth 1280' {
        $out = Join-Path $tmpDir 'grid-full.jpg'
        $r = Get-ScreenShotGrid -MaxWidth 1280 -GridStep 200 -Quality 80 -OutputPath $out
        $expectedScale = [math]::Round(($r.image_width / [double]$r.screen_width), 6)
        (Test-Path $r.path) -and
            $r.image_width -le 1280 -and
            $r.bytes -gt 1000 -and
            [math]::Abs($r.scale - $expectedScale) -lt 0.000001 -and
            $r.source -eq 'screen'
    }

    # 3. Invoke-ScreenBatch tests
    Check 'Invoke-ScreenBatch rejects empty steps' {
        $r = Invoke-ScreenBatch -Steps @() -DryRun
        (-not $r.ok) -and $r.reason -eq 'empty_steps' -and $r.completed_steps -eq 0
    }

    Check 'Invoke-ScreenBatch rejects 31 steps (max 30)' {
        $many = 1..31 | ForEach-Object { @{ op = 'sleep'; ms = 1 } }
        $r = Invoke-ScreenBatch -Steps $many -DryRun
        (-not $r.ok) -and $r.reason -eq 'too_many_steps' -and $r.max_steps -eq 30 -and $r.total_steps -eq 31
    }

    Check 'Invoke-ScreenBatch rejects unknown op' {
        $r = Invoke-ScreenBatch -Steps @(@{ op = 'teleport'; x = 1; y = 2 }) -DryRun
        (-not $r.ok) -and $r.reason -eq 'unknown_op' -and $r.aborted_at -eq 0
    }

    Check 'Invoke-ScreenBatch rejects invalid key chord' {
        $r = Invoke-ScreenBatch -Steps @(@{ op = 'key'; chord = 'ctrl+boguskeyxyz' }) -DryRun
        (-not $r.ok) -and $r.reason -eq 'invalid_step' -and $r.aborted_at -eq 0
    }

    $allTenSteps = @(
        @{ op = 'click'; x = 100; y = 200 }
        @{ op = 'double_click'; x = 120; y = 220 }
        @{ op = 'right_click'; x = 140; y = 240 }
        @{ op = 'move'; x = 300; y = 300 }
        @{ op = 'drag'; x1 = 100; y1 = 100; x2 = 400; y2 = 300; steps = 10; duration_ms = 200; button = 'Left' }
        @{ op = 'scroll'; x = -200; y = 150; notches = -3; horizontal = $true }
        @{ op = 'type'; text = 'hello batch' }
        @{ op = 'key'; chord = 'ctrl+s' }
        @{ op = 'sleep'; ms = 50 }
        @{ op = 'shot_grid'; max_width = 640; quality = 75; grid_step = 200; region = @(0, 0, 640, 480) }
    )
    $allTenJson = $allTenSteps | ConvertTo-Json -Depth 6
    $stepsFile = Join-Path $tmpDir 'steps-10.json'
    [System.IO.File]::WriteAllText($stepsFile, $allTenJson, (New-Object System.Text.UTF8Encoding($false)))

    Check 'Invoke-ScreenBatch DryRun all 10 ops via JSON string' {
        $r = Invoke-ScreenBatch -Steps $allTenJson -DryRun
        $r.ok -and $r.dry_run -and $r.completed_steps -eq 10 -and $r.total_steps -eq 10 -and $r.results.Count -eq 10
    }

    Check 'Invoke-ScreenBatch DryRun all 10 ops via StepsFile' {
        $r = Invoke-ScreenBatch -StepsFile $stepsFile -DryRun
        $r.ok -and $r.dry_run -and $r.completed_steps -eq 10 -and $r.total_steps -eq 10
    }

    Check 'Invoke-ScreenBatch aborts live Win32 on impossible ExpectForegroundHwnd' {
        $r = Invoke-ScreenBatch -Steps @(@{ op = 'click'; x = 10; y = 10 }, @{ op = 'type'; text = 'never' }) -ExpectForegroundHwnd 999999999
        (-not $r.ok) -and $r.reason -eq 'foreground_mismatch' -and
            $r.aborted_at -eq 0 -and $r.completed_steps -eq 0 -and
            $r.actual_hwnd -ne 999999999 -and $r.expected.hwnd -eq 999999999
    }

    Check 'Invoke-ScreenBatch aborts DryRun on impossible ExpectForegroundTitle' {
        $r = Invoke-ScreenBatch -Steps @(@{ op = 'key'; chord = 'enter' }) -ExpectForegroundTitle '__SCREENOPS_NONEXISTENT_TITLE_999__' -DryRun
        (-not $r.ok) -and $r.reason -eq 'foreground_mismatch' -and
            $r.aborted_at -eq 0 -and $r.completed_steps -eq 0 -and
            $r.expected.title -eq '__SCREENOPS_NONEXISTENT_TITLE_999__'
    }

    Check 'Invoke-ScreenBatch aborts mid-batch on simulated focus loss' {
        $mockFg = {
            param($idx, $op)
            if ($idx -eq 0) { return @{ Handle = 12345; Title = 'Target App Window' } }
            return @{ Handle = 67890; Title = 'Popup Alert' }
        }
        $r = Invoke-ScreenBatch -Steps @(
            @{ op = 'click'; x = 10; y = 10 },
            @{ op = 'type'; text = 'should abort' },
            @{ op = 'key'; chord = 'enter' }
        ) -ExpectForegroundHwnd 12345 -ExpectForegroundTitle 'Target App' -DryRun -ForegroundProvider $mockFg
        (-not $r.ok) -and $r.reason -eq 'foreground_mismatch' -and
            $r.aborted_at -eq 1 -and $r.completed_steps -eq 1 -and
            $r.actual_hwnd -eq 67890 -and $r.actual_title -eq 'Popup Alert'
    }

    Check 'Invoke-ScreenBatch DryRun -ReturnShotGrid attaches valid file' {
        $shotPath = Join-Path $tmpDir 'batch-tail.jpg'
        $r = Invoke-ScreenBatch -Steps @(@{ op = 'sleep'; ms = 10 }) -DryRun -ReturnShotGrid -ShotGridPath $shotPath -ShotGridMaxWidth 640
        $r.ok -and $r.shot_grid_path -eq (Resolve-Path $shotPath).Path -and (Test-Path $r.shot_grid.path) -and $r.shot_grid.bytes -gt 500
    }

    # 4. Invoke-ScreenDrag & Invoke-ScreenScroll validation (no live input)
    Check 'Invoke-ScreenDrag aliases and DurationMs with -WhatIf' {
        $r = Invoke-ScreenDrag -X1 100 -Y1 200 -X2 500 -Y2 400 -Steps 10 -DurationMs 200 -Button Right -WhatIf
        $r.Action -eq 'drag' -and $r.X1 -eq 100 -and $r.Y1 -eq 200 -and $r.X2 -eq 500 -and $r.Y2 -eq 400 -and
            $r.Steps -eq 10 -and $r.StepMs -eq 20 -and $r.DurationMs -eq 200 -and $r.Button -eq 'Right'
    }

    Check 'Invoke-ScreenDrag rejects invalid Steps/DurationMs' {
        $bad1 = $false; $bad2 = $false; $bad3 = $false
        try { Invoke-ScreenDrag -X1 0 -Y1 0 -X2 10 -Y2 10 -Steps 0 -WhatIf | Out-Null } catch { $bad1 = $true }
        try { Invoke-ScreenDrag -X1 0 -Y1 0 -X2 10 -Y2 10 -Steps 201 -WhatIf | Out-Null } catch { $bad2 = $true }
        try { Invoke-ScreenDrag -X1 0 -Y1 0 -X2 10 -Y2 10 -DurationMs 20000 -WhatIf | Out-Null } catch { $bad3 = $true }
        $bad1 -and $bad2 -and $bad3
    }

    Check 'Invoke-ScreenScroll accepts negative multi-monitor coords with -WhatIf' {
        $r = Invoke-ScreenScroll -X -500 -Y 200 -Notches -3 -Horizontal -WhatIf
        $r.Action -eq 'scroll' -and $r.Pinpoint -and $r.X -eq -500 -and $r.Y -eq 200 -and $r.Notches -eq -3 -and $r.Horizontal
    }

    Check 'Invoke-ScreenScroll rejects partial coordinate (-X without -Y)' {
        $threw = $false
        try { Invoke-ScreenScroll -X 100 -WhatIf | Out-Null } catch { $threw = $true }
        $threw
    }

    # 5. CLI tests
    Check 'CLI shot-grid -json returns accurate scale and dimensions' {
        $cliOut = Join-Path $tmpDir 'cli-grid.jpg'
        $raw = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $cliPath shot-grid -r 0,0,640,480 -max-width 320 -o $cliOut -json
        if ($LASTEXITCODE -ne 0) { throw "exit $LASTEXITCODE" }
        $j = ($raw -join "`n") | ConvertFrom-Json
        (Test-Path $j.path) -and $j.image_width -eq 320 -and $j.image_height -eq 240 -and [math]::Abs($j.scale - 0.5) -lt 0.0001
    }

    Check 'CLI batch -steps-file -dry-run -json succeeds' {
        $raw = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $cliPath batch -steps-file $stepsFile -dry-run -json
        if ($LASTEXITCODE -ne 0) { throw "exit $LASTEXITCODE" }
        $j = ($raw -join "`n") | ConvertFrom-Json
        $j.ok -and $j.completed_steps -eq 10
    }

    Check 'CLI batch -expect-hwnd 999999999 -json aborts with foreground_mismatch' {
        $clickFile = Join-Path $tmpDir 'cli-click.json'
        [System.IO.File]::WriteAllText($clickFile, '[{"op":"click","x":10,"y":10}]', (New-Object System.Text.UTF8Encoding($false)))
        $raw = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $cliPath batch -steps-file $clickFile -expect-hwnd 999999999 -json
        if ($LASTEXITCODE -ne 0) { throw "exit $LASTEXITCODE" }
        $j = ($raw -join "`n") | ConvertFrom-Json
        (-not $j.ok) -and $j.reason -eq 'foreground_mismatch' -and $j.aborted_at -eq 0
    }

    Check 'CLI help documents shot-grid and batch' {
        $helpText = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $cliPath help) -join "`n"
        ($helpText -match 'shot-grid') -and ($helpText -match 'batch')
    }
}
finally {
    if (Test-Path $tmpDir) {
        Remove-Item $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host ''
Write-Host "Result: $script:pass passed, $script:fail failed" -ForegroundColor $(if ($script:fail -eq 0) { 'Green' } else { 'Red' })
if ($script:fail -gt 0) { exit 1 }
