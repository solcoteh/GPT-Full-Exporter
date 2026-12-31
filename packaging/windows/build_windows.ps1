#requires -Version 5.1
<#
Build standalone Windows executables + portable ZIP and Authenticode-sign the EXEs.

Usage (from repository root):
  powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1 -Version 0.4.0

Outputs under .private\dist\:
  gpt-full-exporter.exe          standalone CLI (console)
  gpt-full-exporter-gui.exe      standalone modern GUI (windowed)
  GPT-Full-Exporter-portable.zip portable bundle (both EXEs + README.txt)
  GPTFullExporter-CodeSigning.cer public certificate for the local self-signed signature

By default the two EXEs are signed with a local self-signed Authenticode certificate
trusted in the current Windows user profile (Status=Valid on this machine). For public
distribution on other machines, pass -CertSubject/-CertThumbprint of a CA-issued
code-signing certificate installed in the certificate store.

An Inno Setup installer script (installer.iss) is kept for a later phase; this build
intentionally produces only the portable bundle.
#>
param(
    [string]$Version = "0.4.0",
    [string]$CertSubject = "CN=GPT-Full-Exporter Local Code Signing",
    [string]$CertThumbprint = "",
    [switch]$SkipSign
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

if (-not $SkipSign) {
    Write-Host "[4/4] Signing executables with Authenticode..."
    $signScript = Join-Path $PSScriptRoot "sign_portable.ps1"
    $signParams = @{
        Files = @((Join-Path $distRoot "gpt-full-exporter.exe"), (Join-Path $distRoot "gpt-full-exporter-gui.exe"))
        PublicCertOut = (Join-Path $distRoot "GPTFullExporter-CodeSigning.cer")
        CertSubject = $CertSubject
    }
    if ($CertThumbprint) { $signParams["CertThumbprint"] = $CertThumbprint }
    & $signScript @signParams
    if ($LASTEXITCODE -ne 0) { throw "Code signing failed" }
} else {
    Write-Host "[4/4] Code signing skipped (-SkipSign)."
}

# Portable ZIP
$portableDir = Join-Path $distRoot "GPT-Full-Exporter-portable"
if (Test-Path $portableDir) { Remove-Item -Recurse -Force $portableDir }
New-Item -ItemType Directory -Force -Path $portableDir | Out-Null
Copy-Item (Join-Path $distRoot "gpt-full-exporter.exe") $portableDir
Copy-Item (Join-Path $distRoot "gpt-full-exporter-gui.exe") $portableDir
if (Test-Path (Join-Path $distRoot "GPTFullExporter-CodeSigning.cer")) {
    Copy-Item (Join-Path $distRoot "GPTFullExporter-CodeSigning.cer") $portableDir
}
@"
GPT-Full-Exporter $Version - Portable Windows bundle
===================================================
- gpt-full-exporter.exe      : command-line exporter (scan, export, batch, resume, verify)
- gpt-full-exporter-gui.exe  : modern desktop GUI (English, dark theme)
- GPTFullExporter-CodeSigning.cer : public certificate of the local self-signed signature

Quick start (PowerShell):
  .\gpt-full-exporter.exe --help
  .\gpt-full-exporter.exe export "https://chatgpt.com/share/<id>" --output .\exports --formats json,md,html,txt,zip,pdf
  .\gpt-full-exporter-gui.exe

Code signing:
- Both EXEs carry an Authenticode signature from "GPT-Full-Exporter Local Code Signing".
- This build uses a local self-signed certificate (valid Status=Valid only on machines
  that trust GPTFullExporter-CodeSigning.cer). To trust it on another Windows machine:
    certutil -user -addstore Root GPTFullExporter-CodeSigning.cer
    certutil -user -addstore TrustedPublisher GPTFullExporter-CodeSigning.cer
- For universal trust without importing a certificate, rebuild with a CA-issued
  code-signing certificate: packaging\windows\build_windows.ps1 -CertThumbprint <thumbprint>.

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
Write-Host "Done. Outputs in $distRoot"
