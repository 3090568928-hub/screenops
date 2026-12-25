#Requires -Version 5.1
<#
.SYNOPSIS
    One-shot setup for both screen-operation paths on a Windows machine.

.DESCRIPTION
    Installs, in this order and only what is missing:

      1. DSH desktop-automation plugins
           @momasiku/dsh-pilot        -> desktop_control, desktop_sequence,
                                         screen_view, read_image, the blue
                                         "DSH is operating your computer" overlay
           dsh-computer-use-win       -> the 26 wincu tools (UIA, OCR, browserTab)
         into a DSH profile (this is what makes an agent able to see and drive
         the desktop the way DSH itself does).

      2. ScreenOps                   -> standalone PowerShell module + `screenops`
         command that works with no DSH, no Node, no third-party runtime.

      3. The ScreenOps agent skill   -> copied into $DSH_HOME\skills so a DSH
         agent can load it as a skill.

    Everything lands inside the user profile. No administrator rights needed.
    Safe to re-run: installed pieces are detected and skipped.

.PARAMETER Profile
    DSH profile to install the plugins into. Default: desktop

.PARAMETER SkipDsh
    Do not touch DSH; install only ScreenOps.

.PARAMETER SkipScreenOps
    Do not install ScreenOps; only add the DSH plugins.

.PARAMETER NoSkill
    Do not copy the ScreenOps skill into the DSH skills folder.

.PARAMETER AddToPath
    Add %USERPROFILE%\.screenops to the user PATH (ScreenOps command for cmd.exe).

.PARAMETER DryRun
    Print what would be done and exit without changing anything.

.EXAMPLE
    .\setup.ps1

.EXAMPLE
    .\setup.ps1 -DryRun

.EXAMPLE
    .\setup.ps1 -Profile desktop -AddToPath
#>
[CmdletBinding()]
param(
    [string]$Profile = 'desktop',
    [switch]$SkipDsh,
    [switch]$SkipScreenOps,
    [switch]$NoSkill,
    [switch]$AddToPath,
    [switch]$DryRun
)

$ErrorActionPreference = 'Continue'
$script:steps = @()

function Write-Head($t) { Write-Host ""; Write-Host "=== $t ===" -ForegroundColor Cyan }
function Write-Ok($t)   { Write-Host "  [ok]   $t" -ForegroundColor Green }
function Write-Skip($t) { Write-Host "  [skip] $t" -ForegroundColor DarkGray }
function Write-Warn3($t){ Write-Host "  [warn] $t" -ForegroundColor Yellow }
function Write-Fail($t) { Write-Host "  [FAIL] $t" -ForegroundColor Red }

function Add-Step($name, $status, $detail) {
    $script:steps += [pscustomobject]@{ Step = $name; Status = $status; Detail = $detail }
}

$repoRoot = $PSScriptRoot
$dshHome = if ($env:DSH_HOME) { $env:DSH_HOME } else { Join-Path $env:USERPROFILE '.dsh' }
$profileDir = Join-Path $dshHome "profiles\$Profile"
$profileJson = Join-Path $profileDir 'package.json'

Write-Host "ScreenOps + DSH desktop plugins setup" -ForegroundColor White
Write-Host "repo: $repoRoot"
Write-Host "DSH home: $dshHome   profile: $Profile"
if ($DryRun) { Write-Host "MODE: dry run (nothing will be changed)" -ForegroundColor Yellow }

# ---------------------------------------------------------------------------
# 0. environment
# ---------------------------------------------------------------------------
Write-Head 'Environment'

$psv = $PSVersionTable.PSVersion
if ($psv.Major -lt 5) {
    Write-Fail "PowerShell $psv is too old; 5.1 or newer required."
    exit 1
}
Write-Ok "PowerShell $psv ($($PSVersionTable.PSEdition))"
Add-Step 'PowerShell' 'ok' "$psv"

$os = (Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue).Caption
Write-Ok "OS: $os"

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
Write-Ok ("Running as: " + $(if ($isAdmin) { 'administrator' } else { 'standard user' }))

