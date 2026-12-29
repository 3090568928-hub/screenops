# UIA HTTP bridge client for Windows interactive desktop (default http://127.0.0.1:8799)
# Dot-source this file:   . .\tools\uia-bridge\bridge-client.ps1
# Then:                   Invoke-BridgeHealth; Get-BridgeShot -OutFile shot.png
# Write ops (/click /set /keys /click_xy /activate /drag_xy /batch) pass through risk-gate.ps1 first:
#   default: sensitive actions require confirm (pass -Approved or set $env:BRIDGE_RISK_APPROVED='1');
#   set $env:BRIDGE_RISK_GATE='off' to skip the gate for a batch script.

$script:BridgeBase = if ($env:UIA_BRIDGE_BASE) { $env:UIA_BRIDGE_BASE } else { 'http://127.0.0.1:8799' }
if ($env:BRIDGE_TOKEN) {
    $script:BridgeToken = $env:BRIDGE_TOKEN.Trim()
} elseif ($env:UIA_BRIDGE_TOKEN) {
    $script:BridgeToken = $env:UIA_BRIDGE_TOKEN.Trim()
} else {
    $tokenCandidates = @()
    if ($env:SCREENOPS_TOKEN_FILE) { $tokenCandidates += $env:SCREENOPS_TOKEN_FILE }
    $tokenCandidates += (Join-Path $PSScriptRoot '.screenops_token')
    $script:BridgeTokenFile = $tokenCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    if (-not $script:BridgeTokenFile) { throw '.screenops_token not found (set BRIDGE_TOKEN / UIA_BRIDGE_TOKEN or SCREENOPS_TOKEN_FILE)' }
    $script:BridgeToken = (Get-Content -LiteralPath $script:BridgeTokenFile -Raw).Trim()
}

