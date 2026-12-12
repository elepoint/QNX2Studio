# Launch QNX 8.0 Quick Start QEMU VM (Windows-native, portable path discovery)
# Port forwards: 127.0.0.1:2222 -> QNX:22 (SSH), 127.0.0.1:1502 -> QNX:1502 (qpp_adaptor HTTP/JSON)
param(
    [string]$Ram = "1G",
    [int]$Cpus = 2,
    [switch]$Background
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$driveRoot = Split-Path -Qualifier $repoRoot

$qemuCandidates = @(@(
    $env:QEMU_BIN,
    (Join-Path $driveRoot "\qemu\qemu-system-x86_64.exe"),
    $(try { (Get-Command qemu-system-x86_64.exe -ErrorAction Stop).Source } catch { $null }),
    "C:\Program Files\qemu\qemu-system-x86_64.exe"
) | Where-Object { $_ -and (Test-Path $_) })

if (-not $qemuCandidates -or $qemuCandidates.Count -eq 0) {
    throw "qemu-system-x86_64.exe not found. Install QEMU, add it to PATH, or set QEMU_BIN (run scripts\phase0_check.ps1)."
}
$qemuExe = $qemuCandidates[0]

$outDirPath = Join-Path $repoRoot ".qemu\qemu\output"
if (-not (Test-Path $outDirPath)) {
    throw "QNX 8.0 QEMU image directory not found at $outDirPath. Unpack com.qnx.qnx800.quickstart.qemu into .qemu\ first."
}
$outDir = (Resolve-Path $outDirPath).Path
$raw  = Join-Path $outDir "disk-qemu"
$vmdk = Join-Path $outDir "disk-qemu.vmdk"
$ifs  = Join-Path $outDir "ifs.bin"
$log  = Join-Path $outDir "qemu-serial.log"
# Prefer the raw flat disk over monolithicFlat VMDK so QEMU never overflows the 512-byte VMDK CID descriptor.
$diskDrive = if (Test-Path $raw) {
    "file=$raw,format=raw,if=ide,id=drv0"
} elseif (Test-Path $vmdk) {
    "file=$vmdk,if=ide,id=drv0"
} else {
    throw "Missing disk-qemu or disk-qemu.vmdk under $outDir."
}
if (-not (Test-Path $ifs)) {
    throw "Missing ifs.bin under $outDir."
}

$argsList = @(
    "-smp", "$Cpus",
    "-cpu", "max",
    "-m", $Ram,
    "-drive", $diskDrive,
    "-kernel", $ifs,
    "-netdev", "user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22,hostfwd=tcp:127.0.0.1:1502-:1502",
    "-device", "virtio-net-pci,netdev=net0,mac=52:54:00:cf:bf:ed",
    "-nographic"
)

function Test-SshBanner {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        if (-not $client.ConnectAsync("127.0.0.1", 2222).Wait(500)) { return $false }
        $stream = $client.GetStream()
        $stream.ReadTimeout = 500
        $buf = New-Object byte[] 4
        $read = $stream.Read($buf, 0, 4)
        return ($read -eq 4 -and [System.Text.Encoding]::ASCII.GetString($buf) -eq "SSH-")
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

if ($Background) {
    if (Test-SshBanner) {
        Write-Host "QNX 8.0 QEMU already running (SSH 127.0.0.1:2222)."
        exit 0
    }
    $argsList += @("-serial", "file:$log", "-monitor", "none")
    $quotedArgs = $argsList | ForEach-Object { if ($_ -match "\s") { '"' + $_ + '"' } else { $_ } }
    Write-Host "Starting QNX 8.0 QEMU in background ($Ram RAM, $Cpus vCPU) via $qemuExe..."
    $proc = Start-Process -FilePath $qemuExe -ArgumentList $quotedArgs -WindowStyle Hidden -PassThru
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.Elapsed.TotalSeconds -lt 60) {
        if ($proc.HasExited) {
            throw "QEMU exited early (code $($proc.ExitCode)). Check $log"
        }
        if (Test-SshBanner) {
            $elapsed = [math]::Round($sw.Elapsed.TotalSeconds, 1)
            Write-Host "QNX 8.0 QEMU ready (PID $($proc.Id), SSH 127.0.0.1:2222, boot ${elapsed}s)."
            exit 0
        }
        Start-Sleep -Milliseconds 500
    }
    if (-not $proc.HasExited) {
        # SSH never became reachable within 60s, so guest sync is unavailable; terminate the timed-out VM.
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }
    throw "QNX 8.0 QEMU SSH (127.0.0.1:2222) did not become ready within 60s. Check $log"
} else {
    $argsList += @("-serial", "mon:stdio")
    Write-Host "Starting QNX 8.0 QEMU ($Ram RAM, $Cpus vCPU) via $qemuExe..."
    & $qemuExe @argsList
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}
