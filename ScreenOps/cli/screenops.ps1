#Requires -Version 5.1
<#
    screenops - command line front end for the ScreenOps module.

    screenops shot      [-w <window>] [-o <file>] [-r x,y,w,h] [-jpg] [-cursor]
    screenops shot-grid [-w <window>] [-o <file>] [-r x,y,w,h] [-max-width <n>] [-quality <n>]
                        [-grid-step <n>] [-minor-step <n>] [-jpg|-png]
    screenops batch     [-steps <json> | -steps-file <path>] [-expect-hwnd <n>] [-expect-title <text>]
                        [-dry-run] [-return-shot-grid] [-max-width <n>] [-quality <n>] [-grid-step <n>] [-shot-path <file>]
    screenops windows   [-title <text>] [-all]
    screenops tree      [-w <window>] [-name <text>] [-type <controlType>] [-max <n>] [-offscreen] [-exact]
    screenops click     [-x <n> -y <n>] | [-name <text>] | [-index <n>] [-w <window>] [-button left|right|middle] [-count <n>] [-exact] [-noinvoke]
    screenops type      -text <text> [-w <window>] [-click x,y] [-delay <ms>]
    screenops key       -chord <ctrl+s> [-w <window>]
    screenops scroll    [-x <n> -y <n>] [-notches <n> | -delta <n>] [-h]
    screenops drag      -from x,y -to x,y | -x1 N -y1 N -x2 N -y2 N [-steps <n>] [-duration <ms>] [-step-ms <n>] [-button left|right|middle]
    screenops cursor
    screenops ocr    [-w <window>] [-r x,y,w,h] [-lang <tag>] [-text]
    screenops wait   -window <text> [-timeout <s>] [-gone] | -text <text> [-w <window>] [-timeout <s>] [-gone]
    screenops focus|min|max|restore|close -w <window>
    screenops move   -w <window> -x <n> -y <n> [-width <n>] [-height <n>]
    screenops set    -name <control> -value <text> [-w <window>]
    screenops value  -name <control> [-w <window>]
    screenops doctor [-quiet]
    screenops skill                 print the agent cheat sheet

    Global:  -json    emit JSON instead of a table
#>
$ErrorActionPreference = 'Stop'
$script:Json = $false

# Raw argument parsing: no [CmdletBinding()], so -o / -w / -h reach us untouched
# instead of being claimed by PowerShell's common parameters.
$all = @()
foreach ($a in $args) { $all += [string]$a }
$Command = if ($all.Count -gt 0) { $all[0] } else { 'help' }
$ArgList = if ($all.Count -gt 1) { $all[1..($all.Count - 1)] } else { @() }

# --- load module -------------------------------------------------------------
$modPath = $null
if ($PSScriptRoot) {
    $candidate = Join-Path (Split-Path -Parent $PSScriptRoot) 'ScreenOps.psm1'
    if (Test-Path $candidate) { $modPath = $candidate }
    $candidate2 = Join-Path $PSScriptRoot 'ScreenOps.psm1'
    if (-not $modPath -and (Test-Path $candidate2)) { $modPath = $candidate2 }
}
if ($modPath) {
    Import-Module $modPath -Force -ErrorAction Stop
}
else {
    Import-Module ScreenOps -ErrorAction Stop
}

# --- tiny argument parser ----------------------------------------------------
function Convert-ArgList {
    param([string[]]$Tokens)
    $opt = @{}
    $pos = New-Object System.Collections.ArrayList
    for ($i = 0; $i -lt $Tokens.Count; $i++) {
        $t = $Tokens[$i]
        if ($t -match '^-{1,2}([A-Za-z][\w-]*)(?:=(.*))?$') {
            $name = $matches[1].ToLowerInvariant()
            if ($matches.Count -ge 2 -and $null -ne $matches[2]) { $opt[$name] = $matches[2] }
            elseif ($i + 1 -lt $Tokens.Count -and $Tokens[$i + 1] -notmatch '^-{1,2}[A-Za-z][\w-]*$') {
                $opt[$name] = $Tokens[$i + 1]; $i++
            }
            else { $opt[$name] = $true }
        }
        else { [void]$pos.Add($t) }
    }
    return @{ Opt = $opt; Pos = $pos.ToArray() }
}

