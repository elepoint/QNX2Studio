# Deploy compiled QNX 8.0 binaries, official qpp binary, and catalog JSON files to QNX QEMU /tmp
# Portable transport: uses PuTTY (pscp/plink) for unattended deploy when installed, or falls back
# automatically to Windows built-in OpenSSH (scp/ssh with UserKnownHostsFile=NUL, zero host writes).
# Note: Default credentials (qnxuser/qnxuser) are strictly for the local QNX 8.0 Quick Start QEMU VM.
param(
    [string]$HostIp = "127.0.0.1",
    [int]$Port = 2222,
    [string]$User = "qnxuser",
    [string]$Password = "qnxuser",
    [string]$Catalog = "all",
    [string]$RemoteDir = "/tmp",
    [string]$HostKey = "",
    [switch]$UseOpenSsh
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$driveRoot = Split-Path -Qualifier $repoRoot

$qppBin = Join-Path $repoRoot ".qpp\qpp\nto\x86_64\o\qpp"
if (-not (Test-Path $qppBin)) {
    throw "Official QPP binary not found at $qppBin. Build .qpp first (see README.md -> Live QNX 8.0 quickstart)."
}

# Collect active project binaries that exist in qnx/build
$activeBins = @("safety_ctrl", "supervisor", "qpp_adaptor", "load_gen", "lab_input")
$filesToCopy = [System.Collections.Generic.List[string]]::new()
$filesToCopy.Add($qppBin)
$execNames = [System.Collections.Generic.List[string]]::new()
$execNames.Add("qpp")

foreach ($name in $activeBins) {
    $path = Join-Path $repoRoot ("qnx\build\" + $name)
    if (Test-Path $path) {
        $filesToCopy.Add($path)
        $execNames.Add($name)
    }
}

# Collect catalog JSON files
$catalogDir = Join-Path $repoRoot "qnx\catalogs"
if ($Catalog -eq "all") {
    $catalogFiles = Get-ChildItem -Path $catalogDir -Filter "*.json" -File
    if (-not $catalogFiles) {
        throw "No catalog JSON files found under $catalogDir"
    }
    foreach ($cf in $catalogFiles) {
        $filesToCopy.Add($cf.FullName)
    }
} else {
    $resolvedCatalog = if (Test-Path $Catalog) { (Resolve-Path $Catalog).Path } else { Join-Path $catalogDir $Catalog }
    if (-not (Test-Path $resolvedCatalog)) {
        throw "Catalog file not found: $Catalog"
    }
    $filesToCopy.Add($resolvedCatalog)
}

# Locate PuTTY (optional unattended transport) vs built-in OpenSSH fallback
$pscpCandidates = @(@(
    $(if ($env:PUTTY_DIR) { Join-Path $env:PUTTY_DIR "pscp.exe" }),
    (Join-Path $driveRoot "\PuTTY\pscp.exe"),
    "C:\Program Files\PuTTY\pscp.exe",
    $(try { (Get-Command pscp.exe -ErrorAction Stop).Source } catch { $null })
) | Where-Object { $_ -and (Test-Path $_) })

$plinkCandidates = @(@(
    $(if ($env:PUTTY_DIR) { Join-Path $env:PUTTY_DIR "plink.exe" }),
    (Join-Path $driveRoot "\PuTTY\plink.exe"),
    "C:\Program Files\PuTTY\plink.exe",
    $(try { (Get-Command plink.exe -ErrorAction Stop).Source } catch { $null })
) | Where-Object { $_ -and (Test-Path $_) })

$chmodTargets = ($execNames | ForEach-Object { "$RemoteDir/$_" }) -join " "
$remoteCmd = "chmod +x $chmodTargets && ls -lh $chmodTargets $RemoteDir/*.json"

if (-not $UseOpenSsh -and $pscpCandidates.Count -gt 0 -and $plinkCandidates.Count -gt 0) {
    $pscp = $pscpCandidates[0]
    $plink = $plinkCandidates[0]

    # Resolve host key for local QEMU loopback without modifying host Windows registry
    $hostKeyArgs = @()
    if ($HostKey) {
        $hostKeyArgs = @("-hostkey", $HostKey)
    } elseif ($HostIp -eq "127.0.0.1" -or $HostIp -eq "localhost") {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $probeErr = (& $plink -batch -P $Port -pw $Password "${User}@${HostIp}" "true" 2>&1 | Out-String)
        $probeCode = $LASTEXITCODE
        $ErrorActionPreference = $prevEap
        if ($probeCode -ne 0 -and $probeErr -match "(SHA256:[A-Za-z0-9+/=]+)") {
            $hostKeyArgs = @("-hostkey", $Matches[1])
            Write-Host "[deploy_qnx] Using local QEMU hostkey $($Matches[1])"
        }
    }

    Write-Host "[deploy_qnx] Copying $($filesToCopy.Count) file(s) via PuTTY pscp to ${User}@${HostIp}:${RemoteDir} (port $Port)..."
    & $pscp -batch @hostKeyArgs -P $Port -pw $Password @filesToCopy "${User}@${HostIp}:${RemoteDir}/"
    if ($LASTEXITCODE -ne 0) {
        throw "pscp failed with exit code $LASTEXITCODE. Ensure QNX QEMU is running on port $Port."
    }

    Write-Host "[deploy_qnx] Setting executable permissions on target..."
    & $plink -batch @hostKeyArgs -P $Port -pw $Password "${User}@${HostIp}" $remoteCmd
    if ($LASTEXITCODE -ne 0) {
        throw "plink chmod/verify failed with exit code $LASTEXITCODE"
    }
} else {
    $scp = try { (Get-Command scp.exe -ErrorAction Stop).Source } catch { $null }
    $ssh = try { (Get-Command ssh.exe -ErrorAction Stop).Source } catch { $null }
    if (-not $scp -or -not $ssh) {
        throw "Neither PuTTY (pscp/plink) nor built-in OpenSSH (scp/ssh) was found on this machine."
    }

    $sshOpts = @("-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=NUL", "-o", "LogLevel=ERROR")
    Write-Host "[deploy_qnx] Copying $($filesToCopy.Count) file(s) via built-in OpenSSH to ${User}@${HostIp}:${RemoteDir} (port $Port; password if prompted: $Password)..."
    & $scp @sshOpts -P $Port @filesToCopy "${User}@${HostIp}:${RemoteDir}/"
    if ($LASTEXITCODE -ne 0) {
        throw "scp failed with exit code $LASTEXITCODE. Ensure QNX QEMU is running on port $Port."
    }

    Write-Host "[deploy_qnx] Setting executable permissions on target (password if prompted: $Password)..."
    & $ssh @sshOpts -p $Port "${User}@${HostIp}" $remoteCmd
    if ($LASTEXITCODE -ne 0) {
        throw "ssh chmod/verify failed with exit code $LASTEXITCODE"
    }
}

Write-Host "[deploy_qnx] Deployment complete."
