#Requires -Version 5.1
<#
.SYNOPSIS
    Downloads ScreenOps from GitHub and installs it for the current user.

.DESCRIPTION
    One-shot bootstrap for a machine that has nothing but Windows and PowerShell 5.1.
    Downloads the repository zip with Invoke-WebRequest, expands it, runs install.ps1,
    and leaves the checkout in place so uninstall.ps1 is available later.

.PARAMETER Owner
    GitHub account or org that hosts the repository. Default: 3090568928-hub

.PARAMETER Repo
    Repository name. Default: screenops

.PARAMETER Branch
    Branch or tag to download. Default: main

.PARAMETER Destination
    Where to unpack. Default: %USERPROFILE%\screenops

.PARAMETER AddToPath
    Pass -AddToPath through to install.ps1 (makes `screenops` available to cmd.exe).

.PARAMETER NoInstall
    Only download and unpack; do not run install.ps1.

.PARAMETER WithDsh
    Run setup.ps1 instead of install.ps1: also install the DSH desktop plugins
    (@momasiku/dsh-pilot, dsh-computer-use-win) and the agent skill, so a DSH
    agent on this machine can drive the desktop the same way.

.EXAMPLE
    Invoke-WebRequest https://raw.githubusercontent.com/3090568928-hub/screenops/main/get-screenops.ps1 -OutFile .\get-screenops.ps1; .\get-screenops.ps1 -AddToPath

.EXAMPLE
    .\get-screenops.ps1 -AddToPath

.EXAMPLE
    .\get-screenops.ps1 -WithDsh -AddToPath
#>
[CmdletBinding()]
param(
    [string]$Owner = '3090568928-hub',
    [string]$Repo = 'screenops',
    [string]$Branch = 'main',
    [string]$Destination,
    [switch]$AddToPath,
    [switch]$WithDsh,
    [switch]$NoInstall
)

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13

if (-not $Destination) { $Destination = Join-Path $env:USERPROFILE 'screenops' }

function Write-Step($t) { Write-Host "==> $t" -ForegroundColor Cyan }
function Write-Ok($t)   { Write-Host "    $t" -ForegroundColor Green }

$zipUrl = "https://github.com/$Owner/$Repo/archive/refs/heads/$Branch.zip"
$tmpZip = Join-Path ([System.IO.Path]::GetTempPath()) "$Repo-$([guid]::NewGuid().ToString('N')).zip"

Write-Step "Downloading $zipUrl"
try {
    Invoke-WebRequest -Uri $zipUrl -OutFile $tmpZip -UseBasicParsing -TimeoutSec 120
}
catch {
    throw "Download failed: $($_.Exception.Message)`nCheck that the machine can reach github.com (proxy / TUN) and that $Owner/$Repo exists."
}
$size = (Get-Item $tmpZip).Length
Write-Ok "downloaded $([math]::Round($size/1KB,1)) KB"

Write-Step "Unpacking to $Destination"
if (Test-Path $Destination) {
    $existing = Get-ChildItem $Destination -Force -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Host "    destination exists and is not empty; moving it aside" -ForegroundColor Yellow
        $backup = "$Destination.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
        Move-Item $Destination $backup -Force
        Write-Ok "previous copy at $backup"
    }
}
New-Item -ItemType Directory -Path $Destination -Force | Out-Null
$extract = Join-Path ([System.IO.Path]::GetTempPath()) "$Repo-extract-$([guid]::NewGuid().ToString('N'))"
Expand-Archive -Path $tmpZip -DestinationPath $extract -Force
$inner = Get-ChildItem $extract -Directory | Select-Object -First 1
if (-not $inner) { throw "Archive layout unexpected: no top-level folder" }
Copy-Item (Join-Path $inner.FullName '*') $Destination -Recurse -Force
Remove-Item $extract -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item $tmpZip -Force -ErrorAction SilentlyContinue
Write-Ok "unpacked to $Destination"

if (-not $NoInstall) {
    if ($WithDsh) {
        $setup = Join-Path $Destination 'setup.ps1'
        if (-not (Test-Path $setup)) { throw "setup.ps1 missing from the downloaded archive" }
        Write-Step "Running setup.ps1 (ScreenOps + DSH plugins + skill)"
        & $setup -AddToPath:$AddToPath
    }
    else {
        $installer = Join-Path $Destination 'install.ps1'
        if (-not (Test-Path $installer)) { throw "install.ps1 missing from the downloaded archive" }
        Write-Step "Running install.ps1"
        & $installer -AddToPath:$AddToPath
    }
}
else {
    Write-Step "Skipping install (-NoInstall)"
    Write-Host "    run: $Destination\install.ps1" -ForegroundColor DarkGray
}