function O { param($Opts, [string[]]$Names, $Default = $null)
    foreach ($n in $Names) { if ($Opts.ContainsKey($n)) { return $Opts[$n] } }
    return $Default
}
function Has { param($Opts, [string[]]$Names)
    foreach ($n in $Names) { if ($Opts.ContainsKey($n)) { return $true } }
    return $false
}
function To-IntArr { param($v, [int]$Count)
    if ($null -eq $v -or $v -eq $true) { return $null }
    $parts = ([string]$v) -split '[,; ]+' | Where-Object { $_ -ne '' }
    $out = @()
    foreach ($p in $parts) { $out += [int]$p }
    if ($out.Count -ne $Count) { throw "Expected $Count comma separated numbers, got '$v'" }
    return $out
}

function Emit {
    param($Data)
    if ($null -eq $Data) { return }
    if ($script:Json) { return (ConvertTo-Json -InputObject $Data -Depth 6) }
    if ($Data -is [System.Collections.IEnumerable] -and $Data -isnot [string]) {
        $arr = @($Data)
        if ($arr.Count -eq 0) { return '(no results)' }
        return ($arr | Format-Table -AutoSize | Out-String -Width 240).TrimEnd()
    }
    return ($Data | Format-List | Out-String).TrimEnd()
}

# --- global flags ------------------------------------------------------------
$parsed = Convert-ArgList -Tokens $ArgList
$opts = $parsed.Opt
$posArgs = $parsed.Pos
if (Has $opts @('json')) { $script:Json = $true }

$win  = O $opts @('w','window')
$hwnd = O $opts @('hwnd','h')

function Get-HwndOrNull {
    if ($null -ne $hwnd -and $hwnd -isnot [bool] -and [string]$hwnd -ne '') { return [long]$hwnd }
    return $null
}