function Invoke-BridgeGate {
    param(
        [string]$Route,
        [hashtable]$Body = @{},
        [bool]$Approved = $false
    )
    if ("$env:BRIDGE_RISK_GATE" -eq 'off') { return }
    $writeRoutes = @('/click', '/set', '/keys', '/click_xy', '/activate', '/drag_xy', '/batch')
    $routeLow = $Route.ToLowerInvariant()
    if ($writeRoutes -notcontains $routeLow) { return }
    $action = ''
    $target = ''
    switch ($routeLow) {
        '/click' {
            $action = 'click'
            if ($Body.name) { $target = [string]$Body.name }
            elseif ($Body.index) { $target = "index=$($Body.index)" }
            else { $target = 'element' }
        }
        '/click_xy' { $action = 'click'; $target = "coords $($Body.x),$($Body.y)" }
        '/drag_xy' { $action = 'drag'; $target = "coords $($Body.x1),$($Body.y1)->$($Body.x2),$($Body.y2)" }
        '/batch' {
            $action = 'batch'
            $parts = @()
            foreach ($st in @($Body.steps)) {
                if ($null -eq $st) { continue }
                $sop = ''
                $detail = @()
                if ($st -is [System.Collections.IDictionary]) {
                    $sop = [string]$st['op']
                    foreach ($k in @('name', 'text', 'chord', 'hwnd')) {
                        if ($st.Contains($k) -and $null -ne $st[$k] -and "$($st[$k])" -ne '') { $detail += "$k=$($st[$k])" }
                    }
                    if ($st.Contains('chords') -and $st['chords']) { $detail += ('chords=' + (@($st['chords']) -join ',')) }
                    if ($st.Contains('x') -and $st.Contains('y')) { $detail += "$($st['x']),$($st['y'])" }
                    if ($st.Contains('x1') -and $st.Contains('y1') -and $st.Contains('x2') -and $st.Contains('y2')) { $detail += "$($st['x1']),$($st['y1'])->$($st['x2']),$($st['y2'])" }
                } else {
                    if ($st.PSObject.Properties.Name -contains 'op') { $sop = [string]$st.op }
                    foreach ($k in @('name', 'text', 'chord', 'hwnd')) {
                        if (($st.PSObject.Properties.Name -contains $k) -and $null -ne $st.$k -and "$($st.$k)" -ne '') { $detail += "$k=$($st.$k)" }
                    }
                    if (($st.PSObject.Properties.Name -contains 'chords') -and $st.chords) { $detail += ('chords=' + (@($st.chords) -join ',')) }
                    if (($st.PSObject.Properties.Name -contains 'x') -and ($st.PSObject.Properties.Name -contains 'y')) { $detail += "$($st.x),$($st.y)" }
                    if (($st.PSObject.Properties.Name -contains 'x1') -and ($st.PSObject.Properties.Name -contains 'y1') -and ($st.PSObject.Properties.Name -contains 'x2') -and ($st.PSObject.Properties.Name -contains 'y2')) { $detail += "$($st.x1),$($st.y1)->$($st.x2),$($st.y2)" }
                }
                $seg = if ($detail.Count -gt 0) { "${sop}(" + ($detail -join ' ') + ')' } else { $sop }
                $parts += $seg
            }
            $s = (($parts -join '; ') -replace '[\r\n]+', ' ').Trim()
            if (-not $s) { $s = 'empty' }
            if ($s.Length -gt 400) { $s = $s.Substring(0, 400) }
            $target = $s
        }
        '/set' {
            $action = 'type'
            $s = [string]$Body.text
            if ($s.Length -gt 120) { $s = $s.Substring(0, 120) }
            $target = $s
        }
        '/keys' {
            $action = 'keys'
            $s = ''
            if ($Body.chord) { $s = [string]$Body.chord }
            elseif ($Body.chords) { $s = (@($Body.chords) -join ' ') }
            elseif ($Body.text) { $s = [string]$Body.text }
            if ($s.Length -gt 120) { $s = $s.Substring(0, 120) }
            $target = $s
        }
        '/activate' { $action = 'focus'; $target = "hwnd=$($Body.hwnd)" }
    }
    $rg = ''
    $cands = @()
    if ($env:BRIDGE_RISK_GATE_SCRIPT) { $cands += $env:BRIDGE_RISK_GATE_SCRIPT }
    $cands += (Join-Path $PSScriptRoot '..\risk-gate.ps1')
    foreach ($c in $cands) { if ($c -and (Test-Path -LiteralPath $c)) { $rg = (Resolve-Path -LiteralPath $c).Path; break } }
    if (-not $rg) { throw 'BRIDGE_RISK_GATE: risk-gate.ps1 not found (set BRIDGE_RISK_GATE=off to bypass)' }
    $allow = $Approved -or ("$env:BRIDGE_RISK_APPROVED" -eq '1')
    $ga = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $rg, '-Action', $action, '-Target', $target, '-Json')
    if ($allow) { $ga += '-OwnerApproved' }
    $raw = & powershell.exe @ga 2>&1
    $code = $LASTEXITCODE
    $res = $null
    try { $res = (($raw | Out-String) | ConvertFrom-Json) } catch {}
    if ($code -eq 0) { return }
    if ($code -eq 2 -and -not $allow) {
        $matched = @()
        if ($res -and $res.layer1_probe) {
            $matched = @($res.layer1_probe | Where-Object { (-not $_.negated) -and (@('block', 'confirm') -contains [string]$_.severity) })
        }
        if ($matched.Count -eq 0) { return }
    }
    $reason = if ($res -and $res.reason) { [string]$res.reason } else { ($raw | Out-String).Trim() }
    $lvl = if ($res -and $res.level) { [string]$res.level } else { 'block' }
    throw "BRIDGE_RISK_GATE ${lvl}: $reason (route=$Route action=$action target=$target). 放行: 加 -Approved 或设 `$env:BRIDGE_RISK_APPROVED='1'; 批量自动化可设 `$env:BRIDGE_RISK_GATE='off'"
}

function Test-BridgeInputGuard {
    # 读 state\input-guard.json：stopped(Esc×2) 一律拒绝写操作；最近用户输入仅在 BRIDGE_RESPECT_INPUT=1 时拒绝
    if ($env:BRIDGE_INPUT_GUARD -eq 'off') { return }
    $root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
    $sf = Join-Path $root 'state\input-guard.json'
    if (-not (Test-Path -LiteralPath $sf)) { return }
    $g = $null
    try { $g = Get-Content -LiteralPath $sf -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return }
    if (-not $g) { return }
    if ($g.stopped) { throw 'BRIDGE_INPUT_GUARD stopped: 用户已按 Esc×2 急停，写操作被拒绝（重置: input-guard.ps1 -ResetStop 或清 state\input-guard.json）' }
    if ($env:BRIDGE_RESPECT_INPUT -eq '1' -and $g.last_user_input_ms) {
        $age = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() - [int64]$g.last_user_input_ms
        if ($age -ge 0 -and $age -le 1500) { throw ("BRIDGE_INPUT_GUARD user-input: 用户输入打断（{0} ms 前），写操作被拒绝" -f $age) }
    }
}

