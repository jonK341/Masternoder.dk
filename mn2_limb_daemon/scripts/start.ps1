# Start MN2 Limb Daemon head controller on 127.0.0.1
# Usage (from repo root or this folder):
#   .\mn2_limb_daemon\scripts\start.ps1
#   .\mn2_limb_daemon\scripts\start.ps1 -Port 8765

param(
    [int]$Port = 0,
    [string]$Python = "",
    [switch]$Background
)

$ErrorActionPreference = "Stop"
$DaemonRoot = Split-Path -Parent $PSScriptRoot
$RepoRoot = Split-Path -Parent $DaemonRoot

if (-not $Python) {
    $VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $VenvPy) {
        $Python = $VenvPy
    } else {
        $Python = "python"
    }
}

$ConfigPath = Join-Path $DaemonRoot "config.json"
if (-not (Test-Path $ConfigPath)) {
    & $Python -m mn2_limb_daemon --write-example-config --config $ConfigPath
}

if ($Port -gt 0) {
    $cfg = Get-Content $ConfigPath -Raw | ConvertFrom-Json
    $cfg.bind_port = $Port
    $cfg | ConvertTo-Json -Depth 8 | Set-Content -Path $ConfigPath -Encoding UTF8
}

Write-Host "Starting MN2 Limb Daemon head..."
Write-Host "  Python: $Python"
Write-Host "  Config: $ConfigPath"
Write-Host "  UI:     http://127.0.0.1:$((Get-Content $ConfigPath -Raw | ConvertFrom-Json).bind_port)/"

$env:PYTHONPATH = $RepoRoot
$argList = @("-m", "mn2_limb_daemon", "--config", $ConfigPath)

if ($Background) {
    $logDir = Join-Path $DaemonRoot "logs"
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $outLog = Join-Path $logDir "head.out.log"
    $errLog = Join-Path $logDir "head.err.log"
    $proc = Start-Process -FilePath $Python -ArgumentList $argList `
        -WorkingDirectory $RepoRoot `
        -RedirectStandardOutput $outLog `
        -RedirectStandardError $errLog `
        -PassThru -WindowStyle Hidden
    $pidFile = Join-Path $DaemonRoot "head.pid"
    Set-Content -Path $pidFile -Value $proc.Id -Encoding ASCII
    Write-Host "Background PID $($proc.Id) (pid file: $pidFile)"
} else {
    Set-Location $RepoRoot
    & $Python @argList
}
