#requires -Version 5.1
<#
Build standalone Windows executables and (when Inno Setup is installed) an installer.

Usage (from repository root):
  powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1

Outputs under .private\dist\:
  gpt-full-exporter.exe          standalone CLI (console)
  gpt-full-exporter-gui.exe      standalone modern GUI (windowed)
  GPT-Full-Exporter-portable.zip portable bundle of both executables + README
  GPT-Full-Exporter-Setup-<version>.exe   only if ISCC.exe (Inno Setup) is available

The build is intentionally kept out of Git via .gitignore (.private/, dist/, build/).
#>
param(
    [string]$Version = "0.3.0",
    [switch]$SkipInstaller
)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $repo
$distRoot = Join-Path $repo ".private\dist"
$buildRoot = Join-Path $repo ".private\build"
New-Item -ItemType Directory -Force -Path $distRoot, $buildRoot | Out-Null

Write-Host "[1/4] Installing build dependencies (PyInstaller, CustomTkinter, pypdf, py7zr, PySocks)..."
python -m pip install --disable-pip-version-check --quiet pyinstaller customtkinter pypdf py7zr PySocks

$common = @(
    "--noconfirm", "--clean", "--onefile",
    "--paths", (Join-Path $repo "src"),
    "--collect-all", "customtkinter",
    "--hidden-import", "socks",
    "--hidden-import", "pypdf",
    "--hidden-import", "py7zr",
    "--exclude-module", "playwright",
    "--exclude-module", "faster_whisper",
    "--exclude-module", "ctranslate2",
    "--exclude-module", "numpy",
    "--exclude-module", "av",
    "--exclude-module", "onnxruntime",
    "--exclude-module", "tokenizers",
    "--exclude-module", "fitz",
    "--exclude-module", "pymupdf",
    "--distpath", $distRoot,
    "--workpath", (Join-Path $buildRoot "work"),
    "--specpath", (Join-Path $buildRoot "spec")
)

Write-Host "[2/4] Building standalone CLI executable..."
python -m PyInstaller @common --name "gpt-full-exporter" (Join-Path $PSScriptRoot "cli_entry.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller CLI build failed" }

Write-Host "[3/4] Building standalone GUI executable..."
python -m PyInstaller @common --windowed --name "gpt-full-exporter-gui" (Join-Path $PSScriptRoot "gui_entry.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller GUI build failed" }

# Portable ZIP
$portableDir = Join-Path $distRoot "GPT-Full-Exporter-portable"
if (Test-Path $portableDir) { Remove-Item -Recurse -Force $portableDir }
New-Item -ItemType Directory -Force -Path $portableDir | Out-Null
Copy-Item (Join-Path $distRoot "gpt-full-exporter.exe") $portableDir
Copy-Item (Join-Path $distRoot "gpt-full-exporter-gui.exe") $portableDir
@"
GPT-Full-Exporter $Version - Portable Windows bundle
===================================================
- gpt-full-exporter.exe      : command-line exporter (scan, export, batch, resume, verify)
- gpt-full-exporter-gui.exe  : modern desktop GUI (English, dark theme)

Quick start (PowerShell):
  .\gpt-full-exporter.exe --help
  .\gpt-full-exporter.exe export "https://chatgpt.com/share/<id>" --output .\exports --formats json,md,html,txt,zip,pdf
  .\gpt-full-exporter-gui.exe

Notes:
- Bundled core: requests, PySocks, pypdf, py7zr, customtkinter. Optional Playwright/PDF
  and faster-whisper transcription are not bundled in this lightweight portable build;
  for those features install the Python package with extras: pip install -e ".[all]".
- OCR uses a local Tesseract executable if installed; RAR uses local UnRAR if installed.
- Only SOCKS5 proxy is supported (IP:PORT).
- Local-first: no telemetry, no cloud uploads. License: Free to use.
"@ | Set-Content -Encoding UTF8 (Join-Path $portableDir "README.txt")
$zipPath = Join-Path $distRoot "GPT-Full-Exporter-portable.zip"
if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
Compress-Archive -Path (Join-Path $portableDir "*") -DestinationPath $zipPath
Write-Host "Portable bundle: $zipPath"

$iscc = $null
foreach ($cand in @("iscc", "ISCC.exe", "C:\Program Files (x86)\Inno Setup 6\ISCC.exe", "C:\Program Files\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe")) {
    $c = Get-Command $cand -ErrorAction SilentlyContinue
    if ($c) { $iscc = $c.Source; break }
    if (Test-Path $cand) { $iscc = $cand; break }
}
if (-not $SkipInstaller -and $iscc) {
    Write-Host "[4/4] Compiling Inno Setup installer with $iscc ..."
    $iss = Join-Path $PSScriptRoot "installer.iss"
    & $iscc "/DMyAppVersion=$Version" "/DMyDistDir=$distRoot" "/DMyOutputDir=$distRoot" $iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup compile failed" }
    Write-Host "Installer written under $distRoot"
} else {
    Write-Host "[4/4] Inno Setup (ISCC.exe) not found or skipped; installer not compiled. Portable ZIP is ready."
}
Write-Host "Done. Outputs in $distRoot"