function Invoke-Bridge {
    param(
        [Parameter(Mandatory=$true)][string]$Route,
        [hashtable]$Body = @{},
        [int]$TimeoutSec = 120,
        [switch]$Approved
    )
    Invoke-BridgeGate -Route $Route -Body $Body -Approved:$Approved
    if (@('/click','/set','/keys','/click_xy','/activate','/scroll','/drag_xy','/batch') -contains $Route.ToLowerInvariant()) { Test-BridgeInputGuard }
    $headers = @{ 'X-Bridge-Token' = $script:BridgeToken }
    $json = if ($Body -and $Body.Count -gt 0) { $Body | ConvertTo-Json -Depth 8 -Compress } else { '{}' }
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
    Invoke-RestMethod -Uri ($script:BridgeBase + $Route) -Method Post -Headers $headers `
        -ContentType 'application/json; charset=utf-8' -Body $bytes -TimeoutSec $TimeoutSec
}

function Invoke-BridgeHealth {
    $headers = @{ 'X-Bridge-Token' = $script:BridgeToken }
    Invoke-RestMethod -Uri ($script:BridgeBase + '/health') -Headers $headers -TimeoutSec 15
}

function Stop-Bridge {
    param([string]$Reason = 'api_stop', [int]$TimeoutSec = 10)
    $headers = @{ 'X-Bridge-Token' = $script:BridgeToken }
    $json = @{ reason = $Reason } | ConvertTo-Json -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
    Invoke-RestMethod -Uri ($script:BridgeBase + '/stop') -Method Post -Headers $headers `
        -ContentType 'application/json; charset=utf-8' -Body $bytes -TimeoutSec $TimeoutSec
}

function Get-BridgeState {
    param([int]$TimeoutSec = 10)
    $headers = @{ 'X-Bridge-Token' = $script:BridgeToken }
    Invoke-RestMethod -Uri ($script:BridgeBase + '/state') -Method Get -Headers $headers -TimeoutSec $TimeoutSec
}

function Get-BridgeEvents {
    param([int]$Since = 0, [int]$Limit = 100, [int]$TimeoutSec = 10)
    $headers = @{ 'X-Bridge-Token' = $script:BridgeToken }
    $uri = "{0}/events?since={1}&limit={2}" -f $script:BridgeBase, $Since, $Limit
    Invoke-RestMethod -Uri $uri -Method Get -Headers $headers -TimeoutSec $TimeoutSec
}

function Get-BridgeWindows {
    param([int]$Limit = 60, [bool]$OnlyTitled = $true)
    $r = (Invoke-Bridge '/windows' @{ only_titled = $OnlyTitled; limit = $Limit }).result
    if ($r -and $r.windows) { return @($r.windows) } else { return $r }
}

function Get-BridgeDump {
    param([int]$Hwnd = 0, [string]$Window = '', [string]$Find = '', [int]$MaxNodes = 120, [int]$MaxPerType = 12)
    $b = @{ hwnd = $Hwnd; max_nodes = $MaxNodes; max_per_type = $MaxPerType; json_out = $true }
    if ($Window) { $b.window = $Window }
    if ($Find) { $b.find = $Find }
    (Invoke-Bridge '/dump' $b).result
}

function Click-Bridge {
    param([int]$Hwnd = 0, [int]$Index = 0, [string]$Name = '', [bool]$Force = $false, [switch]$Approved)
    $b = @{ hwnd = $Hwnd; force = $Force }
    if ($Index) { $b.index = $Index }
    if ($Name) { $b.name = $Name }
    (Invoke-Bridge '/click' $b -Approved:$Approved).result
}

function Set-BridgeValue {
    param([int]$Hwnd = 0, [int]$Index = 0, [string]$Text = '', [bool]$Force = $false, [switch]$Approved)
    (Invoke-Bridge '/set' @{ hwnd = $Hwnd; index = $Index; text = $Text; force = $Force } -Approved:$Approved).result
}

