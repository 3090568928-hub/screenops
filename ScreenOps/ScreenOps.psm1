#Requires -Version 5.1
<#
    ScreenOps - Windows screen operation toolkit for PowerShell 5.1+
    Zero third-party dependencies: UIAutomation + GDI + Win32 + WinRT OCR.
    Part of https://github.com/3090568928-hub/screenops
#>

Set-StrictMode -Off
$script:ScreenOpsVersion = '1.2.0'

# ---------------------------------------------------------------------------
# Native layer (C#): windows, GDI capture, SendInput, UIA helpers
# ---------------------------------------------------------------------------
if (-not ('ScreenOps.Native' -as [type])) {
    $nativeSource = Join-Path $PSScriptRoot 'ScreenOpsNative.cs'
    if (-not (Test-Path $nativeSource)) {
        throw "Native C# source file not found: $nativeSource"
    }
    Add-Type -Path $nativeSource -ReferencedAssemblies @(
        'System','System.Core','System.Drawing','System.Windows.Forms',
        'WindowsBase','UIAutomationClient','UIAutomationTypes'
    )
}

# DPI awareness must be set before any capture so pixels match screen coordinates.
[ScreenOps.Native]::InitDpi() | Out-Null

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

$script:VkMap = @{
    'ctrl' = 0x11; 'control' = 0x11; 'alt' = 0x12; 'shift' = 0x10; 'win' = 0x5B; 'lwin' = 0x5B; 'rwin' = 0x5C
    'enter' = 0x0D; 'return' = 0x0D; 'tab' = 0x09; 'esc' = 0x1B; 'escape' = 0x1B; 'space' = 0x20
    'backspace' = 0x08; 'bs' = 0x08; 'delete' = 0x2E; 'del' = 0x2E; 'insert' = 0x2D; 'ins' = 0x2D
    'home' = 0x24; 'end' = 0x23; 'pageup' = 0x21; 'pgup' = 0x21; 'pagedown' = 0x22; 'pgdn' = 0x22
    'left' = 0x25; 'up' = 0x26; 'right' = 0x27; 'down' = 0x28
    'printscreen' = 0x2C; 'capslock' = 0x14; 'numlock' = 0x90; 'scrolllock' = 0x91
    'pause' = 0x13; 'apps' = 0x5D; 'menu' = 0x5D
    'f1' = 0x70; 'f2' = 0x71; 'f3' = 0x72; 'f4' = 0x73; 'f5' = 0x74; 'f6' = 0x75
    'f7' = 0x76; 'f8' = 0x77; 'f9' = 0x78; 'f10' = 0x79; 'f11' = 0x7A; 'f12' = 0x7B
}

function ConvertTo-ScreenVk {
    param([string]$Token)
    $t = $Token.Trim().ToLowerInvariant()
    if ($script:VkMap.ContainsKey($t)) { return [int]$script:VkMap[$t] }
    if ($t.Length -eq 1) {
        $ch = $t.ToUpperInvariant()[0]
        if ([char]::IsLetterOrDigit($ch)) { return [int][char]$ch }
        switch ($ch) {
            ' '  { return 0x20 }; ';' { return 0xBA }; '=' { return 0xBB }; ',' { return 0xBC }
            '-'  { return 0xBD }; '.' { return 0xBE }; '/' { return 0xBF }; '`' { return 0xC0 }
            '['  { return 0xDB }; '\' { return 0xDC }; ']' { return 0xDD }; "'" { return 0xDE }
        }
    }
    throw "Unknown key token: '$Token'"
}

