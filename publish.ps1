#Requires -Version 5.1
<#
.SYNOPSIS
    Publishes this folder to a GitHub repository using only the REST API (no git required).

.DESCRIPTION
    This machine may not have git installed, so the repo is created and every file
    uploaded through the GitHub Contents API. Handles both first publish and later
    updates: existing files are updated in place, new files are added.

    Token: pass -Token, or set $env:GH_TOKEN / $env:GITHUB_TOKEN.
    A classic PAT needs `repo` scope; a fine-grained token needs Contents: Read and write
    plus Administration: Read and write to create the repository.

.PARAMETER Token
    GitHub personal access token.

.PARAMETER Owner
    Account or org that owns the repo. Default: the token's own login.

.PARAMETER Repo
    Repository name. Default: screenops

.PARAMETER Description
    Repository description.

.PARAMETER Private
    Create as private.

.PARAMETER Branch
    Target branch. Default: main

.PARAMETER DryRun
    List what would be uploaded and exit.

.EXAMPLE
    .\publish.ps1 -Token $env:GH_TOKEN

.EXAMPLE
    $env:GH_TOKEN='ghp_...'; .\publish.ps1 -Private
#>
[CmdletBinding()]
param(
    [string]$Token,
    [string]$Owner,
    [string]$Repo = 'screenops',
    [string]$Description = 'Windows screen operations for PowerShell 5.1+: coordinate-grid capture, foreground-guarded atomic batch GUI, UIA control discovery, pointer/keyboard injection, built-in OCR. Zero dependencies.',
    [switch]$Private,
    [string]$Branch = 'main',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

if (-not $Token) { $Token = $env:GH_TOKEN; if (-not $Token) { $Token = $env:GITHUB_TOKEN } }
if (-not $Token) {
    throw "No token. Pass -Token, or set `$env:GH_TOKEN. Create one at https://github.com/settings/tokens (classic, 'repo' scope)."
}

$apiRoot = 'https://api.github.com'
$headers = @{
    Authorization          = "Bearer $Token"
    Accept                 = 'application/vnd.github+json'
    'X-GitHub-Api-Version' = '2022-11-28'
    'User-Agent'           = 'screenops-publish'
}

function Invoke-Gh {
    param([string]$Method, [string]$Uri, $Body)
    $params = @{ Method = $Method; Uri = $Uri; Headers = $headers; TimeoutSec = 60 }
    if ($null -ne $Body) {
        $json = if ($Body -is [string]) { $Body } else { $Body | ConvertTo-Json -Depth 8 -Compress }
        $params.Body = [System.Text.Encoding]::UTF8.GetBytes($json)
        $params.ContentType = 'application/json; charset=utf-8'
    }
    return Invoke-RestMethod @params
}

Write-Host "==> Verifying token" -ForegroundColor Cyan
$me = Invoke-Gh GET "$apiRoot/user"
if (-not $Owner) { $Owner = $me.login }
Write-Host "    authenticated as $($me.login) (owner: $Owner)" -ForegroundColor Green

# --- repository -------------------------------------------------------------
$repoUri = "$apiRoot/repos/$Owner/$Repo"
$repoExists = $true
try { $null = Invoke-Gh GET $repoUri } catch { $repoExists = $false }

if (-not $repoExists) {
    if ($DryRun) {
        Write-Host "==> Would create repository $Owner/$Repo" -ForegroundColor Yellow
    }
    else {
        Write-Host "==> Creating repository $Owner/$Repo" -ForegroundColor Cyan
        $created = Invoke-Gh POST "$apiRoot/user/repos" @{
            name        = $Repo
            description = $Description
            private     = [bool]$Private
            auto_init   = $false
            has_issues  = $true
            has_wiki    = $false
        }
        Write-Host "    $($created.html_url)" -ForegroundColor Green
        Start-Sleep -Seconds 2
    }
}
else {
    Write-Host "==> Repository exists: $repoUri" -ForegroundColor Green
}

# --- file list --------------------------------------------------------------
$root = $PSScriptRoot
$excludeDirs = @('.git', 'dist', 'node_modules', 'shots')
$excludeFiles = @('diag-doctor.txt', 'diag-windows.txt', 'diag-screen.png', 'diag-ps.txt')

$files = Get-ChildItem $root -Recurse -File | Where-Object {
    $rel = $_.FullName.Substring($root.Length).TrimStart('\')
    $parts = $rel -split '\\'
    $skip = $false
    foreach ($p in $parts[0..([Math]::Max(0, $parts.Count - 2))]) {
        if ($excludeDirs -contains $p) { $skip = $true }
    }
    if ($excludeFiles -contains $_.Name) { $skip = $true }
    if ($_.Name -like '*.zip') { $skip = $true }
    -not $skip
}

Write-Host "==> $($files.Count) files to publish" -ForegroundColor Cyan
foreach ($f in $files) {
    $rel = $f.FullName.Substring($root.Length).TrimStart('\') -replace '\\', '/'
    Write-Host "    $rel ($([math]::Round($f.Length/1KB,1)) KB)"
}
if ($DryRun) { Write-Host "Dry run: nothing uploaded." -ForegroundColor Yellow; return }

# --- upload -----------------------------------------------------------------
$ok = 0; $failed = @()
$i = 0
foreach ($f in $files) {
    $i++
    $rel = $f.FullName.Substring($root.Length).TrimStart('\') -replace '\\', '/'
    $uri = "$apiRoot/repos/$Owner/$Repo/contents/$rel"
    $sha = $null
    try {
        $existing = Invoke-Gh GET "$uri`?ref=$Branch"
        if ($existing -and $existing.sha) { $sha = $existing.sha }
    }
    catch { $sha = $null }

    $bytes = [System.IO.File]::ReadAllBytes($f.FullName)
    $b64 = [Convert]::ToBase64String($bytes)
    $body = @{
        message = if ($sha) { "update $rel" } else { "add $rel" }
        content = $b64
        branch  = $Branch
    }
    if ($sha) { $body.sha = $sha }

    try {
        $null = Invoke-Gh PUT $uri $body
        Write-Host ("    [{0}/{1}] {2}" -f $i, $files.Count, $rel) -ForegroundColor Green
        $ok++
    }
    catch {
        $msg = $_.Exception.Message
        Write-Host ("    [{0}/{1}] {2}  FAILED: {3}" -f $i, $files.Count, $rel, $msg) -ForegroundColor Red
        $failed += $rel
    }
    Start-Sleep -Milliseconds 150
}

Write-Host ""
Write-Host "Published $ok/$($files.Count) files to https://github.com/$Owner/$Repo" -ForegroundColor Green
if ($failed.Count -gt 0) {
    Write-Host "Failed: $($failed -join ', ')" -ForegroundColor Red
    exit 1
}
Write-Host ""
Write-Host "Install on a target machine with:" -ForegroundColor Cyan
Write-Host "  Invoke-WebRequest https://raw.githubusercontent.com/$Owner/$Repo/$Branch/get-screenops.ps1 -OutFile .\get-screenops.ps1; .\get-screenops.ps1 -AddToPath"