function Get-BridgeShot {
    param([string]$OutFile = 'bridge-shot.png', [int]$Hwnd = 0)
    $r = (Invoke-Bridge '/shot' @{ hwnd = $Hwnd }).result
    $full = if ([System.IO.Path]::IsPathRooted($OutFile)) {
        [System.IO.Path]::GetFullPath($OutFile)
    } else {
        [System.IO.Path]::GetFullPath((Join-Path (Get-Location).ProviderPath $OutFile))
    }
    $parent = Split-Path -Path $full -Parent
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    [System.IO.File]::WriteAllBytes($full, [Convert]::FromBase64String($r.png_b64))
    Write-Output ("saved $full size=" + ($r.size -join 'x') + " ms=" + $r.ms)
    $full
}

function Get-BridgeGridShot {
    param(
        [int]$Hwnd = 0,
        [string]$Region = '',
        [switch]$PrintWindow,
        [string]$Desktop = 'auto',
        [int]$MaxWidth = 1280,
        [int]$GridStep = 100,
        [ValidateSet('jpeg', 'jpg', 'png')][string]$Format = 'jpeg',
        [int]$Quality = 78,
        [int]$LabelEvery = 200,
        [string]$OutFile = ''
    )
    $b = @{
        hwnd        = $Hwnd
        region      = $Region
        printwindow = [bool]$PrintWindow
        desktop     = $Desktop
        max_width   = $MaxWidth
        grid_step   = $GridStep
        format      = $Format
        quality     = $Quality
        label_every = $LabelEvery
    }
    $r = (Invoke-Bridge '/shot_grid' $b).result
    if ($OutFile -and $r -and $r.img_b64) {
        $full = if ([System.IO.Path]::IsPathRooted($OutFile)) {
            [System.IO.Path]::GetFullPath($OutFile)
        } else {
            [System.IO.Path]::GetFullPath((Join-Path (Get-Location) $OutFile))
        }
        $parent = Split-Path -Path $full -Parent
        if ($parent -and -not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Force -Path $parent | Out-Null
        }
        [System.IO.File]::WriteAllBytes($full, [Convert]::FromBase64String([string]$r.img_b64))
        $r | Add-Member -NotePropertyName out_file -NotePropertyValue $full -Force
    }
    $r
}

function Invoke-BridgeBatch {
    param(
        [Parameter(Mandatory=$true)][object[]]$Steps,
        [int]$ExpectFgHwnd = 0,
        [bool]$StopOnError = $true,
        [switch]$ReturnShotGrid,
        [hashtable]$ShotArgs = @{},
        [switch]$Approved,
        [int]$TimeoutSec = 120
    )
    $b = @{
        steps            = @($Steps)
        expect_fg_hwnd   = $ExpectFgHwnd
        stop_on_error    = $StopOnError
        return_shot_grid = [bool]$ReturnShotGrid
    }
    if ($ShotArgs -and $ShotArgs.Count -gt 0) { $b.shot_args = $ShotArgs }
    (Invoke-Bridge '/batch' $b -TimeoutSec $TimeoutSec -Approved:$Approved).result
}

function Activate-BridgeWindow {
    param([int]$Hwnd, [switch]$Approved)
    (Invoke-Bridge '/activate' @{ hwnd = $Hwnd } -Approved:$Approved).result
}

function Click-BridgeAt {
    param([int]$X, [int]$Y, [string]$Button = 'left', [switch]$Approved)
    (Invoke-Bridge '/click_xy' @{ x = $X; y = $Y; button = $Button } -Approved:$Approved).result
}

function Send-BridgeText {
    param([string]$Text, [switch]$Approved)
    (Invoke-Bridge '/keys' @{ text = $Text } -Approved:$Approved).result
}

function Send-BridgeChord {
    param([string]$Chord, [switch]$Approved)
    (Invoke-Bridge '/keys' @{ chord = $Chord } -Approved:$Approved).result
}