# ---------------------------------------------------------------------------
# 1. DSH plugins
# ---------------------------------------------------------------------------
Write-Head "DSH desktop-automation plugins (profile: $Profile)"

$plugins = @(
    @{ Name = '@momasiku/dsh-pilot';       Provides = 'desktop_control / desktop_sequence / screen_view / overlay' }
    @{ Name = 'dsh-computer-use-win';      Provides = 'wincu: snapshot / find / invoke / ocr / batch / browserTab' }
)

$dshCmd = $null
foreach ($candidate in @(
        (Get-Command dsh -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source),
        (Join-Path $env:APPDATA 'npm\dsh.cmd'),
        (Join-Path $env:APPDATA 'npm\dsh.ps1'),
        (Join-Path $env:LOCALAPPDATA 'Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd')
    )) {
    if ($candidate -and (Test-Path $candidate)) { $dshCmd = $candidate; break }
}

if ($SkipDsh) {
    Write-Skip 'Skipped by -SkipDsh'
    Add-Step 'DSH plugins' 'skipped' '-SkipDsh'
}
elseif (-not $dshCmd) {
    Write-Warn3 'dsh command not found - DeepSeek Harness is not installed or not on PATH.'
    Write-Warn3 'Skipping the DSH plugin step. ScreenOps will still be installed.'
    Add-Step 'DSH plugins' 'skipped' 'dsh not found'
}
elseif (-not (Test-Path $profileJson)) {
    Write-Warn3 "DSH profile '$Profile' not found at $profileDir"
    $available = Get-ChildItem (Join-Path $dshHome 'profiles') -Directory -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Name
    if ($available) { Write-Warn3 ("Available profiles: " + ($available -join ', ')) }
    Write-Warn3 "Run DSH once with this profile, or pass -Profile <name>. Skipping DSH plugins."
    Add-Step 'DSH plugins' 'skipped' "profile '$Profile' missing"
}
else {
    Write-Ok "dsh: $dshCmd"
    $profileData = Get-Content $profileJson -Raw | ConvertFrom-Json
    $installed = @()
    if ($profileData.dependencies) {
        $installed = @($profileData.dependencies.PSObject.Properties.Name)
    }

    foreach ($p in $plugins) {
        $short = $p.Name
        $present = $installed -contains $short
        if ($present) {
            $ver = $profileData.dependencies.$short
            Write-Ok "$short already installed ($ver)"
            Add-Step $short 'ok' "already present ($ver)"
            continue
        }

        if ($DryRun) {
            Write-Host "  [plan] dsh plugin --profile $Profile add $short" -ForegroundColor Yellow
            Write-Host "         provides: $($p.Provides)" -ForegroundColor DarkGray
            Add-Step $short 'planned' $p.Provides
            continue
        }

        Write-Host "  installing $short ..." -ForegroundColor Cyan
        Write-Host "  (network: fetches from the npm registry)" -ForegroundColor DarkGray
        $log = & $dshCmd plugin --profile $Profile add $short 2>&1 | Out-String
        $log | Select-Object -Last 6 | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }

        # Re-read the profile to decide success, not the exit code.
        $after = $null
        try { $after = (Get-Content $profileJson -Raw | ConvertFrom-Json).dependencies.PSObject.Properties.Name } catch { }
        if ($after -and ($after -contains $short)) {
            $ver = (Get-Content $profileJson -Raw | ConvertFrom-Json).dependencies.$short
            Write-Ok "$short installed ($ver)"
            Add-Step $short 'ok' "installed ($ver)"
        }
        else {
            Write-Fail "$short could not be added - see output above"
            Add-Step $short 'failed' 'dependency not present after add'
        }
    }

    Write-Host ""
    Write-Host "  Restart DSH for newly added plugins to load." -ForegroundColor Yellow
}

# ---------------------------------------------------------------------------
# 2. ScreenOps
# ---------------------------------------------------------------------------
Write-Head 'ScreenOps (standalone, no DSH needed)'