function Resolve-ScreenWindow {
    param(
        [string]$Title,
        $Hwnd,
        [switch]$AllowMinimized
    )
    if ($Hwnd) {
        $h = [long]$Hwnd
        $info = [ScreenOps.Native]::Describe($h)
        if (-not $info -or -not $info.HandleHex) { throw "No window with handle $Hwnd" }
        return $info
    }
    if ([string]::IsNullOrWhiteSpace($Title)) {
        $fg = [ScreenOps.Native]::GetForeground()
        return [ScreenOps.Native]::Describe($fg)
    }
    $all = [ScreenOps.Native]::ListWindows($true)
    $match = @($all | Where-Object { $_.Title -and $_.Title.IndexOf($Title, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    if ($match.Count -eq 0) { throw "No window title matching '$Title'. Use Get-ScreenWindow to list candidates." }
    if (-not $AllowMinimized) {
        $live = @($match | Where-Object { -not $_.Minimized })
        if ($live.Count -gt 0) { $match = $live }
    }
    return $match[0]
}

function Save-ScreenBitmap {
    param(
        [System.Drawing.Bitmap]$Bitmap,
        [string]$Path,
        [string]$Format = 'png',
        [int]$Quality = 90
    )
    if (-not $Path) {
        $dir = Join-Path ([System.IO.Path]::GetTempPath()) 'screenops'
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        $Path = Join-Path $dir ("shot-{0}.{1}" -f (Get-Date -Format 'yyyyMMdd-HHmmss-fff'), $Format)
    }
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    [ScreenOps.Native]::SaveBitmap($Bitmap, $Path, $Format, $Quality)

    return (Resolve-Path $Path).Path
}

# ---------------------------------------------------------------------------
# Read: capture
# ---------------------------------------------------------------------------

function Get-ScreenShot {
    <#
    .SYNOPSIS  Capture the screen, a window, or a region to an image file.
    .EXAMPLE   Get-ScreenShot -Path .\shot.png
    .EXAMPLE   Get-ScreenShot -Window 'Notepad' -Path .\np.png
    .EXAMPLE   Get-ScreenShot -Region 100,100,800,600 -Path .\crop.png -PassThru
    #>
    [CmdletBinding()]
    param(
        [string]$Path,
        [string]$Window,
        $Hwnd,
        [int[]]$Region,
        [ValidateSet('png','jpg')][string]$Format = 'png',
        [int]$Quality = 90,
        [switch]$PassThru
    )
    if ($Region -and $Region.Count -eq 4) {
        $bmp = [ScreenOps.Native]::CaptureScreen($Region[0], $Region[1], $Region[2], $Region[3])
        $source = "region:$($Region -join ',')"
        $rect = $Region
    }
    elseif ($Window -or $Hwnd) {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd
        $bmp = [ScreenOps.Native]::CaptureWindow($info.Handle)
        if (-not $bmp) { throw "Failed to capture window $($info.HandleHex)" }
        if ([ScreenOps.Native]::PixelsAllBlack($bmp)) {
            $bmp.Dispose()
            $bmp = [ScreenOps.Native]::CaptureScreen($info.X, $info.Y, $info.Width, $info.Height)
        }
        $source = "window:$($info.HandleHex)"
        $rect = @($info.X, $info.Y, $info.Width, $info.Height)
    }
    else {
        $bmp = [ScreenOps.Native]::CaptureScreen(0, 0, 0, 0)
        $source = 'screen'
        $rect = [ScreenOps.Native]::GetVirtualScreen()
    }
    $file = Save-ScreenBitmap -Bitmap $bmp -Path $Path -Format $Format -Quality $Quality
    $w = $bmp.Width; $h = $bmp.Height
    $bmp.Dispose()
    $result = [pscustomobject]@{
        Path = $file
        Width = $w
        Height = $h
        Source = $source
        Rect = $rect
        Bytes = (Get-Item $file).Length
    }
    if ($PassThru) { return $result }
    return $result.Path
}

function Get-ScreenShotGrid {
    <#
    .SYNOPSIS  Capture the screen, a window, or a region with an absolute-coordinate grid overlay.
    .EXAMPLE   Get-ScreenShotGrid -OutputPath .\grid.jpg
    .EXAMPLE   Get-ScreenShotGrid -Region 0,0,1280,720 -MaxWidth 960 -GridStep 200 -Quality 80
    .EXAMPLE   Get-ScreenShotGrid -Window 'Notepad' -Format png
    #>
    [CmdletBinding()]
    param(
        [Alias('Path')][string]$OutputPath,
        [string]$Window,
        $Hwnd,
        [int[]]$Region,
        [ValidateRange(64, 16384)][int]$MaxWidth = 1280,
        [ValidateRange(1, 100)][int]$Quality = 80,
        [ValidateRange(20, 4000)][int]$GridStep = 200,
        [int]$MinorStep = 0,
        [ValidateSet('jpg','png')][string]$Format = 'jpg'
    )
    if ($Region -and $Region.Count -eq 4) {
        $originX = [int]$Region[0]; $originY = [int]$Region[1]
        $srcBmp = [ScreenOps.Native]::CaptureScreen($originX, $originY, [int]$Region[2], [int]$Region[3])
        $source = "region:$($Region -join ',')"
    }
    elseif ($Window -or $Hwnd) {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd
        $originX = [int]$info.X; $originY = [int]$info.Y
        $srcBmp = [ScreenOps.Native]::CaptureWindow($info.Handle)
        if (-not $srcBmp) { throw "Failed to capture window $($info.HandleHex)" }
        if ([ScreenOps.Native]::PixelsAllBlack($srcBmp)) {
            $srcBmp.Dispose()
            $srcBmp = [ScreenOps.Native]::CaptureScreen($info.X, $info.Y, $info.Width, $info.Height)
        }
        $source = "window:$($info.HandleHex)"
    }
    else {
        $vs = [ScreenOps.Native]::GetVirtualScreen()
        $originX = [int]$vs[0]; $originY = [int]$vs[1]
        $srcBmp = [ScreenOps.Native]::CaptureScreen(0, 0, 0, 0)
        $source = 'screen'
    }

    $effectiveMinor = if ($MinorStep -lt 0) {
        0
    }
    elseif ($MinorStep -gt 0) {
        $MinorStep
    }
    elseif ($GridStep -ge 100 -and ($GridStep % 100 -eq 0)) {
        100
    }
    elseif ($GridStep -ge 40) {
        [int]($GridStep / 2)
    }
    else {
        0
    }

    $gridBmp = $null
    try {
        $sw = $srcBmp.Width
        $sh = $srcBmp.Height
        $gridBmp = [ScreenOps.Native]::RenderGrid($srcBmp, $originX, $originY, $MaxWidth, $GridStep, $effectiveMinor)
        $iw = $gridBmp.Width
        $ih = $gridBmp.Height
        $file = Save-ScreenBitmap -Bitmap $gridBmp -Path $OutputPath -Format $Format -Quality $Quality
    }
    finally {
        if ($gridBmp) { $gridBmp.Dispose() }
        if ($srcBmp) { $srcBmp.Dispose() }
    }

    $scale = if ($sw -gt 0) { [math]::Round(($iw / [double]$sw), 6) } else { 1.0 }
    return [pscustomobject]@{
        path          = $file
        screen_width  = $sw
        screen_height = $sh
        image_width   = $iw
        image_height  = $ih
        scale         = $scale
        bytes         = (Get-Item $file).Length
        origin_x      = $originX
        origin_y      = $originY
        grid_step     = $GridStep
        minor_step    = $effectiveMinor
        format        = $Format
        source        = $source
    }
}

function Get-BatchProp {
    param($Obj, [string[]]$Names, $Default = $null)
    if ($null -eq $Obj) { return $Default }
    if ($Obj -is [System.Collections.IDictionary]) {
        foreach ($n in $Names) {
            foreach ($k in $Obj.Keys) {
                if ([string]::Equals([string]$k, $n, [StringComparison]::OrdinalIgnoreCase)) {
                    return $Obj[$k]
                }
            }
        }
        return $Default
    }
    foreach ($n in $Names) {
        $prop = $Obj.PSObject.Properties | Where-Object {
            [string]::Equals($_.Name, $n, [StringComparison]::OrdinalIgnoreCase)
        } | Select-Object -First 1
        if ($prop) { return $prop.Value }
    }
    return $Default
}

function Invoke-ScreenBatch {
    <#
    .SYNOPSIS  Execute up to 30 GUI steps sequentially with foreground anti-misclick guarding.
    .EXAMPLE   Invoke-ScreenBatch -StepsFile .\steps.json -ExpectForegroundTitle 'Notepad' -ReturnShotGrid
    .EXAMPLE   Invoke-ScreenBatch -Steps '[{"op":"click","x":100,"y":200},{"op":"sleep","ms":100}]' -DryRun
    #>
    [CmdletBinding()]
    param(
        $Steps,
        [string]$StepsFile,
        [long]$ExpectForegroundHwnd = 0,
        [string]$ExpectForegroundTitle = '',
        [switch]$DryRun,
        [switch]$ReturnShotGrid,
        [ValidateRange(64, 16384)][int]$ShotGridMaxWidth = 1280,
        [ValidateRange(1, 100)][int]$ShotGridQuality = 80,
        [ValidateRange(20, 4000)][int]$ShotGridStep = 200,
        [string]$ShotGridPath = '',
        [scriptblock]$ForegroundProvider
    )

    $maxSteps = 30
    $rawSteps = $null
    if ($StepsFile) {
        if (-not (Test-Path $StepsFile)) {
            return [pscustomobject]@{
                ok              = $false
                dry_run         = [bool]$DryRun
                aborted_at      = 0
                reason          = 'invalid_steps_file'
                error           = "Steps file not found: $StepsFile"
                completed_steps = 0
                total_steps     = 0
                results         = @()
            }
        }
        $jsonText = Get-Content -Path $StepsFile -Raw -Encoding UTF8
        $parsed = $jsonText | ConvertFrom-Json
        if ($parsed -is [System.Collections.IEnumerable] -and $parsed -isnot [string] -and $parsed -isnot [System.Collections.IDictionary]) {
            $rawSteps = @($parsed)
        }
        else {
            $nested = Get-BatchProp $parsed @('steps') $null
            if ($null -ne $nested) { $rawSteps = @($nested) }
            else { $rawSteps = @($parsed) }
        }
    }
    elseif ($Steps -is [string]) {
        if ([string]::IsNullOrWhiteSpace($Steps)) {
            $rawSteps = @()
        }
        else {
            $parsed = $Steps | ConvertFrom-Json
            if ($parsed -is [System.Collections.IEnumerable] -and $parsed -isnot [string] -and $parsed -isnot [System.Collections.IDictionary]) {
                $rawSteps = @($parsed)
            }
            else {
                $nested = Get-BatchProp $parsed @('steps') $null
                if ($null -ne $nested) { $rawSteps = @($nested) }
                else { $rawSteps = @($parsed) }
            }
        }
    }
    elseif ($null -eq $Steps) {
        $rawSteps = @()
    }
    else {
        $rawSteps = @($Steps)
    }

    $stepList = @($rawSteps | Where-Object { $null -ne $_ })
    if ($stepList.Count -eq 0) {
        return [pscustomobject]@{
            ok              = $false
            dry_run         = [bool]$DryRun
            aborted_at      = 0
            reason          = 'empty_steps'
            error           = 'Batch requires at least 1 step.'
            completed_steps = 0
            total_steps     = 0
            results         = @()
        }
    }
    if ($stepList.Count -gt $maxSteps) {
        return [pscustomobject]@{
            ok              = $false
            dry_run         = [bool]$DryRun
            aborted_at      = 0
            reason          = 'too_many_steps'
            max_steps       = $maxSteps
            error           = "Batch step count $($stepList.Count) exceeds maximum $maxSteps."
            completed_steps = 0
            total_steps     = $stepList.Count
            results         = @()
        }
    }

    $hasGuard = ($ExpectForegroundHwnd -gt 0) -or (-not [string]::IsNullOrEmpty($ExpectForegroundTitle))
    $expectedObj = [ordered]@{}
    if ($ExpectForegroundHwnd -gt 0) { $expectedObj.hwnd = $ExpectForegroundHwnd }
    if (-not [string]::IsNullOrEmpty($ExpectForegroundTitle)) { $expectedObj.title = $ExpectForegroundTitle }

    $mutatingOps = @('click','double_click','right_click','move','drag','scroll','type','key')
    $validOps = @('click','double_click','right_click','move','drag','scroll','type','key','sleep','shot_grid')

    $results = New-Object System.Collections.ArrayList
    $completed = 0

    for ($idx = 0; $idx -lt $stepList.Count; $idx++) {
        $step = $stepList[$idx]
        $rawOp = Get-BatchProp $step @('op','action') $null
        if ([string]::IsNullOrWhiteSpace([string]$rawOp)) {
            return [pscustomobject]@{
                ok              = $false
                dry_run         = [bool]$DryRun
                aborted_at      = $idx
                reason          = 'invalid_step'
                error           = "Step $idx is missing required 'op' field."
                completed_steps = $completed
                total_steps     = $stepList.Count
                results         = $results.ToArray()
            }
        }
        $op = ([string]$rawOp).Trim().ToLowerInvariant()
        if ($validOps -notcontains $op) {
            return [pscustomobject]@{
                ok              = $false
                dry_run         = [bool]$DryRun
                aborted_at      = $idx
                reason          = 'unknown_op'
                error           = "Unknown op '$op' at step $idx."
                completed_steps = $completed
                total_steps     = $stepList.Count
                results         = $results.ToArray()
            }
        }

        # Validate step parameters before checking foreground or executing
        $normParams = [ordered]@{}
        $validationError = $null
        try {
            switch ($op) {
                { $_ -in @('click','double_click','right_click') } {
                    $x = Get-BatchProp $step @('x') $null
                    $y = Get-BatchProp $step @('y') $null
                    if ($null -eq $x -or $null -eq $y) { throw "op '$op' requires 'x' and 'y'" }
                    $normParams.x = [int]$x
                    $normParams.y = [int]$y
                    if ($op -eq 'double_click') {
                        $normParams.button = 'Left'
                        $normParams.count = 2
                    }
                    elseif ($op -eq 'right_click') {
                        $normParams.button = 'Right'
                        $normParams.count = 1
                    }
                    else {
                        $b = [string](Get-BatchProp $step @('button') 'Left')
                        $bTitle = (Get-Culture).TextInfo.ToTitleCase($b.ToLowerInvariant())
                        if (@('Left','Right','Middle') -notcontains $bTitle) { throw "invalid button '$b'" }
                        $normParams.button = $bTitle
                        $cnt = [int](Get-BatchProp $step @('count') 1)
                        if ($cnt -lt 1 -or $cnt -gt 10) { throw "invalid count '$cnt'" }
                        $normParams.count = $cnt
                    }
                }
                'move' {
                    $x = Get-BatchProp $step @('x') $null
                    $y = Get-BatchProp $step @('y') $null
                    if ($null -eq $x -or $null -eq $y) { throw "op 'move' requires 'x' and 'y'" }
                    $normParams.x = [int]$x
                    $normParams.y = [int]$y
                }
                'drag' {
                    $x1 = Get-BatchProp $step @('x1','from_x','fromX') $null
                    $y1 = Get-BatchProp $step @('y1','from_y','fromY') $null
                    $x2 = Get-BatchProp $step @('x2','to_x','toX') $null
                    $y2 = Get-BatchProp $step @('y2','to_y','toY') $null
                    if ($null -eq $x1 -or $null -eq $y1 -or $null -eq $x2 -or $null -eq $y2) {
                        throw "op 'drag' requires x1, y1, x2, y2"
                    }
                    $dSteps = [int](Get-BatchProp $step @('steps') 15)
                    if ($dSteps -lt 1 -or $dSteps -gt 200) { throw "drag steps must be 1..200" }
                    $dur = [int](Get-BatchProp $step @('duration_ms','durationMs','duration') 0)
                    if ($dur -lt 0 -or $dur -gt 10000) { throw "drag duration_ms must be 0..10000" }
                    $sMs = [int](Get-BatchProp $step @('step_ms','stepMs') 12)
                    if ($sMs -lt 0 -or $sMs -gt 1000) { throw "drag step_ms must be 0..1000" }
                    $b = [string](Get-BatchProp $step @('button') 'Left')
                    $bTitle = (Get-Culture).TextInfo.ToTitleCase($b.ToLowerInvariant())
                    if (@('Left','Right','Middle') -notcontains $bTitle) { throw "invalid button '$b'" }
                    $normParams.x1 = [int]$x1; $normParams.y1 = [int]$y1
                    $normParams.x2 = [int]$x2; $normParams.y2 = [int]$y2
                    $normParams.steps = $dSteps
                    $normParams.duration_ms = $dur
                    $normParams.step_ms = $sMs
                    $normParams.button = $bTitle
                }
                'scroll' {
                    $x = Get-BatchProp $step @('x') $null
                    $y = Get-BatchProp $step @('y') $null
                    if (($null -ne $x) -xor ($null -ne $y)) { throw "op 'scroll' requires both 'x' and 'y' if specifying coordinates" }
                    if ($null -ne $x -and $null -ne $y) {
                        $normParams.x = [int]$x
                        $normParams.y = [int]$y
                    }
                    $normParams.notches = [int](Get-BatchProp $step @('notches','delta') 3)
                    $normParams.horizontal = [bool](Get-BatchProp $step @('horizontal') $false)
                }
                'type' {
                    $text = Get-BatchProp $step @('text') $null
                    if ($null -eq $text) { throw "op 'type' requires 'text'" }
                    $normParams.text = [string]$text
                    $normParams.delay_ms = [int](Get-BatchProp $step @('delay_ms','delayMs','delay') 0)
                    if ($normParams.delay_ms -lt 0 -or $normParams.delay_ms -gt 1000) { throw "type delay_ms must be 0..1000" }
                }
                'key' {
                    $chord = Get-BatchProp $step @('chord','key','keys') $null
                    if ([string]::IsNullOrWhiteSpace([string]$chord)) { throw "op 'key' requires 'chord'" }
                    $chordStr = [string]$chord
                    $tokens = @($chordStr -split '\+' | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })
                    if ($tokens.Count -eq 0) { throw "empty key chord" }
                    foreach ($tk in $tokens) { [void](ConvertTo-ScreenVk -Token $tk) }
                    $normParams.chord = $chordStr
                    $normParams.hold_ms = [int](Get-BatchProp $step @('hold_ms','holdMs') 30)
                    if ($normParams.hold_ms -lt 0 -or $normParams.hold_ms -gt 5000) { throw "key hold_ms must be 0..5000" }
                }
                'sleep' {
                    $ms = [int](Get-BatchProp $step @('ms','milliseconds','duration_ms') 100)
                    if ($ms -lt 0 -or $ms -gt 10000) { throw "sleep ms must be 0..10000" }
                    $normParams.ms = $ms
                }
                'shot_grid' {
                    $normParams.max_width = [int](Get-BatchProp $step @('max_width','maxWidth') $ShotGridMaxWidth)
                    $normParams.quality = [int](Get-BatchProp $step @('quality') $ShotGridQuality)
                    $normParams.grid_step = [int](Get-BatchProp $step @('grid_step','gridStep') $ShotGridStep)
                    $outPath = Get-BatchProp $step @('output_path','outputPath','path') ''
                    if ($outPath) { $normParams.output_path = [string]$outPath }
                    $fmt = [string](Get-BatchProp $step @('format') 'jpg')
                    if (@('jpg','png') -notcontains $fmt.ToLowerInvariant()) { throw "invalid shot_grid format '$fmt'" }
                    $normParams.format = $fmt.ToLowerInvariant()
                    $reg = Get-BatchProp $step @('region') $null
                    if ($null -ne $reg) {
                        $regArr = @($reg | ForEach-Object { [int]$_ })
                        if ($regArr.Count -ne 4) { throw "shot_grid region must have 4 integers" }
                        $normParams.region = $regArr
                    }
                }
            }
        }
        catch {
            $validationError = $_.Exception.Message
        }

        if ($validationError) {
            return [pscustomobject]@{
                ok              = $false
                dry_run         = [bool]$DryRun
                aborted_at      = $idx
                reason          = 'invalid_step'
                error           = $validationError
                completed_steps = $completed
                total_steps     = $stepList.Count
                results         = $results.ToArray()
            }
        }

        # Foreground window anti-misclick guard before every input-mutating step
        if ($hasGuard -and ($mutatingOps -contains $op)) {
            $actualHwnd = [long]0
            $actualTitle = ''
            if ($ForegroundProvider) {
                $fgInfo = & $ForegroundProvider $idx $op
                $actualHwnd = [long](Get-BatchProp $fgInfo @('Handle','hwnd','handle') 0)
                $actualTitle = [string](Get-BatchProp $fgInfo @('Title','title') '')
            }
            else {
                $actualHwnd = [ScreenOps.Native]::GetForeground()
                if ($actualHwnd -ne 0) {
                    $fgDesc = [ScreenOps.Native]::Describe($actualHwnd)
                    $actualTitle = [string]$fgDesc.Title
                }
            }

            $hwndMismatch = ($ExpectForegroundHwnd -gt 0) -and ($actualHwnd -ne $ExpectForegroundHwnd)
            $titleMismatch = (-not [string]::IsNullOrEmpty($ExpectForegroundTitle)) -and (
                [string]::IsNullOrEmpty($actualTitle) -or
                ($actualTitle.IndexOf($ExpectForegroundTitle, [StringComparison]::OrdinalIgnoreCase) -lt 0)
            )
            if ($hwndMismatch -or $titleMismatch) {
                return [pscustomobject]@{
                    ok              = $false
                    dry_run         = [bool]$DryRun
                    aborted_at      = $idx
                    reason          = 'foreground_mismatch'
                    expected        = [pscustomobject]$expectedObj
                    actual_hwnd     = $actualHwnd
                    actual_title    = $actualTitle
                    completed_steps = $completed
                    total_steps     = $stepList.Count
                    results         = $results.ToArray()
                }
            }
        }

        # Execute or simulate step
        if ($DryRun) {
            [void]$results.Add([pscustomobject]@{
                index   = $idx
                op      = $op
                ok      = $true
                dry_run = $true
                params  = [pscustomobject]$normParams
            })
            $completed++
            continue
        }

        try {
            $stepOut = $null
            switch ($op) {
                { $_ -in @('click','double_click','right_click') } {
                    $stepOut = Invoke-ScreenClick -X $normParams.x -Y $normParams.y -Button $normParams.button -Count $normParams.count
                }
                'move' {
                    $stepOut = Set-ScreenCursor -X $normParams.x -Y $normParams.y
                }
                'drag' {
                    $dp = @{
                        FromX  = $normParams.x1
                        FromY  = $normParams.y1
                        ToX    = $normParams.x2
                        ToY    = $normParams.y2
                        Steps  = $normParams.steps
                        StepMs = $normParams.step_ms
                        Button = $normParams.button
                    }
                    if ($normParams.duration_ms -gt 0) { $dp.DurationMs = $normParams.duration_ms }
                    $stepOut = Invoke-ScreenDrag @dp
                }
                'scroll' {
                    $sp = @{ Notches = $normParams.notches; Horizontal = [bool]$normParams.horizontal }
                    if ($normParams.Contains('x') -and $normParams.Contains('y')) {
                        $sp.X = $normParams.x
                        $sp.Y = $normParams.y
                    }
                    $stepOut = Invoke-ScreenScroll @sp
                }
                'type' {
                    $stepOut = Send-ScreenText -Text $normParams.text -DelayMs $normParams.delay_ms
                }
                'key' {
                    $stepOut = Send-ScreenKey -Chord $normParams.chord -HoldMs $normParams.hold_ms
                }
                'sleep' {
                    Start-Sleep -Milliseconds $normParams.ms
                    $stepOut = [pscustomobject]@{ Action = 'sleep'; Ms = $normParams.ms }
                }
                'shot_grid' {
                    $gp = @{
                        MaxWidth = $normParams.max_width
                        Quality  = $normParams.quality
                        GridStep = $normParams.grid_step
                        Format   = $normParams.format
                    }
                    if ($normParams.Contains('output_path')) { $gp.OutputPath = $normParams.output_path }
                    if ($normParams.Contains('region')) { $gp.Region = $normParams.region }
                    $stepOut = Get-ScreenShotGrid @gp
                }
            }
            [void]$results.Add([pscustomobject]@{
                index  = $idx
                op     = $op
                ok     = $true
                result = $stepOut
            })
            $completed++
        }
        catch {
            return [pscustomobject]@{
                ok              = $false
                dry_run         = $false
                aborted_at      = $idx
                reason          = 'step_failed'
                error           = $_.Exception.Message
                completed_steps = $completed
                total_steps     = $stepList.Count
                results         = $results.ToArray()
            }
        }
    }

    $final = [ordered]@{
        ok              = $true
        dry_run         = [bool]$DryRun
        completed_steps = $completed
        total_steps     = $stepList.Count
        results         = $results.ToArray()
    }
    if ($ReturnShotGrid) {
        $gp = @{
            MaxWidth = $ShotGridMaxWidth
            Quality  = $ShotGridQuality
            GridStep = $ShotGridStep
        }
        if ($ShotGridPath) { $gp.OutputPath = $ShotGridPath }
        $shot = Get-ScreenShotGrid @gp
        $final.shot_grid_path = $shot.path
        $final.shot_grid = $shot
    }
    return [pscustomobject]$final
}

# ---------------------------------------------------------------------------
# Read: windows and controls
# ---------------------------------------------------------------------------

function Get-ScreenWindow {
    <#
    .SYNOPSIS  List top-level windows, optionally filtered by title substring.
    .EXAMPLE   Get-ScreenWindow | Format-Table HandleHex,Title,Width,Height
    .EXAMPLE   Get-ScreenWindow -Title edge
    #>
    [CmdletBinding()]
    param(
        [string]$Title,
        [switch]$IncludeHidden,
        [switch]$IncludeMinimized
    )
    $all = [ScreenOps.Native]::ListWindows([bool]$IncludeHidden)
    $out = @()
    foreach ($w in $all) {
        if (-not $IncludeMinimized -and $w.Minimized) { continue }
        if ($Title -and ($w.Title -notmatch [regex]::Escape($Title))) { continue }
        $out += [pscustomobject]@{
            HandleHex = $w.HandleHex
            Handle    = $w.Handle
            Title     = $w.Title
            Process   = $w.Process
            Pid       = $w.Pid
            X         = $w.X
            Y         = $w.Y
            Width     = $w.Width
            Height    = $w.Height
            Minimized = $w.Minimized
            Maximized = $w.Maximized
        }
    }
    return $out
}

function Get-ScreenControl {
    <#
    .SYNOPSIS  Dump the UIA control tree of a window (the "controls" view).
    .EXAMPLE   Get-ScreenControl -Window 'Notepad' | Format-Table
    .EXAMPLE   Get-ScreenControl -Window 'Chrome' -Name 'Address' -ControlType Edit
    #>
    [CmdletBinding()]
    param(
        [string]$Window,
        $Hwnd,
        [int]$Max = 400,
        [string]$Name,
        [string]$ControlType,
        [switch]$IncludeOffscreen,
        [switch]$Exact
    )
    $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
    if ($Name -or $ControlType) {
        $nodes = [ScreenOps.Ui]::Find($info.Handle, $Name, $ControlType, [bool]$Exact)
    }
    else {
        $nodes = [ScreenOps.Ui]::Tree($info.Handle, $Max, [bool]$IncludeOffscreen)
    }
    $out = @()
    foreach ($n in $nodes) {
        $out += [pscustomobject]@{
            Index        = $n.Index
            Depth        = $n.Depth
            ControlType  = $n.ControlType
            Name         = $n.Name
            AutomationId = $n.AutomationId
            Class        = $n.ClassName
            X            = $n.X
            Y            = $n.Y
            Width        = $n.Width
            Height       = $n.Height
            Enabled      = $n.Enabled
            Offscreen    = $n.Offscreen
            Invokable    = $n.HasInvoke
            HasValue     = $n.HasValue
        }
    }
    return $out
}

function Get-ScreenCursor {
    <#
    .SYNOPSIS  Current pointer position in physical screen pixels.
    #>
    [CmdletBinding()]
    param()
    $p = [ScreenOps.Native]::GetCursor()
    return [pscustomobject]@{ X = $p[0]; Y = $p[1] }
}

# ---------------------------------------------------------------------------
# Read: OCR
# ---------------------------------------------------------------------------

$script:AwaitMethod = $null
function Invoke-WinRtAwait {
    param($Operation, [Type]$ResultType)
    if (-not ('System.WindowsRuntimeSystemExtensions' -as [type])) {
        Add-Type -AssemblyName System.Runtime.WindowsRuntime
    }
    if (-not $script:AwaitMethod) {
        $script:AwaitMethod = [System.WindowsRuntimeSystemExtensions].GetMethods() |
            Where-Object {
                $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
                $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
            } | Select-Object -First 1
    }
    $netTask = $script:AwaitMethod.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

function Get-ScreenOcr {
    <#
    .SYNOPSIS  OCR the screen, a window, or a region using the built-in Windows OCR engine.
    .EXAMPLE   Get-ScreenOcr -Window 'Notepad' | Select-Object Text,X,Y
    .EXAMPLE   Get-ScreenOcr -Region 0,0,800,400 -Language en-US
    .EXAMPLE   (Get-ScreenOcr).Text -join "`n"
    #>
    [CmdletBinding()]
    param(
        [string]$Window,
        $Hwnd,
        [int[]]$Region,
        [string]$Language,
        [int]$MinWordConfidence = 0,
        [switch]$AsText
    )
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage, ContentType = WindowsRuntime]

    $offsetX = 0; $offsetY = 0
    if ($Region -and $Region.Count -eq 4) {
        $bmp = [ScreenOps.Native]::CaptureScreen($Region[0], $Region[1], $Region[2], $Region[3])
        $offsetX = $Region[0]; $offsetY = $Region[1]
    }
    elseif ($Window -or $Hwnd) {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd
        $bmp = [ScreenOps.Native]::CaptureWindow($info.Handle)
        if (-not $bmp) { throw "Failed to capture window $($info.HandleHex)" }
        $offsetX = $info.X; $offsetY = $info.Y
    }
    else {
        $bmp = [ScreenOps.Native]::CaptureScreen(0, 0, 0, 0)
    }

    $w = $bmp.Width; $h = $bmp.Height
    $bytes = [ScreenOps.Native]::BitmapToPngBytes($bmp)
    $bmp.Dispose()

    $ras = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $dw = New-Object Windows.Storage.Streams.DataWriter -ArgumentList $ras
    $dw.WriteBytes($bytes)
    Invoke-WinRtAwait ($dw.StoreAsync()) ([uint32]) | Out-Null
    $dw.DetachStream() | Out-Null
    $ras.Seek(0)

    $decoder = Invoke-WinRtAwait ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $sb = Invoke-WinRtAwait ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

    if ($Language) {
        $lang = New-Object Windows.Globalization.Language -ArgumentList $Language
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
    }
    else {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    }
    if (-not $engine) {
        $avail = ([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }) -join ', '
        throw "No OCR engine for language '$Language'. Available: $avail"
    }

    $result = Invoke-WinRtAwait ($engine.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])

    $rows = New-Object System.Collections.ArrayList
    $offsetX = [int]$offsetX; $offsetY = [int]$offsetY
    foreach ($line in $result.Lines) {
        $wordList = New-Object System.Collections.Generic.List[string]
        $x = 0; $y = 0; $w2 = 0; $h2 = 0
        $words = @($line.Words)
        if ($words.Count -gt 0) {
            foreach ($word in $words) { [void]$wordList.Add([string]$word.Text) }
            $r = $words[0].BoundingRect
            $rx = [double](@($r.X)[0]); $ry = [double](@($r.Y)[0])
            $rw = [double](@($r.Width)[0]); $rh = [double](@($r.Height)[0])
            $x = [int]($offsetX + $rx); $y = [int]($offsetY + $ry)
            $w2 = [int]$rw; $h2 = [int]$rh
        }
        [void]$rows.Add([pscustomobject]@{
            Text   = [string]$line.Text
            Words  = $wordList.ToArray()
            X      = $x
            Y      = $y
            Width  = $w2
            Height = $h2
        })
    }
    if ($AsText) { return ((($rows | ForEach-Object { $_.Text }) -join "`n")) }
    return $rows.ToArray()
}

# ---------------------------------------------------------------------------
# Act: pointer
# ---------------------------------------------------------------------------

function Set-ScreenCursor {
    <#
    .SYNOPSIS  Move the pointer to absolute screen pixels.
    #>
    [CmdletBinding()]
    param([Parameter(Mandatory)][int]$X, [Parameter(Mandatory)][int]$Y)
    [ScreenOps.Native]::MoveTo($X, $Y)
    Start-Sleep -Milliseconds 30
    return (Get-ScreenCursor)
}

function Invoke-ScreenClick {
    <#
    .SYNOPSIS  Click at coordinates, a control index, or a control name.
    .EXAMPLE   Invoke-ScreenClick -X 200 -Y 300
    .EXAMPLE   Invoke-ScreenClick -Name 'Sign in' -Window 'Edge'
    .EXAMPLE   Invoke-ScreenClick -Index 12 -Window 'Notepad' -Button Right
    #>
    [CmdletBinding(DefaultParameterSetName = 'Point')]
    param(
        [Parameter(ParameterSetName = 'Point', Mandatory)][int]$X,
        [Parameter(ParameterSetName = 'Point', Mandatory)][int]$Y,
        [Parameter(ParameterSetName = 'Index', Mandatory)][int]$Index,
        [Parameter(ParameterSetName = 'Name', Mandatory)][string]$Name,
        [string]$Window,
        $Hwnd,
        [ValidateSet('Left','Right','Middle')][string]$Button = 'Left',
        [int]$Count = 1,
        [int]$DelayMs = 120,
        [switch]$Exact,
        [switch]$NoInvoke
    )
    $btn = switch ($Button) { 'Right' { 2 } 'Middle' { 3 } default { 1 } }

    if ($PSCmdlet.ParameterSetName -eq 'Name') {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
        if (-not $NoInvoke -and $btn -eq 1 -and $Count -eq 1) {
            $how = ''
            if ([ScreenOps.Ui]::InvokeByName($info.Handle, $Name, [bool]$Exact, [ref]$how)) {
                return [pscustomobject]@{ Action = 'click'; Target = "name:$Name"; Method = $how; Window = $info.HandleHex }
            }
        }
        $hits = @(Get-ScreenControl -Hwnd $info.Handle -Name $Name -Exact:$Exact -Max 4000)
        if ($hits.Count -eq 0) { throw "No control named '$Name' in window $($info.HandleHex)" }
        $t = $hits[0]
        $cx = [int]($t.X + $t.Width / 2); $cy = [int]($t.Y + $t.Height / 2)
        [ScreenOps.Native]::ClickAt($cx, $cy, $btn, $Count, $DelayMs)
        return [pscustomobject]@{ Action = 'click'; Target = "name:$Name"; Method = 'point'; X = $cx; Y = $cy; Window = $info.HandleHex }
    }

    if ($PSCmdlet.ParameterSetName -eq 'Index') {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
        $nodes = [ScreenOps.Ui]::Tree($info.Handle, 4000, $true)
        $t = $nodes | Where-Object { $_.Index -eq $Index } | Select-Object -First 1
        if (-not $t) { throw "No control with index $Index in window $($info.HandleHex)" }
        $cx = [int]($t.X + $t.Width / 2); $cy = [int]($t.Y + $t.Height / 2)
        [ScreenOps.Native]::ClickAt($cx, $cy, $btn, $Count, $DelayMs)
        return [pscustomobject]@{ Action = 'click'; Target = "index:$Index"; Control = $t.ControlType; Name = $t.Name; Method = 'point'; X = $cx; Y = $cy; Window = $info.HandleHex }
    }

    [ScreenOps.Native]::ClickAt($X, $Y, $btn, $Count, $DelayMs)
    return [pscustomobject]@{ Action = 'click'; Target = 'point'; X = $X; Y = $Y; Button = $Button; Count = $Count }
}

function Invoke-ScreenDrag {
    <#
    .SYNOPSIS  Drag from one point to another with smooth interpolated steps.
    .EXAMPLE   Invoke-ScreenDrag -FromX 100 -FromY 200 -ToX 500 -ToY 200 -Steps 20 -DurationMs 300
    .EXAMPLE   Invoke-ScreenDrag -X1 100 -Y1 200 -X2 500 -Y2 400 -Button Right -Steps 15
    #>
    [CmdletBinding(SupportsShouldProcess = $true)]
    param(
        [Parameter(Mandatory)][Alias('X1')][int]$FromX,
        [Parameter(Mandatory)][Alias('Y1')][int]$FromY,
        [Parameter(Mandatory)][Alias('X2')][int]$ToX,
        [Parameter(Mandatory)][Alias('Y2')][int]$ToY,
        [ValidateRange(1, 200)][int]$Steps = 15,
        [ValidateRange(0, 10000)][int]$DurationMs = 0,
        [ValidateRange(0, 1000)][int]$StepMs = 12,
        [ValidateSet('Left','Right','Middle')][string]$Button = 'Left'
    )
    $btn = switch ($Button) { 'Right' { 2 } 'Middle' { 3 } default { 1 } }
    $effectiveStepMs = if ($PSBoundParameters.ContainsKey('DurationMs') -and $DurationMs -gt 0) {
        [int][math]::Max(0, [math]::Round($DurationMs / [double]$Steps))
    }
    else {
        $StepMs
    }
    if ($PSCmdlet.ShouldProcess("($FromX,$FromY) -> ($ToX,$ToY)", "Drag $Button ($Steps steps, ${effectiveStepMs}ms/step)")) {
        [ScreenOps.Native]::Drag($FromX, $FromY, $ToX, $ToY, $btn, $Steps, $effectiveStepMs)
    }
    return [pscustomobject]@{
        Action     = 'drag'
        From       = "$FromX,$FromY"
        To         = "$ToX,$ToY"
        X1         = $FromX
        Y1         = $FromY
        X2         = $ToX
        Y2         = $ToY
        Steps      = $Steps
        StepMs     = $effectiveStepMs
        DurationMs = ($effectiveStepMs * $Steps)
        Button     = $Button
    }
}

function Invoke-ScreenScroll {
    <#
    .SYNOPSIS  Scroll at the current pointer or at explicit screen coordinates (supports negative multi-monitor coordinates).
    .EXAMPLE   Invoke-ScreenScroll -X 600 -Y 500 -Notches 3
    .EXAMPLE   Invoke-ScreenScroll -X -500 -Y 200 -Notches -3 -Horizontal
    #>
    [CmdletBinding(SupportsShouldProcess = $true)]
    param(
        [int]$X = 0,
        [int]$Y = 0,
        [Alias('Delta')][int]$Notches = 3,
        [switch]$Horizontal
    )
    $hasX = $PSBoundParameters.ContainsKey('X')
    $hasY = $PSBoundParameters.ContainsKey('Y')
    if ($hasX -xor $hasY) {
        throw 'Invoke-ScreenScroll requires both -X and -Y when specifying coordinates.'
    }
    $moveFirst = $hasX -and $hasY
    $targetDesc = if ($moveFirst) { "($X,$Y)" } else { 'current cursor' }
    if ($PSCmdlet.ShouldProcess($targetDesc, "Scroll $Notches notches (horizontal=$([bool]$Horizontal))")) {
        [ScreenOps.Native]::ScrollAt($X, $Y, $Notches, [bool]$Horizontal, $moveFirst)
    }
    return [pscustomobject]@{
        Action     = 'scroll'
        X          = $(if ($moveFirst) { $X } else { $null })
        Y          = $(if ($moveFirst) { $Y } else { $null })
        Pinpoint   = $moveFirst
        Notches    = $Notches
        Horizontal = [bool]$Horizontal
    }
}

# ---------------------------------------------------------------------------
# Act: keyboard
# ---------------------------------------------------------------------------

function Send-ScreenText {
    <#
    .SYNOPSIS  Type text into the focused control. Unicode-safe (Chinese, symbols).
    .EXAMPLE   Send-ScreenText -Text 'hello 世界'
    .EXAMPLE   Send-ScreenText -Window 'Notepad' -ClickAt 900,400 -Text 'first line'
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory, ValueFromPipeline)][string]$Text,
        [string]$Window,
        $Hwnd,
        [int[]]$ClickAt,
        [int]$DelayMs = 0,
        [int]$SettleMs = 150
    )
    if ($Window -or $Hwnd) {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
        [void][ScreenOps.Native]::Focus($info.Handle)
        Start-Sleep -Milliseconds $SettleMs
    }
    if ($ClickAt -and $ClickAt.Count -eq 2) {
        [ScreenOps.Native]::ClickAt([int]$ClickAt[0], [int]$ClickAt[1], 1, 1, 80)
        Start-Sleep -Milliseconds 150
    }
    [ScreenOps.Native]::SendUnicodeText($Text, $DelayMs)
    return [pscustomobject]@{ Action = 'type'; Length = $Text.Length }
}