function Get-BridgeOcr {
    param([string]$Text = '', [int]$Hwnd = 0, [string]$Region = '')
    $b = @{}
    if ($Text) { $b.text = $Text }
    if ($Hwnd) { $b.hwnd = $Hwnd }
    if ($Region) { $b.region = $Region }
    if ($Text) { (Invoke-Bridge '/ocr_find' $b).result } else { (Invoke-Bridge '/ocr' $b).result }
}
# --- vision fallback (UIA/OCR-first; retired heavy grounding models cleaned) ---
# 注：旧重型视觉定位模型 (GUI-G1-3B-v1 / UGround-V1-2B / Qwen3-VL-8B-Instruct) 已清理；
# 非 UIA 目标推荐使用 8799 /shot_grid + /batch 快车道（Get-BridgeGridShot + Invoke-BridgeBatch）或 /ocr_find。
function Resolve-BridgeTarget {
    param(
        [Parameter(Mandatory = $true)][string]$Target,
        [string]$Label = '',
        [ValidateSet('fast', 'autonomous')][string]$Mode = 'fast',
        [int]$Hwnd = 0,
        [string]$Window = '',
        [string]$Region = '',
        [int]$Grid = 2,
        [switch]$SkipUia,
        [switch]$StrongVerify,
        [switch]$Strong4Bit,
        [string]$OutDir = '',
        [int]$TimeoutSec = 300
    )
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    # UIA 预检短路：先直接走桥 /windows+/dump 匹配；命中直接返回，不启动 Python/视觉（省 ~0.3-0.5s；无本地视觉模型时 UIA 目标也能解析）
    if (-not $SkipUia) {
        try {
            $wins = @(Get-BridgeWindows -Limit 80 -OnlyTitled $true)
            $win = $null
            if ($Hwnd) {
                $win = $wins | Where-Object { [int]$_.hwnd -eq [int]$Hwnd } | Select-Object -First 1
            } elseif ($Window) {
                $c = @($wins | Where-Object {
                    $r = @($_.rect); (-not $_.minimized) -and $r.Count -eq 4 -and [int]$r[2] -gt 120 -and [int]$r[3] -gt 80 -and ([string]$_.title -match $Window)
                } | Sort-Object { ([int]$_.rect[2] * [int]$_.rect[3]) } -Descending)
                if ($c.Count -gt 0) { $win = $c[0] }
            }
            if ($null -ne $win) {
                $d = Get-BridgeDump -Hwnd ([int]$win.hwnd) -MaxNodes 500 -MaxPerType 40
                $items = @()
                if ($d) {
                    if ($d.PSObject.Properties.Name -contains 'items' -and $d.items) { $items = @($d.items) }
                    elseif ($d.PSObject.Properties.Name -contains 'result' -and $d.result -and $d.result.PSObject.Properties.Name -contains 'items') { $items = @($d.result.items) }
                }
                $targets = @([string]$Target)
                if ($Label -and $Label -ne $Target) { $targets += [string]$Label }
                $best = $null; $bestScore = 0
                foreach ($t in $targets) {
                    $tn = (([string]$t) -replace '\s+', '').ToLower()
                    if (-not $tn) { continue }
                    foreach ($it in $items) {
                        $nm = [string]$it.n
                        if (-not $nm) { continue }
                        $nn = ($nm -replace '\s+', '').ToLower()
                        if (-not $nn) { continue }
                        $score = 0
                        if ($nn -eq $tn) { $score = 100 }
                        elseif ($nn.Contains($tn)) { $score = 80 + $tn.Length / [Math]::Max($nn.Length, 1) }
                        elseif ($tn.Contains($nn) -and $nn.Length -ge 2) { $score = 60 + $nn.Length / [Math]::Max($tn.Length, 1) }
                        if ($score -le 0) { continue }
                        $x = [double]$it.x; $y = [double]$it.y; $iw = [double]$it.w; $ih = [double]$it.h
                        if ($iw -le 0 -or $ih -le 0) { continue }
                        if ($score -gt $bestScore) {
                            $bestScore = $score
                            $best = [pscustomobject]@{ score = $score; name = $nm; type = [string]$it.t; index = [int]$it.i; screen_box = @($x, $y, ($x + $iw), ($y + $ih)) }
                        }
                    }
                    if ($best) { break }
                }
                if ($best) {
                    $cx = [int][Math]::Round(($best.screen_box[0] + $best.screen_box[2]) / 2)
                    $cy = [int][Math]::Round(($best.screen_box[1] + $best.screen_box[3]) / 2)
                    $sw.Stop()
                    $el = [pscustomobject]@{ score = $best.score; name = $best.name; type = $best.type; index = $best.index; screen_box = $best.screen_box }
                    return [pscustomobject]@{
                        ok = $true; target = $Target; mode = $Mode; method = 'uia'; localizer = 'uia'; verified_by = 'uia'; confidence = 'high'
                        point = @($cx, $cy); bbox = $best.screen_box; element = $el; crop = $null; verify_crop = $null
                        elapsed_ms = [int]$sw.ElapsedMilliseconds; attempts = @(@{ stage = 'uia_preflight'; items = $items.Count; match = $el })
                        window = [pscustomobject]@{ hwnd = [int]$win.hwnd; title = [string]$win.title; rect = $win.rect }
                    }
                }
            }
        } catch { }
    }
    $py = if ($env:SCREENOPS_PYTHON) { $env:SCREENOPS_PYTHON } else { 'python' }
    $script = Join-Path $PSScriptRoot '..\vision\vision-recognize.py'
    if (-not (Test-Path -LiteralPath $py) -or -not (Test-Path -LiteralPath $script)) {
        return [pscustomobject]@{
            ok = $false
            error = 'vision-recognize unavailable on this machine (optional local models not configured)'
            hint = '请改走 8799 /shot_grid + /batch 快车道（Get-BridgeGridShot + Invoke-BridgeBatch）或桥 /ocr_find'
        }
    }
    if (-not $OutDir) { $OutDir = Join-Path $env:TEMP ('bridge-resolve-' + [guid]::NewGuid().ToString('N').Substring(0, 6)) }
    if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Force -Path $OutDir | Out-Null }
    $out = Join-Path $OutDir 'resolve.json'
    Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue
    $a = @($script, '--target', $Target, '--mode', $Mode, '--out', $out, '--json')
    if ($Label) { $a += @('--label', $Label) }
    if ($Hwnd) { $a += @('--hwnd', [string]$Hwnd) }
    if ($Window) { $a += @('--window', $Window) }
    if ($Region) { $a += @('--region', $Region) }
    if ($Grid -and $Grid -ne 2) { $a += @('--grid', [string]$Grid) }
    if ($SkipUia) { $a += '--skip-uia' }
    if ($StrongVerify) { $a += '--strong-verify' }
    if ($Strong4Bit) { $a += '--strong-4bit' }
    $oldBase = $env:UIA_BRIDGE_BASE
    $env:UIA_BRIDGE_BASE = $script:BridgeBase
    $job = Start-Job -ScriptBlock {
        param($pyExe, $argList, $bridgeBase, $outFile)
        $env:UIA_BRIDGE_BASE = $bridgeBase
        $env:TQDM_DISABLE = '1'; $env:PYTHONIOENCODING = 'utf-8'
        & $pyExe @argList 2>$null | Out-Null
    } -ArgumentList $py, $a, $script:BridgeBase, $out
    try {
        $done = Wait-Job -Job $job -Timeout $TimeoutSec
        if (-not $done) { return [pscustomobject]@{ ok = $false; error = "vision-recognize timeout>${TimeoutSec}s" } }
        Receive-Job -Job $job -ErrorAction SilentlyContinue | Out-Null
    } finally {
        Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
        if ($null -ne $oldBase) { $env:UIA_BRIDGE_BASE = $oldBase } else { Remove-Item Env:UIA_BRIDGE_BASE -ErrorAction SilentlyContinue }
    }
    if (-not (Test-Path -LiteralPath $out)) { return [pscustomobject]@{ ok = $false; error = 'vision-recognize produced no output' } }
    $sw.Stop()
    try { $obj = ([System.IO.File]::ReadAllText($out, [System.Text.Encoding]::UTF8) | ConvertFrom-Json); $obj | Add-Member -NotePropertyName elapsed_ms -NotePropertyValue ([int]$sw.ElapsedMilliseconds) -Force; return $obj } catch { return [pscustomobject]@{ ok = $false; error = 'parse error: ' + $_.Exception.Message; elapsed_ms = [int]$sw.ElapsedMilliseconds } }
}

