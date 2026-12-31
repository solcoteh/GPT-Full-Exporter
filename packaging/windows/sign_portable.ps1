#requires -Version 5.1
<#
Sign one or more PE files with an Authenticode certificate.

Default: uses/creates a local self-signed code-signing certificate
(CN=GPT-Full-Exporter Local Code Signing) in Cert:\CurrentUser\My, installs the
public certificate into CurrentUser\Root + TrustedPublisher for this Windows
profile, signs the files, and verifies Get-AuthenticodeSignature = Valid.

For public distribution on other machines, pass -CertSubject or -CertThumbprint
of a CA-issued code-signing certificate already installed in Cert:\CurrentUser\My
(or LocalMachine\My). A self-signed certificate only removes "Unknown publisher"
on machines that trust its public .cer file.

Usage:
  powershell -ExecutionPolicy Bypass -File packaging\windows\sign_portable.ps1 `
      -Files ".private\dist\gpt-full-exporter.exe", ".private\dist\gpt-full-exporter-gui.exe" `
      -PublicCertOut ".private\dist\GPTFullExporter-CodeSigning.cer"
#>
param(
    [Parameter(Mandatory=$true)][string[]]$Files,
    [string]$CertSubject = "CN=GPT-Full-Exporter Local Code Signing",
    [string]$CertThumbprint = "",
    [string]$PublicCertOut = "",
    [string]$TimestampServer = "http://timestamp.digicert.com",
    [switch]$NoTimestamp
)
$ErrorActionPreference = "Stop"
# Allow both array splatting (from build script) and single delimited string (when called via powershell -File).
$Files = @($Files | ForEach-Object { $_ -split '[;,]' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })

function Get-CodeSigningCert {
    param([string]$Thumbprint, [string]$Subject)
    if ($Thumbprint) {
        $c = Get-ChildItem Cert:\CurrentUser\My, Cert:\LocalMachine\My -ErrorAction SilentlyContinue | Where-Object { $_.Thumbprint -eq $Thumbprint } | Select-Object -First 1
        if (-not $c) { throw "Code-signing certificate with thumbprint $Thumbprint was not found" }
        return $c
    }
    $c = Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert -ErrorAction SilentlyContinue | Where-Object { $_.Subject -eq $Subject -and $_.HasPrivateKey } | Sort-Object NotAfter -Descending | Select-Object -First 1
    if ($c) { return $c }
    Write-Host "Creating local self-signed code-signing certificate: $Subject"
    $c = New-SelfSignedCertificate -Type CodeSigningCert -Subject $Subject -FriendlyName "GPT-Full-Exporter Local Code Signing" -CertStoreLocation Cert:\CurrentUser\My -KeyAlgorithm RSA -KeyLength 3072 -HashAlgorithm SHA256 -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddYears(3)
    return $c
}

$cert = Get-CodeSigningCert -Thumbprint $CertThumbprint -Subject $CertSubject
if (-not $cert.HasPrivateKey) { throw "Certificate $($cert.Thumbprint) has no private key in this profile" }
Write-Host "Using certificate: $($cert.Subject) | thumbprint $($cert.Thumbprint) | expires $($cert.NotAfter.ToString('yyyy-MM-dd'))"

# Export public certificate (never export the private key).
if ($PublicCertOut) {
    $dir = Split-Path -Parent $PublicCertOut
    if ($dir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    Export-Certificate -Cert $cert -FilePath $PublicCertOut -Type CERT -Force | Out-Null
    Write-Host "Public certificate exported: $PublicCertOut"
}

# Make the self-signed certificate trusted for this Windows user profile so Authenticode validates.
# (For a CA-issued cert already trusted, these imports are harmless/no-ops for the root store.)
$isSelfSigned = ($cert.Subject -eq $cert.Issuer)
if ($isSelfSigned) {
    $tmpCer = Join-Path $env:TEMP ("gfe-sign-" + [guid]::NewGuid().ToString("N") + ".cer")
    Export-Certificate -Cert $cert -FilePath $tmpCer -Type CERT -Force | Out-Null
    try {
        # certutil works silently in non-interactive sessions; ignore "already exists".
        & certutil.exe -user -addstore -f Root $tmpCer | Out-Null
        & certutil.exe -user -addstore -f TrustedPublisher $tmpCer | Out-Null
    } finally {
        Remove-Item -Force $tmpCer -ErrorAction SilentlyContinue
    }
}

$results = @()
foreach ($f in $Files) {
    if (-not (Test-Path $f)) { throw "File to sign not found: $f" }
    Write-Host "Signing: $f"
    $signed = $false
    if (-not $NoTimestamp) {
        try {
            $sig = Set-AuthenticodeSignature -FilePath $f -Certificate $cert -HashAlgorithm SHA256 -TimestampServer $TimestampServer -ErrorAction Stop
            $signed = $true
        } catch {
            Write-Warning "Timestamped signing failed ($($_.Exception.Message)); signing without timestamp."
        }
    }
    if (-not $signed) {
        $sig = Set-AuthenticodeSignature -FilePath $f -Certificate $cert -HashAlgorithm SHA256 -ErrorAction Stop
    }
    $check = Get-AuthenticodeSignature -FilePath $f
    $results += [pscustomobject]@{ File = $f; Status = [string]$check.Status; StatusMessage = $check.StatusMessage; Signer = $check.SignerCertificate.Subject; Thumbprint = $check.SignerCertificate.Thumbprint; Timestamp = ($null -ne $check.TimeStamperCertificate) }
}
$results | Format-Table -AutoSize | Out-String -Width 240 | Write-Host
$bad = $results | Where-Object { $_.Status -ne "Valid" }
if ($bad) {
    throw "Code-signing verification failed for: " + (($bad | ForEach-Object { $_.File + " (" + $_.Status + ": " + $_.StatusMessage + ")" }) -join "; ")
}
Write-Host "All files have a valid Authenticode signature (Status=Valid)."