function Send-ScreenKey {
    <#
    .SYNOPSIS  Send a key chord such as 'ctrl+s', 'alt+tab', 'enter', 'f5'.
    .EXAMPLE   Send-ScreenKey -Chord 'ctrl+shift+esc'
    .EXAMPLE   Send-ScreenKey -Chord 'enter'
    .EXAMPLE   Send-ScreenKey -Chord 'ctrl+a' -Window 'Notepad'
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory, ValueFromPipeline)][string]$Chord,
        [string]$Window,
        $Hwnd,
        [int]$HoldMs = 30
    )
    if ($Window -or $Hwnd) {
        $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
        [void][ScreenOps.Native]::Focus($info.Handle)
        Start-Sleep -Milliseconds 150
    }
    $tokens = $Chord -split '\+'
    $vks = @()
    foreach ($t in $tokens) { if ($t.Trim()) { $vks += (ConvertTo-ScreenVk -Token $t) } }
    if ($vks.Count -eq 0) { throw "Empty chord: '$Chord'" }
    foreach ($vk in $vks) { [ScreenOps.Native]::KeyDown([uint16]$vk) }
    Start-Sleep -Milliseconds $HoldMs
    for ($i = $vks.Count - 1; $i -ge 0; $i--) { [ScreenOps.Native]::KeyUp([uint16]$vks[$i]) }
    return [pscustomobject]@{ Action = 'key'; Chord = $Chord; Vks = $vks }
}