$installer = Join-Path $repoRoot 'install.ps1'
if ($SkipScreenOps) {
    Write-Skip 'Skipped by -SkipScreenOps'
    Add-Step 'ScreenOps' 'skipped' '-SkipScreenOps'
}
elseif (-not (Test-Path $installer)) {
    Write-Fail "install.ps1 not found next to setup.ps1 ($repoRoot)"
    Add-Step 'ScreenOps' 'failed' 'install.ps1 missing'
}
elseif ($DryRun) {
    Write-Host "  [plan] $installer -NoProfile$(if ($AddToPath) { ' -AddToPath' })" -ForegroundColor Yellow
    Add-Step 'ScreenOps' 'planned' 'module + screenops command'
}
else {
    & $installer -NoProfile -Force -AddToPath:$AddToPath
    if ($LASTEXITCODE -eq 0 -or $null -eq $LASTEXITCODE) {
        Add-Step 'ScreenOps' 'ok' 'module + screenops command installed'
    }
    else {
        Add-Step 'ScreenOps' 'failed' "installer exit $LASTEXITCODE"
    }
}

# ---------------------------------------------------------------------------
# 3. Skill
# ---------------------------------------------------------------------------
Write-Head 'ScreenOps agent skill'

$skillSrc = Join-Path $repoRoot 'skills\screenops'
$skillDst = Join-Path $dshHome 'skills\screenops'

if ($NoSkill) {
    Write-Skip 'Skipped by -NoSkill'
    Add-Step 'skill' 'skipped' '-NoSkill'
}
elseif (-not (Test-Path $skillSrc)) {
    Write-Warn3 "skill source missing: $skillSrc"
    Add-Step 'skill' 'failed' 'source missing'
}
elseif (-not (Test-Path (Join-Path $dshHome 'skills'))) {
    Write-Skip "no $dshHome\skills folder (DSH skills not in use on this machine)"
    Add-Step 'skill' 'skipped' 'no skills folder'
}
elseif ($DryRun) {
    Write-Host "  [plan] copy $skillSrc -> $skillDst" -ForegroundColor Yellow
    Add-Step 'skill' 'planned' $skillDst
}
else {
    if (Test-Path $skillDst) { Remove-Item $skillDst -Recurse -Force }
    Copy-Item $skillSrc $skillDst -Recurse -Force
    Write-Ok "skill installed to $skillDst"
    Add-Step 'skill' 'ok' $skillDst
}

# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "================ SUMMARY ================" -ForegroundColor White
$script:steps | Format-Table -AutoSize | Out-Host

$failed = @($script:steps | Where-Object { $_.Status -eq 'failed' })
$ok     = @($script:steps | Where-Object { $_.Status -eq 'ok' })
$skip   = @($script:steps | Where-Object { $_.Status -eq 'skipped' })
$plan   = @($script:steps | Where-Object { $_.Status -eq 'planned' })

Write-Host ("ok: {0}   failed: {1}   skipped: {2}   planned: {3}" -f $ok.Count, $failed.Count, $skip.Count, $plan.Count)

if ($DryRun) {
    Write-Host ""
    Write-Host "Dry run complete. Re-run without -DryRun to apply." -ForegroundColor Yellow
    exit 0
}

Write-Host ""
if ($failed.Count -eq 0) {
    Write-Host "All requested pieces are in place." -ForegroundColor Green
}
else {
    Write-Host "$($failed.Count) step(s) failed - see the table above." -ForegroundColor Red
}

Write-Host ""
Write-Host "Next:" -ForegroundColor Cyan
if ($skip -notcontains ($script:steps | Where-Object { $_.Step -eq 'DSH plugins' })) {
    Write-Host "  1. Restart DeepSeek Harness so the newly added plugins load."
}
Write-Host "  2. In a new PowerShell window:"
Write-Host "       screenops doctor"
Write-Host "       screenops windows"
Write-Host "       screenops shot -o .\screen.png"
Write-Host "       screenops ocr -w `"Notepad`" -text"
Write-Host ""
Write-Host "Trouble? see docs\troubleshooting.md" -ForegroundColor DarkGray

if ($failed.Count -gt 0) { exit 1 }