$result = $null
try {
    switch ($Command.ToLowerInvariant()) {

        'shot' {
            $p = @{}
            if ($win) { $p.Window = [string]$win }
            elseif (Get-HwndOrNull) { $p.Hwnd = Get-HwndOrNull }
            $out = O $opts @('o','out','path')
            if ($out) { $p.Path = [string]$out }
            $r = O $opts @('r','region')
            if ($r) { $p.Region = To-IntArr $r 4 }
            if (Has $opts @('jpg','jpeg')) { $p.Format = 'jpg' }
            $q = O $opts @('quality')
            if ($q) { $p.Quality = [int]$q }
            $result = Get-ScreenShot @p -PassThru
            if (Has $opts @('cursor')) {
                $cur = Get-ScreenCursor
                $result | Add-Member -NotePropertyName Cursor -NotePropertyValue "$($cur.X),$($cur.Y)" -Force
            }
        }

        { $_ -in @('shot-grid','shot_grid') } {
            $p = @{}
            if ($win) { $p.Window = [string]$win }
            elseif (Get-HwndOrNull) { $p.Hwnd = Get-HwndOrNull }
            $out = O $opts @('o','out','path','output-path')
            if ($out) { $p.OutputPath = [string]$out }
            $r = O $opts @('r','region')
            if ($r) { $p.Region = To-IntArr $r 4 }
            $mw = O $opts @('max-width','maxwidth')
            if ($null -ne $mw -and $mw -isnot [bool]) { $p.MaxWidth = [int]$mw }
            $q = O $opts @('quality')
            if ($null -ne $q -and $q -isnot [bool]) { $p.Quality = [int]$q }
            $gs = O $opts @('grid-step','gridstep','step')
            if ($null -ne $gs -and $gs -isnot [bool]) { $p.GridStep = [int]$gs }
            $ms = O $opts @('minor-step','minorstep')
            if ($null -ne $ms -and $ms -isnot [bool]) { $p.MinorStep = [int]$ms }
            if (Has $opts @('png')) { $p.Format = 'png' }
            elseif (Has $opts @('jpg','jpeg')) { $p.Format = 'jpg' }
            $result = Get-ScreenShotGrid @p
        }

        'batch' {
            $p = @{}
            $sf = O $opts @('steps-file','stepsfile','file')
            $sj = O $opts @('steps')
            if ($sf) { $p.StepsFile = [string]$sf }
            elseif ($null -ne $sj -and $sj -isnot [bool]) { $p.Steps = [string]$sj }
            elseif ($posArgs.Count -ge 1) { $p.Steps = [string]$posArgs[0] }
            $eh = O $opts @('expect-hwnd','expect-foreground-hwnd')
            if ($null -ne $eh -and $eh -isnot [bool]) { $p.ExpectForegroundHwnd = [long]$eh }
            $et = O $opts @('expect-title','expect-foreground-title')
            if ($null -ne $et -and $et -isnot [bool]) { $p.ExpectForegroundTitle = [string]$et }
            if (Has $opts @('dry-run','dryrun')) { $p.DryRun = $true }
            if (Has $opts @('return-shot-grid','returnshotgrid','shot-grid')) { $p.ReturnShotGrid = $true }
            $mw = O $opts @('max-width','maxwidth')
            if ($null -ne $mw -and $mw -isnot [bool]) { $p.ShotGridMaxWidth = [int]$mw }
            $q = O $opts @('quality')
            if ($null -ne $q -and $q -isnot [bool]) { $p.ShotGridQuality = [int]$q }
            $gs = O $opts @('grid-step','gridstep')
            if ($null -ne $gs -and $gs -isnot [bool]) { $p.ShotGridStep = [int]$gs }
            $sp = O $opts @('shot-path','shotpath')
            if ($null -ne $sp -and $sp -isnot [bool]) { $p.ShotGridPath = [string]$sp }
            $result = Invoke-ScreenBatch @p
        }

        'windows' {
            $p = @{ IncludeHidden = (Has $opts @('all','hidden')) }
            if (O $opts @('title','t')) { $p.Title = [string](O $opts @('title','t')) }
            if (Has $opts @('minimized')) { $p.IncludeMinimized = $true }
            $result = Get-ScreenWindow @p
        }

        'tree' {
            $p = @{ Max = 400 }
            if ($win) { $p.Window = [string]$win } elseif ($hwnd) { $p.Hwnd = [long]$hwnd }
            if (O $opts @('name','n')) { $p.Name = [string](O $opts @('name','n')) }
            if (O $opts @('type')) { $p.ControlType = [string](O $opts @('type')) }
            if (O $opts @('max')) { $p.Max = [int](O $opts @('max')) }
            if (Has $opts @('offscreen','all')) { $p.IncludeOffscreen = $true }
            if (Has $opts @('exact')) { $p.Exact = $true }
            $result = Get-ScreenControl @p
        }

        'click' {
            $p = @{}
            if ($win) { $p.Window = [string]$win } elseif ($hwnd) { $p.Hwnd = [long]$hwnd }
            $btn = O $opts @('button','b')
            if ($btn) { $p.Button = (Get-Culture).TextInfo.ToTitleCase(([string]$btn).ToLowerInvariant()) }
            if (O $opts @('count','c')) { $p.Count = [int](O $opts @('count','c')) }
            if (Has $opts @('exact')) { $p.Exact = $true }
            if (Has $opts @('noinvoke')) { $p.NoInvoke = $true }
            if (O $opts @('name','n')) { $p.Name = [string](O $opts @('name','n')) }
            elseif (O $opts @('index','i')) { $p.Index = [int](O $opts @('index','i')) }
            else {
                $x = O $opts @('x'); $y = O $opts @('y')
                if ($null -eq $x -and $posArgs.Count -ge 2) { $x = $posArgs[0]; $y = $posArgs[1] }
                if ($null -eq $x) { throw 'click needs -x/-y, -name, or -index' }
                $p.X = [int]$x; $p.Y = [int]$y
            }
            $result = Invoke-ScreenClick @p
        }

        'type' {
            $text = O $opts @('text','t')
            if ($null -eq $text -and $posArgs.Count -ge 1) { $text = ($posArgs -join ' ') }
            if ($null -eq $text) { throw 'type needs -text' }
            $p = @{ Text = [string]$text }
            if ($win) { $p.Window = [string]$win } elseif ($hwnd) { $p.Hwnd = [long]$hwnd }
            $click = O $opts @('click')
            if ($click) { $p.ClickAt = To-IntArr $click 2 }
            $d = O $opts @('delay')
            if ($d) { $p.DelayMs = [int]$d }
            $result = Send-ScreenText @p
        }

        'key' {
            $chord = O $opts @('chord','k')
            if ($null -eq $chord -and $posArgs.Count -ge 1) { $chord = $posArgs[0] }
            if ($null -eq $chord) { throw 'key needs -chord' }
            $p = @{ Chord = [string]$chord }
            if ($win) { $p.Window = [string]$win } elseif ($hwnd) { $p.Hwnd = [long]$hwnd }
            $result = Send-ScreenKey @p
        }

        'scroll' {
            $p = @{ Notches = 3 }
            $x = O $opts @('x'); $y = O $opts @('y')
            if ($null -ne $x -and $x -isnot [bool]) { $p.X = [int]$x }
            if ($null -ne $y -and $y -isnot [bool]) { $p.Y = [int]$y }
            $n = O $opts @('notches','n','delta')
            if ($null -ne $n -and $n -isnot [bool]) { $p.Notches = [int]$n }
            if (Has $opts @('h','horizontal')) { $p.Horizontal = $true }
            $result = Invoke-ScreenScroll @p
        }

        'drag' {
            $from = O $opts @('from','f'); $to = O $opts @('to','t')
            $x1 = O $opts @('x1'); $y1 = O $opts @('y1'); $x2 = O $opts @('x2'); $y2 = O $opts @('y2')
            if ($null -ne $from -and $null -ne $to) {
                $f = To-IntArr $from 2; $tt = To-IntArr $to 2
                $p = @{ FromX = $f[0]; FromY = $f[1]; ToX = $tt[0]; ToY = $tt[1] }
            }
            elseif ($null -ne $x1 -and $null -ne $y1 -and $null -ne $x2 -and $null -ne $y2) {
                $p = @{ FromX = [int]$x1; FromY = [int]$y1; ToX = [int]$x2; ToY = [int]$y2 }
            }
            else {
                throw 'drag needs -from x,y -to x,y (or -x1 -y1 -x2 -y2)'
            }
            $st = O $opts @('steps')
            if ($null -ne $st -and $st -isnot [bool]) { $p.Steps = [int]$st }
            $dur = O $opts @('duration','duration-ms','durationms')
            if ($null -ne $dur -and $dur -isnot [bool]) { $p.DurationMs = [int]$dur }
            $sm = O $opts @('step-ms','stepms')
            if ($null -ne $sm -and $sm -isnot [bool]) { $p.StepMs = [int]$sm }
            $btn = O $opts @('button','b')
            if ($null -ne $btn -and $btn -isnot [bool]) { $p.Button = (Get-Culture).TextInfo.ToTitleCase(([string]$btn).ToLowerInvariant()) }
            $result = Invoke-ScreenDrag @p
        }

        'cursor' { $result = Get-ScreenCursor }

        'ocr' {
            $p = @{}
            if ($win) { $p.Window = [string]$win } elseif ($hwnd) { $p.Hwnd = [long]$hwnd }
            $r = O $opts @('r','region')
            if ($r) { $p.Region = To-IntArr $r 4 }
            if (O $opts @('lang','language')) { $p.Language = [string](O $opts @('lang','language')) }
            if (Has $opts @('text','plain')) { $p.AsText = $true }
            $result = Get-ScreenOcr @p
        }

        'wait' {
            $t = O $opts @('timeout')
            $sec = if ($t) { [int]$t } else { 30 }
            $target = O $opts @('text','t')
            if ($target) {
                $p = @{ Text = [string]$target; TimeoutSeconds = $sec }
                if ($win) { $p.Window = [string]$win } elseif ($hwnd) { $p.Hwnd = [long]$hwnd }
                if (Has $opts @('gone')) { $p.Gone = $true }
                $r = O $opts @('r','region')
                if ($r) { $p.Region = To-IntArr $r 4 }
                $result = Wait-ScreenText @p
            }
            else {
                $w = O $opts @('window','w')
                if (-not $w) { throw 'wait needs -window <text> or -text <text>' }
                $p = @{ Title = [string]$w; TimeoutSeconds = $sec }
                if (Has $opts @('gone')) { $p.Gone = $true }
                $result = Wait-ScreenWindow @p
            }
        }

        'focus'   { $result = Set-ScreenWindowState -Window $win -Hwnd (Get-HwndOrNull) -State Focus }
        'min'     { $result = Set-ScreenWindowState -Window $win -Hwnd (Get-HwndOrNull) -State Minimize }
        'max'     { $result = Set-ScreenWindowState -Window $win -Hwnd (Get-HwndOrNull) -State Maximize }
        'restore' { $result = Set-ScreenWindowState -Window $win -Hwnd (Get-HwndOrNull) -State Restore }
        'close'   { $result = Set-ScreenWindowState -Window $win -Hwnd (Get-HwndOrNull) -State Close }

        'move' {
            $p = @{ X = [int](O $opts @('x')); Y = [int](O $opts @('y')) }
            if ($win) { $p.Window = [string]$win } elseif ($hwnd) { $p.Hwnd = [long]$hwnd }
            if (O $opts @('width')) { $p.Width = [int](O $opts @('width')) }
            if (O $opts @('height')) { $p.Height = [int](O $opts @('height')) }
            $result = Move-ScreenWindow @p
        }

        'set' {
            $n = O $opts @('name','n'); $v = O $opts @('value','v')
            if (-not $n) { throw 'set needs -name <control> -value <text>' }
            $p = @{ Name = [string]$n; Value = [string]$v }
            if ($win) { $p.Window = [string]$win } elseif ($hwnd) { $p.Hwnd = [long]$hwnd }
            if (Has $opts @('exact')) { $p.Exact = $true }
            $result = Set-ScreenValue @p
        }

        'value' {
            $n = O $opts @('name','n')
            if (-not $n) { throw 'value needs -name <control>' }
            $nodes = Get-ScreenControl -Window ([string]$win) -Hwnd (Get-HwndOrNull) -Name ([string]$n) -Max 4000
            $result = $nodes | Select-Object -First 1
        }

        'doctor' {
            $result = Test-ScreenOps -Quiet:(Has $opts @('quiet','q'))
        }

        'skill' { $result = Get-Content -Raw (Join-Path (Split-Path -Parent $PSScriptRoot) '..\skills\screenops\SKILL.md') -ErrorAction SilentlyContinue }

        'help' { $result = @'
screenops - Windows screen operations (PowerShell 5.1+, no dependencies)

  screenops shot      [-w <window>] [-o <file>] [-r x,y,w,h] [-jpg] [-cursor]
  screenops shot-grid [-w <window>] [-o <file>] [-r x,y,w,h] [-max-width N] [-quality N]
                      [-grid-step N] [-minor-step N] [-jpg|-png]
  screenops batch     [-steps <json> | -steps-file <path>] [-expect-hwnd N] [-expect-title <text>]
                      [-dry-run] [-return-shot-grid] [-max-width N] [-quality N] [-grid-step N] [-shot-path <file>]
  screenops windows   [-title <text>] [-all] [-minimized]
  screenops tree      [-w <window>] [-name <text>] [-type <ControlType>] [-max <n>] [-offscreen] [-exact]
  screenops click     [-x N -y N] | [-name <text>] | [-index N] [-w <window>]
                      [-button left|right|middle] [-count N] [-exact] [-noinvoke]
  screenops type      -text <text> [-w <window>] [-click x,y] [-delay ms]
  screenops key       -chord <ctrl+s> [-w <window>]
  screenops scroll    [-x N -y N] [-notches N | -delta N] [-h]
  screenops drag      -from x,y -to x,y | -x1 N -y1 N -x2 N -y2 N [-steps N] [-duration ms] [-step-ms ms] [-button left|right|middle]
  screenops cursor
  screenops ocr       [-w <window>] [-r x,y,w,h] [-lang en-US|zh-Hans-CN] [-text]
  screenops wait      -window <text> [-timeout s] [-gone]
  screenops wait      -text <text> [-w <window>] [-timeout s] [-gone]
  screenops focus | min | max | restore | close   -w <window>
  screenops move      -w <window> -x N -y N [-width N] [-height N]
  screenops set       -name <control> -value <text> [-w <window>] [-exact]
  screenops value     -name <control> [-w <window>]
  screenops doctor    [-quiet]
  screenops skill     print the agent cheat sheet

Global flag: -json   emit JSON instead of a table
'@ }
        default { throw "Unknown command '$Command'. Run: screenops help" }
    }
}
catch {
    if ($script:Json) {
        '{"error": "' + ($_.Exception.Message -replace '\\','\\' -replace '"','\"') + '"}' | Write-Output
    }
    else {
        Write-Error $_.Exception.Message
    }
    exit 1
}

if ($null -ne $result) { Emit $result }