# ---------------------------------------------------------------------------
# Act: window management
# ---------------------------------------------------------------------------

function Set-ScreenWindowState {
    <#
    .SYNOPSIS  Focus, minimize, maximize, restore, or close a window.
    #>
    [CmdletBinding()]
    param(
        [string]$Window,
        $Hwnd,
        [Parameter(Mandatory)][ValidateSet('Focus','Minimize','Maximize','Restore','Close')][string]$State
    )
    $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
    switch ($State) {
        'Focus'    { [void][ScreenOps.Native]::Focus($info.Handle) }
        'Minimize' { [void][ScreenOps.Native]::Minimize($info.Handle) }
        'Maximize' { [void][ScreenOps.Native]::Maximize($info.Handle) }
        'Restore'  { [void][ScreenOps.Native]::Restore($info.Handle) }
        'Close'    { [void][ScreenOps.Native]::CloseWindow($info.Handle) }
    }
    Start-Sleep -Milliseconds 120
    return [pscustomobject]@{ Action = $State; Window = $info.HandleHex; Title = $info.Title }
}

function Move-ScreenWindow {
    <#
    .SYNOPSIS  Move and optionally resize a window.
    #>
    [CmdletBinding()]
    param(
        [string]$Window,
        $Hwnd,
        [Parameter(Mandatory)][int]$X,
        [Parameter(Mandatory)][int]$Y,
        [int]$Width = 0,
        [int]$Height = 0
    )
    $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
    [void][ScreenOps.Native]::SetWindowPos2($info.Handle, $X, $Y, $Width, $Height)
    Start-Sleep -Milliseconds 100
    return (Get-ScreenWindow -IncludeMinimized | Where-Object { $_.Handle -eq $info.Handle } | Select-Object -First 1)
}

