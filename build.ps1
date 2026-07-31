param(
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Venv = Join-Path $Root ".venv"
$Python = Join-Path $Venv "Scripts\python.exe"

if (-not (Test-Path $Python)) {
    py -3.13 -m venv $Venv
}

if (-not $SkipInstall) {
    & $Python -m pip install --upgrade pip
    & $Python -m pip install -r (Join-Path $Root "requirements-dev.txt")
    & $Python -m pip install -e $Root
}

$FfmpegCommand = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $FfmpegCommand) {
    throw "FFmpeg was not found on PATH."
}

& $Python -m pytest
if ($LASTEXITCODE -ne 0) {
    throw "Tests failed. Build stopped."
}

$Ffmpeg = $FfmpegCommand.Source
& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name BiliFetch `
    --paths (Join-Path $Root "src") `
    --add-binary "$Ffmpeg;." `
    (Join-Path $Root "run_bilifetch.py")

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

Write-Host "Build complete: $Root\dist\BiliFetch.exe"
