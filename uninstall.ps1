#Requires -Version 5.1
<#
.SYNOPSIS
    Removes ScreenOps from the current user account.

.DESCRIPTION
    Deletes the installed module and the %USERPROFILE%\.screenops shim folder,
    removes the screenops block from your PowerShell profile, and drops the
    .screenops entry from the user PATH. Your repository copy is untouched.

.EXAMPLE
    .\uninstall.ps1
#>
[CmdletBinding()]
param([switch]$KeepPath)

$ErrorActionPreference = 'Stop'

function Write-Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Write-Ok($text)   { Write-Host "    $text" -ForegroundColor Green }

$isCore = $PSVersionTable.PSEdition -eq 'Core'
$docs = [Environment]::GetFolderPath('MyDocuments')
$moduleRoot = if ($isCore) { Join-Path $docs 'PowerShell\Modules' } else { Join-Path $docs 'WindowsPowerShell\Modules' }
$moduleDir  = Join-Path $moduleRoot 'ScreenOps'
$shimDir    = Join-Path $env:USERPROFILE '.screenops'

Write-Step 'Removing module'
if (Test-Path $moduleDir) {
    Remove-Module ScreenOps -Force -ErrorAction SilentlyContinue
    Remove-Item $moduleDir -Recurse -Force
    Write-Ok $moduleDir
}
else {
    Write-Ok 'not installed'
}

Write-Step 'Removing command shim'
if (Test-Path $shimDir) {
    Remove-Item $shimDir -Recurse -Force
    Write-Ok $shimDir
}
else {
    Write-Ok 'not present'
}

Write-Step 'Cleaning PowerShell profile'
$profilePath = $PROFILE.CurrentUserAllHosts
if (-not $profilePath) { $profilePath = $PROFILE }
if (Test-Path $profilePath) {
    $marker  = '# >>> screenops >>>'
    $markerE = '# <<< screenops <<<'
    $current = Get-Content $profilePath -Raw
    if ($current -and $current.Contains($marker)) {
        $pattern = '(?s)' + [regex]::Escape($marker) + '.*?' + [regex]::Escape($markerE)
        $updated = [regex]::Replace($current, $pattern, '')
        $updated = $updated -replace "(\r?\n){3,}", "`r`n`r`n"
        Set-Content -Path $profilePath -Value $updated.Trim() -Encoding UTF8
        Write-Ok 'block removed'
    }
    else {
        Write-Ok 'no block found'
    }
}

if (-not $KeepPath) {
    Write-Step 'Cleaning user PATH'
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    if ($userPath) {
        $parts = $userPath -split ';' | Where-Object { $_ -and $_.Trim() -ne '' -and $_.TrimEnd('\') -ne $shimDir.TrimEnd('\') }
        if ($parts.Count -ne ($userPath -split ';').Count) {
            [Environment]::SetEnvironmentVariable('Path', ($parts -join ';'), 'User')
            Write-Ok 'entry removed'
        }
        else {
            Write-Ok 'not on PATH'
        }
    }
}

Write-Host ''
Write-Host 'ScreenOps removed. Open a new shell for PATH and profile changes to apply.' -ForegroundColor Green
