#requires -Version 5.1
<#
.SYNOPSIS
Assemble the self-contained Koma Windows payload (portable Python runtime + backend + built frontend).

.DESCRIPTION
Used by the GitHub Actions release workflow and runnable locally for testing.
The resulting folder is what packaging\Koma.iss packages into Koma-Setup-<version>.exe.
#>
[CmdletBinding()]
param(
    [string]$Version = "0.1.0",
    [string]$OutputDir = "",
    [string]$PythonArchive = "",
    [string]$PythonUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-x86_64-pc-windows-msvc-install_only.tar.gz",
    [switch]$SkipFrontend
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

if (-not $OutputDir) {
    $OutputDir = Join-Path $Root "build\payload"
}
$OutputDir = [System.IO.Path]::GetFullPath($OutputDir)

if (-not $PythonArchive) {
    $downloadDir = Join-Path $Root "build\downloads"
    $PythonArchive = Join-Path $downloadDir "cpython-3.12.16-20261215-win64.tar.gz"
}
$PythonArchive = [System.IO.Path]::GetFullPath($PythonArchive)

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $false)][string[]]$Arguments = @()
    )
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed (exit $LASTEXITCODE): $FilePath $($Arguments -join ' ')"
    }
}

Write-Host "[Koma] Building payload $Version -> $OutputDir"

# 1) Frontend production bundle
$distIndex = Join-Path $Root "frontend\dist\index.html"
if (-not $SkipFrontend) {
    Write-Host "[Koma] Building frontend..."
    $npm = Get-Command "npm.cmd" -ErrorAction SilentlyContinue
    if (-not $npm) { $npm = Get-Command "npm" -ErrorAction Stop }
    Push-Location (Join-Path $Root "frontend")
    try {
        Invoke-Native -FilePath $npm.Source -Arguments @("run", "build")
    } finally {
        Pop-Location
    }
}
if (-not (Test-Path -LiteralPath $distIndex)) {
    throw "frontend\dist\index.html not found. Run 'npm run build' in frontend or omit -SkipFrontend."
}

# 2) Clean output and lay out runtime/python from python-build-standalone
if (Test-Path -LiteralPath $OutputDir) {
    Remove-Item -LiteralPath $OutputDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
$runtimeDir = Join-Path $OutputDir "runtime"
New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null

$archiveParent = Split-Path -Parent $PythonArchive
if ($archiveParent) {
    New-Item -ItemType Directory -Force -Path $archiveParent | Out-Null
}
if (-not (Test-Path -LiteralPath $PythonArchive) -or (Get-Item -LiteralPath $PythonArchive).Length -lt 10MB) {
    Write-Host "[Koma] Downloading portable CPython..."
    Invoke-Native -FilePath "curl.exe" -Arguments @(
        "-L", "--fail", "--retry", "3", "--retry-delay", "5",
        "-o", $PythonArchive, $PythonUrl
    )
}

Write-Host "[Koma] Extracting portable CPython..."
Invoke-Native -FilePath "tar.exe" -Arguments @("-xzf", $PythonArchive, "-C", $runtimeDir)

$runtimePython = Join-Path $runtimeDir "python\python.exe"
if (-not (Test-Path -LiteralPath $runtimePython)) {
    throw "Portable Python extraction failed: $runtimePython not found"
}

# 3) Install backend dependencies into the portable runtime
Write-Host "[Koma] Installing backend dependencies into portable runtime..."
$env:PYTHONNOUSERSITE = "1"
& $runtimePython -m pip install --no-cache-dir --disable-pip-version-check --no-warn-script-location -r (Join-Path $Root "backend\requirements.txt")
if ($LASTEXITCODE -ne 0) {
    throw "pip install failed with exit code $LASTEXITCODE"
}
# pip writes bytecode; drop it to keep installer lean (the app works fine from source on first run).
Get-ChildItem -LiteralPath $OutputDir -Recurse -Force -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# 4) Copy application files
# NOTE: .env, backend\.data and media\ are per-machine user config/data and must NEVER be
# copied into the payload — overwrite installs rely on them being absent to preserve settings.
Write-Host "[Koma] Copying application files..."
Copy-Item -LiteralPath (Join-Path $Root "desktop_app.py") -Destination $OutputDir
foreach ($extra in @("echo.ico", "koma.ico", "LICENSE", ".env.example")) {
    $src = Join-Path $Root $extra
    if (Test-Path -LiteralPath $src) {
        Copy-Item -LiteralPath $src -Destination $OutputDir
    }
}

New-Item -ItemType Directory -Force -Path (Join-Path $OutputDir "backend") | Out-Null
Copy-Item -LiteralPath (Join-Path $Root "backend\app") -Destination (Join-Path $OutputDir "backend\app") -Recurse

New-Item -ItemType Directory -Force -Path (Join-Path $OutputDir "frontend") | Out-Null
Copy-Item -LiteralPath (Join-Path $Root "frontend\dist") -Destination (Join-Path $OutputDir "frontend\dist") -Recurse

Copy-Item -LiteralPath (Join-Path $Root "packaging\seed") -Destination (Join-Path $OutputDir "seed") -Recurse
New-Item -ItemType Directory -Force -Path (Join-Path $OutputDir "packaging") | Out-Null
Copy-Item -LiteralPath (Join-Path $Root "packaging\fix_entrypoints.py") -Destination (Join-Path $OutputDir "packaging\fix_entrypoints.py")

# 5) Prune standard-library test suites (never imported by the app) to slim the installer.
$stdlibTest = Join-Path $runtimeDir "python\Lib\test"
if (Test-Path -LiteralPath $stdlibTest) {
    Remove-Item -LiteralPath $stdlibTest -Recurse -Force
}

# Sanity checks
$required = @(
    (Join-Path $OutputDir "desktop_app.py"),
    (Join-Path $OutputDir "backend\app\main.py"),
    (Join-Path $OutputDir "frontend\dist\index.html"),
    (Join-Path $OutputDir "seed\grammar\index.json"),
    (Join-Path $OutputDir "packaging\fix_entrypoints.py"),
    $runtimePython
)
foreach ($file in $required) {
    if (-not (Test-Path -LiteralPath $file)) {
        throw "Payload sanity check failed, missing: $file"
    }
}

$total = (Get-ChildItem -LiteralPath $OutputDir -Recurse -Force -File | Measure-Object Length -Sum).Sum
Write-Host ("[Koma] Payload ready: {0} ({1:N0} MB)" -f $OutputDir, ($total / 1MB))
