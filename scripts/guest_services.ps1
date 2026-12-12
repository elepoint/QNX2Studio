# Start or stop the guest services over SSH (PuTTY plink). Local QNX 8.0 Quick Start VM only.
#   -Profile lab      : qpp (lab_conv1.json) + qpp_adaptor --mode observe, no safety_ctrl
#   -Profile control  : supervisor (robotic_workcell.json) + safety_ctrl + qpp_adaptor --mode control
#   -Profile stop     : stop every service above
# The VM image ships a passwordless sudo for its default user; the credentials are the
# documented defaults of the local VM and are never used for anything else.
param(
    [Parameter(Mandatory = $true)][ValidateSet("lab", "control", "stop")][string]$Profile,
    [string]$HostIp = "127.0.0.1",
    [int]$Port = 2222,
    [string]$User = "qnxuser",
    [string]$Password = "qnxuser"
)

$ErrorActionPreference = "Stop"
$plink = if ($env:PUTTY_DIR) { Join-Path $env:PUTTY_DIR "plink.exe" } else { "C:\Program Files\PuTTY\plink.exe" }
if (-not (Test-Path $plink)) { $plink = (Get-Command plink.exe -ErrorAction Stop).Source }

# Cache the loopback host key printed by a failed batch probe (no registry writes).
$ErrorActionPreference = "Continue"
$probe = (& $plink -batch -P $Port -pw $Password "${User}@${HostIp}" "true" 2>&1 | Out-String)
$ErrorActionPreference = "Stop"
$hostKey = @()
if ($probe -match "(SHA256:[A-Za-z0-9+/=]+)") { $hostKey = @("-hostkey", $Matches[1]) }

function Invoke-Guest([string]$Command) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $plink -batch @hostKey -P $Port -pw $Password "${User}@${HostIp}" $Command 2>&1
    $ErrorActionPreference = $prev
}

$stop = "sudo slay supervisor; sudo slay safety_ctrl; sudo slay qpp_adaptor; sudo slay load_gen; sleep 1; sudo slay -9 supervisor; sudo slay -9 qpp; sleep 1; true"
Invoke-Guest $stop | Out-Null

switch ($Profile) {
    "lab" {
        Invoke-Guest "sudo sh -c '/tmp/qpp -s -c /tmp/lab_conv1.json -m /dev/twin >/tmp/qpp.log 2>&1 </dev/null &'; sleep 2; sudo sh -c '/tmp/qpp_adaptor --mode observe >/tmp/qpp_adaptor.log 2>&1 </dev/null &'; sleep 1; true" | Out-Null
    }
    "control" {
        Invoke-Guest "sudo sh -c '/tmp/supervisor /tmp/robotic_workcell.json /dev/twin /tmp/qpp >/tmp/supervisor.log 2>&1 </dev/null &'; sleep 3; sudo sh -c '/tmp/safety_ctrl >/tmp/safety_ctrl.log 2>&1 </dev/null &'; sleep 1; sudo sh -c '/tmp/qpp_adaptor --mode control >/tmp/qpp_adaptor.log 2>&1 </dev/null &'; sleep 1; true" | Out-Null
    }
}
Invoke-Guest "pidin -F '%a %n %J' | grep -E 'qpp|safety_ctrl|supervisor|load_gen'; ls /dev/twin 2>&1"
