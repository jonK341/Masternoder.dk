# MN2 Limb Daemon launcher + tools menu
# Usage (from repo root or this folder):
#   .\mn2_limb_daemon\scripts\start.ps1
#   .\mn2_limb_daemon\scripts\start.ps1 -Action start -Port 8765
#   .\mn2_limb_daemon\scripts\start.ps1 -Action tools
#   .\mn2_limb_daemon\scripts\start.ps1 -Action mobile
#   .\mn2_limb_daemon\scripts\start.ps1 -Action fee -Extra 1.0
#   .\mn2_limb_daemon\scripts\start.ps1 -Action menu

param(
    [ValidateSet(
        "menu", "start", "serve", "tools", "ideas", "fee", "wallet", "entitlements",
        "upgrades", "peers", "missions", "escrow", "packs", "passport", "relay",
        "battle", "cron", "scheduler", "watchtower", "treasury", "mobile", "help"
    )]
    [string]$Action = "menu",
    [int]$Port = 0,
    [string]$Python = "",
    [switch]$Background,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Extra = @()
)

$ErrorActionPreference = "Stop"
$DaemonRoot = Split-Path -Parent $PSScriptRoot
$RepoRoot = Split-Path -Parent $DaemonRoot
$script:LastDaemonExit = 0

if (-not $Python) {
    $VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $VenvPy) {
        $Python = $VenvPy
    } else {
        $Python = "python"
    }
}

$ConfigPath = Join-Path $DaemonRoot "config.json"
$env:PYTHONPATH = $RepoRoot

function Ensure-Config {
    if (-not (Test-Path $ConfigPath)) {
        & $Python -m mn2_limb_daemon write-example-config --path $ConfigPath
        if ($LASTEXITCODE -ne 0) {
            & $Python -m mn2_limb_daemon --write-example-config --config $ConfigPath
        }
    }
    if ($Port -gt 0 -and (Test-Path $ConfigPath)) {
        $cfg = Get-Content $ConfigPath -Raw | ConvertFrom-Json
        $cfg.bind_port = $Port
        $cfg | ConvertTo-Json -Depth 8 | Set-Content -Path $ConfigPath -Encoding UTF8
    }
}

function Invoke-Daemon {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$CliArgs)
    # Do not return exit code via the pipeline — that swallows Python stdout.
    Set-Location $RepoRoot
    & $Python -m mn2_limb_daemon @CliArgs
    if ($null -eq $LASTEXITCODE) {
        $script:LastDaemonExit = 0
    } else {
        $script:LastDaemonExit = [int]$LASTEXITCODE
    }
}

function Start-Head {
    Ensure-Config
    $bindPort = (Get-Content $ConfigPath -Raw | ConvertFrom-Json).bind_port
    Write-Host "Starting MN2 Limb Daemon head..."
    Write-Host "  Python: $Python"
    Write-Host "  Config: $ConfigPath"
    Write-Host "  UI:     http://127.0.0.1:$bindPort/"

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
        $script:LastDaemonExit = 0
        return
    }
    Set-Location $RepoRoot
    & $Python @argList
    if ($null -eq $LASTEXITCODE) {
        $script:LastDaemonExit = 0
    } else {
        $script:LastDaemonExit = [int]$LASTEXITCODE
    }
}

function Show-Menu {
    Write-Host ""
    Write-Host "MN2 Limb Daemon — launcher"
    Write-Host "  Python: $Python"
    Write-Host "  Repo:   $RepoRoot"
    Write-Host ""
    Write-Host "  1) Start head UI"
    Write-Host "  2) Tools catalog"
    Write-Host "  3) Ideas backlog"
    Write-Host "  4) Wallet probe"
    Write-Host "  5) Fee quote 1.0"
    Write-Host "  6) Missions list"
    Write-Host "  7) Escrow list"
    Write-Host "  8) Packs list"
    Write-Host "  9) Passport list"
    Write-Host " 10) Relay status"
    Write-Host " 11) Battle status"
    Write-Host " 12) Cron / scheduler list"
    Write-Host " 13) Watchtower status"
    Write-Host " 14) Treasury quote 1.0"
    Write-Host " 15) Mobile companion snapshot"
    Write-Host " 16) Mobile companion TUI"
    Write-Host " 17) Mobile fee_quote action"
    Write-Host " 18) Peers list"
    Write-Host " 19) Upgrades list"
    Write-Host " 20) Entitlements"
    Write-Host "  0) Exit"
    Write-Host ""
    $choice = Read-Host "Select"
    switch ($choice) {
        "1"  { Start-Head }
        "2"  { Invoke-Daemon tools }
        "3"  { Invoke-Daemon ideas }
        "4"  { Invoke-Daemon wallet probe }
        "5"  { Invoke-Daemon fee 1.0 }
        "6"  { Invoke-Daemon missions list }
        "7"  { Invoke-Daemon escrow list }
        "8"  { Invoke-Daemon packs list }
        "9"  { Invoke-Daemon passport list }
        "10" { Invoke-Daemon relay status }
        "11" { Invoke-Daemon battle status }
        "12" { Invoke-Daemon cron list }
        "13" { Invoke-Daemon watchtower status }
        "14" { Invoke-Daemon treasury quote 1.0 }
        "15" { Invoke-Daemon mobile snapshot }
        "16" { Invoke-Daemon mobile tui }
        "17" { Invoke-Daemon mobile action fee_quote --amount 0.05 }
        "18" { Invoke-Daemon peers list }
        "19" { Invoke-Daemon upgrades list }
        "20" { Invoke-Daemon entitlements }
        "0"  { $script:LastDaemonExit = 0 }
        default {
            Write-Host "Unknown choice: $choice"
            $script:LastDaemonExit = 1
        }
    }
}

function Show-Help {
    Write-Host @"
MN2 Limb Daemon start.ps1

Actions:
  menu         Interactive launcher (default)
  start/serve  Start head controller UI
  tools        List installed tools
  ideas        Tool ideas backlog
  fee          Fee quote (pass amount via -Extra)
  wallet       Wallet probe / newaddress
  entitlements License tier
  upgrades     Paid upgrades
  peers        Peer directory
  missions     Mission board
  escrow       Dual-approval escrow
  packs        Signed pack marketplace
  passport     Agent passport
  relay        Live relay bandwidth
  battle       Skill-game battle bridge
  cron         Interval scheduler (alias: scheduler)
  watchtower   Dispute attestations
  treasury     Treasury split router
  mobile       Mobile companion snapshot/tui/action

Examples:
  .\start.ps1
  .\start.ps1 -Action start -Port 8765 -Background
  .\start.ps1 -Action mobile
  .\start.ps1 -Action mobile -Extra tui
  .\start.ps1 -Action mobile -Extra action fee_quote --amount 0.05
  .\start.ps1 -Action treasury -Extra quote 1.0
  .\start.ps1 -Action watchtower -Extra status
  .\start.ps1 -Action cron -Extra list
"@
}

# Map scheduler → cron CLI
if ($Action -eq "scheduler") { $Action = "cron" }
if ($Action -eq "serve") { $Action = "start" }

switch ($Action) {
    "help" { Show-Help; exit 0 }
    "menu" { Show-Menu; exit $script:LastDaemonExit }
    "start" { Start-Head; exit $script:LastDaemonExit }
    default {
        Ensure-Config
        $cli = @($Action) + @($Extra)
        if ($Action -eq "mobile" -and $Extra.Count -eq 0) {
            $cli = @("mobile", "snapshot")
        }
        Invoke-Daemon @cli
        exit $script:LastDaemonExit
    }
}