# ---------------------------------------------------------------------------
# Act: set value on a control
# ---------------------------------------------------------------------------

function Set-ScreenValue {
    <#
    .SYNOPSIS  Set a UIA ValuePattern control's text directly (no keystrokes).
    .EXAMPLE   Set-ScreenValue -Window 'Edge' -Name 'Address and search bar' -Value 'https://example.com'
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$Value,
        [string]$Window,
        $Hwnd,
        [switch]$Exact
    )
    $info = Resolve-ScreenWindow -Title $Window -Hwnd $Hwnd -AllowMinimized
    $status = [ScreenOps.Ui]::SetValueByName($info.Handle, $Name, $Value, [bool]$Exact)
    if ($status -ne 'ok') {
        switch ($status) {
            'not-found'        { throw "No control named '$Name' in window $($info.HandleHex)" }
            'no-value-pattern' { throw "Control '$Name' does not expose a ValuePattern; focus it and use Send-ScreenText instead" }
            default            { throw "Could not set value on '$Name': $status" }
        }
    }
    return [pscustomobject]@{ Action = 'set-value'; Name = $Name; Value = $Value; Window = $info.HandleHex }
}

# ---------------------------------------------------------------------------
# Wait
# ---------------------------------------------------------------------------

function Wait-ScreenWindow {
    <#
    .SYNOPSIS  Block until a window title appears (or disappears with -Gone).
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Title,
        [int]$TimeoutSeconds = 30,
        [int]$IntervalMs = 250,
        [switch]$Gone
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        $hit = @(Get-ScreenWindow -Title $Title -IncludeHidden -IncludeMinimized)
        if ($Gone) { if ($hit.Count -eq 0) { return $true } }
        else { if ($hit.Count -gt 0) { return $hit[0] } }
        Start-Sleep -Milliseconds $IntervalMs
    } while ((Get-Date) -lt $deadline)
    if ($Gone) { throw "Window matching '$Title' still present after ${TimeoutSeconds}s" }
    throw "Window matching '$Title' did not appear within ${TimeoutSeconds}s"
}