function Click-BridgeTarget {
    param(
        [Parameter(Mandatory = $true)][string]$Target,
        [string]$Label = '',
        [ValidateSet('fast', 'autonomous')][string]$Mode = 'fast',
        [int]$Hwnd = 0,
        [string]$Window = '',
        [string]$Region = '',
        [int]$Grid = 2,
        [switch]$SkipUia,
        [switch]$StrongVerify,
        [switch]$Strong4Bit,
        [switch]$Execute,
        [switch]$Approved,
        [switch]$Json
    )
    $swTotal = [System.Diagnostics.Stopwatch]::StartNew()
    $res = Resolve-BridgeTarget -Target $Target -Label $Label -Mode $Mode -Hwnd $Hwnd -Window $Window -Region $Region -Grid $Grid -SkipUia:$SkipUia -StrongVerify:$StrongVerify -Strong4Bit:$Strong4Bit
    if (-not $res.ok) {
        if ($Json) { return ([pscustomobject]@{ ok = $false; would_click = $false; clicked = $false; target = $Target; resolve = $res } | ConvertTo-Json -Depth 8) }
        $errDetail = if ($res.hint) { "$($res.error); $($res.hint)" } else { "$($res.error)" }
        throw "TARGET_NOT_FOUND: $Target ($errDetail)"
    }
    $x = [int]$res.point[0]; $y = [int]$res.point[1]
    $plan = [ordered]@{
        ok = $true; target = $Target; mode = $Mode; method = $res.method; localizer = $res.localizer; verified_by = $res.verified_by; confidence = $res.confidence
        point = @($x, $y); element = $res.element; crop = $res.crop; verify_crop = $res.verify_crop
        would_click = $true; clicked = $false; dry_run = (-not $Execute); resolve_ms = [int]$res.elapsed_ms
    }
    if (-not $Execute) {
        $swTotal.Stop(); $plan.elapsed_ms = [int]$swTotal.ElapsedMilliseconds
        if ($Json) { return ([pscustomobject]$plan | ConvertTo-Json -Depth 8) }
        return [pscustomobject]$plan
    }
    # risk-gate on the semantic target before any vision-fallback click
    if ("$env:BRIDGE_RISK_GATE" -ne 'off') {
        $rg = ''
        $rgCands = @()
        if ($env:BRIDGE_RISK_GATE_SCRIPT) { $rgCands += $env:BRIDGE_RISK_GATE_SCRIPT }
        $rgCands += (Join-Path $PSScriptRoot '..\risk-gate.ps1')
        foreach ($c in $rgCands) {
            if ($c -and (Test-Path -LiteralPath $c)) { $rg = (Resolve-Path -LiteralPath $c).Path; break }
        }
        if (-not $rg) { throw 'BRIDGE_RISK_GATE: risk-gate.ps1 not found (set BRIDGE_RISK_GATE=off to bypass)' }
        $allow = $Approved -or ("$env:BRIDGE_RISK_APPROVED" -eq '1')
        $ga = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $rg, '-Action', 'click', '-Target', $Target, '-Json')
        if ($allow) { $ga += '-OwnerApproved' }
        $raw = & powershell.exe @ga 2>&1
        $code = $LASTEXITCODE
        $rgRes = $null
        try { $rgRes = (($raw | Out-String) | ConvertFrom-Json) } catch {}
        $block = $false; $matched = @()
        if ($code -eq 0) { $block = $false }
        elseif ($code -eq 2 -and -not $allow) {
            if ($rgRes -and $rgRes.layer1_probe) { $matched = @($rgRes.layer1_probe | Where-Object { (-not $_.negated) -and (@('block', 'confirm') -contains [string]$_.severity) }) }
            $block = ($matched.Count -gt 0)
        } else { $block = $true }
        if ($block) {
            $lvl = if ($rgRes -and $rgRes.level) { [string]$rgRes.level } else { 'block' }
            $reason = if ($rgRes -and $rgRes.reason) { [string]$rgRes.reason } else { ($raw | Out-String).Trim() }
            throw "BRIDGE_RISK_GATE ${lvl}: $reason (vision-fallback click target=$Target verified_by=$($res.verified_by) point=$x,$y). 放行: 加 -Approved 或设 `$env:BRIDGE_RISK_APPROVED='1'"
            return
        }
    }
    if ($res.method -eq 'uia' -and $res.element -and $res.element.name) {
        $r = Click-Bridge -Hwnd ([int]$res.window.hwnd) -Name ([string]$res.element.name) -Approved:$Approved
    } else {
        $r = Click-BridgeAt -X $x -Y $y -Approved:$Approved
    }
    $plan.clicked = $true; $plan.dry_run = $false; $plan.click_result = $r; $swTotal.Stop(); $plan.elapsed_ms = [int]$swTotal.ElapsedMilliseconds
    if ($Json) { return ([pscustomobject]$plan | ConvertTo-Json -Depth 8) }
    return [pscustomobject]$plan
}