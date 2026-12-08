# Stop MN2 Limb Daemon head controller
# Usage: .\mn2_limb_daemon\scripts\stop.ps1

$ErrorActionPreference = "Stop"
$DaemonRoot = Split-Path -Parent $PSScriptRoot
$pidFile = Join-Path $DaemonRoot "head.pid"
$port = 8765
$configPath = Join-Path $DaemonRoot "config.json"
if (Test-Path $configPath) {
    $port = (Get-Content $configPath -Raw | ConvertFrom-Json).bind_port
}

try {
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/api/stop" -ContentType "application/json" -Body "{}" | Out-Null
    Write-Host "Stop requested via http://127.0.0.1:$port/api/stop"
} catch {
    Write-Host "HTTP stop failed (daemon may already be down): $($_.Exception.Message)"
}

if (Test-Path $pidFile) {
    $procId = Get-Content $pidFile -ErrorAction SilentlyContinue
    if ($procId) {
        try {
            Stop-Process -Id ([int]$procId) -Force -ErrorAction SilentlyContinue
            Write-Host "Killed PID $procId"
        } catch {}
    }
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
}