function Wait-ScreenText {
    <#
    .SYNOPSIS  Block until OCR sees the given text (or it disappears with -Gone).
    .EXAMPLE   Wait-ScreenText -Text 'Installation complete' -TimeoutSeconds 600
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Text,
        [string]$Window,
        $Hwnd,
        [int[]]$Region,
        [int]$TimeoutSeconds = 60,
        [int]$IntervalMs = 1000,
        [switch]$Gone,
        [switch]$CaseSensitive
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        try {
            $lines = @(Get-ScreenOcr -Window $Window -Hwnd $Hwnd -Region $Region)
            $hay = ($lines | ForEach-Object { $_.Text }) -join "`n"
            $cmp = if ($CaseSensitive) { [StringComparison]::Ordinal } else { [StringComparison]::OrdinalIgnoreCase }
            $found = $hay.IndexOf($Text, $cmp) -ge 0
            if ($Gone) { if (-not $found) { return $true } }
            else { if ($found) { return $true } }
        }
        catch { }
        Start-Sleep -Milliseconds $IntervalMs
    } while ((Get-Date) -lt $deadline)
    if ($Gone) { throw "Text '$Text' still visible after ${TimeoutSeconds}s" }
    throw "Text '$Text' not seen within ${TimeoutSeconds}s"
}

# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------

function Test-ScreenOps {
    <#
    .SYNOPSIS  Self-check every capability layer and report pass/fail.
    #>
    [CmdletBinding()]
    param([switch]$Quiet)
    $rows = @()
    function Add-Row($name, $ok, $detail) {
        $script:doctorRows += [pscustomobject]@{ Check = $name; Result = $(if ($ok) { 'PASS' } else { 'FAIL' }); Detail = $detail }
    }
    $script:doctorRows = @()

    $psv = $PSVersionTable.PSVersion.ToString()
    Add-Row 'PowerShell' ($PSVersionTable.PSVersion.Major -ge 5) "v$psv ($($PSVersionTable.PSEdition))"
    Add-Row 'Native layer' ('ScreenOps.Native' -as [type] -ne $null) 'C# P/Invoke loaded'
    Add-Row 'UIAutomation' ('ScreenOps.Ui' -as [type] -ne $null) 'control tree + patterns'

    try { $vs = [ScreenOps.Native]::GetVirtualScreen(); Add-Row 'Capture' $true "virtual screen $($vs[2])x$($vs[3])" }
    catch { Add-Row 'Capture' $false $_.Exception.Message }

    try { $bmp = [ScreenOps.Native]::CaptureScreen(0, 0, 64, 64); $bmp.Dispose(); Add-Row 'GDIScreen' $true 'bitmap ok' }
    catch { Add-Row 'GDIScreen' $false $_.Exception.Message }

    try { $w = @([ScreenOps.Native]::ListWindows($false)); Add-Row 'EnumWindows' ($w.Count -gt 0) "$($w.Count) visible windows" }
    catch { Add-Row 'EnumWindows' $false $_.Exception.Message }

    try { [ScreenOps.Native]::MoveTo(0, 0); $p = [ScreenOps.Native]::GetCursor(); Add-Row 'Pointer' $true "cursor $($p[0]),$($p[1])" }
    catch { Add-Row 'Pointer' $false $_.Exception.Message }

    try {
        $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
        $langs = ([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }) -join ','
        Add-Row 'OCR' ([bool]$langs) "languages: $langs"
    }
    catch { Add-Row 'OCR' $false $_.Exception.Message }

    try { $n = [ScreenOps.Ui]::Tree([ScreenOps.Native]::GetForeground(), 20, $true); Add-Row 'UITree' ($n.Length -gt 0) "$($n.Length) nodes in foreground" }
    catch { Add-Row 'UITree' $false $_.Exception.Message }

    if ($Quiet) { return ($script:doctorRows | Where-Object { $_.Result -eq 'FAIL' }).Count -eq 0 }
    return $script:doctorRows
}

Export-ModuleMember -Function @(
    'Get-ScreenShot','Get-ScreenShotGrid','Get-ScreenWindow','Get-ScreenControl','Get-ScreenCursor',
    'Get-ScreenOcr','Wait-ScreenWindow','Wait-ScreenText',
    'Set-ScreenCursor','Invoke-ScreenClick','Invoke-ScreenDrag','Invoke-ScreenScroll','Invoke-ScreenBatch',
    'Send-ScreenText','Send-ScreenKey','Set-ScreenValue',
    'Set-ScreenWindowState','Move-ScreenWindow','Test-ScreenOps'
)
