# MN2 Limb Daemon launcher + tools menu
# Usage:
#   .\mn2_limb_daemon\scripts\start.ps1
#   .\mn2_limb_daemon\scripts\start.ps1 -Action start -Port 8765 -Background
#   .\mn2_limb_daemon\scripts\start.ps1 -Background
#   .\mn2_limb_daemon\scripts\start.ps1 -Action status
#   .\mn2_limb_daemon\scripts\start.ps1 -Action mobile -Extra tui
#   .\mn2_limb_daemon\scripts\start.ps1 -Action upgrades

param(
    [ValidateSet(
        "menu", "start", "serve", "stop", "status", "stat", "tools", "ideas", "fee",
        "wallet", "entitlements", "upgrades", "peers", "missions", "escrow", "packs",
        "passport", "relay", "battle", "cron", "scheduler", "watchtower", "treasury",
        "mobile", "machine", "economy", "play", "help"
    )]
    [string]$Action = "menu",
    [int]$Port = 0,
    [string]$Python = "",
    [switch]$Background,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Extra = @()
)

$ErrorActionPreference = "Stop"
$DaemonDir = Split-Path -Parent $PSScriptRoot  # pragma: allowlist secret
$RepoDir = Split-Path -Parent $DaemonDir
$script:LastDaemonExit = 0

# README convenience: `.\start.ps1 -Background` should start the head, not open the menu.
if ($Background -and $Action -eq "menu" -and $MyInvocation.BoundParameters.ContainsKey("Action") -eq $false) {
    $Action = "start"
}

if (-not $Python) {
    $VenvPy = Join-Path $RepoDir ".venv\Scripts\python.exe"
    if (Test-Path $VenvPy) {
        $Python = $VenvPy
    } else {
        $Python = "python"
    }
}

$ConfigPath = Join-Path $DaemonDir "config.json"
$env:PYTHONPATH = $RepoDir

function Get-BindPort {
    if (Test-Path $ConfigPath) {
        try {
            return [int](Get-Content $ConfigPath -Raw | ConvertFrom-Json).bind_port
        } catch {
            return 8765
        }
    }
    return 8765
}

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
    Push-Location $RepoDir
    try {
        & $Python -m mn2_limb_daemon @CliArgs
        if ($null -eq $LASTEXITCODE) {
            $script:LastDaemonExit = 0
        } else {
            $script:LastDaemonExit = [int]$LASTEXITCODE
        }
    } finally {
        Pop-Location
    }
}

function Repair-LimbStores {
    Write-Host "Checking limb durable stores..."
    Push-Location $RepoDir
    try {
        & $Python -m mn2_limb_daemon heal-stores
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "heal-stores exited $LASTEXITCODE — continuing; start may still fail"
        }
    } catch {
        Write-Warning "heal-stores failed: $($_.Exception.Message)"
        # Last-resort quarantine of place_jobs.json so an outdated checkout can still boot.
        $place = Join-Path $DaemonDir "data\place_jobs.json"
        if (Test-Path $place) {
            $bak = "$place.corrupt.$((Get-Date).ToUniversalTime().ToString('yyyyMMddHHmmss')).bak"
            try {
                & $Python -c "import json; json.load(open(r'$place', encoding='utf-8'))"
            } catch {
                Move-Item -Force -Path $place -Destination $bak
                Write-Warning "Quarantined corrupt place_jobs.json -> $bak"
                Write-Warning "Then: git pull origin main"
            }
        }
    } finally {
        Pop-Location
    }
}

function Start-Head {
    param([switch]$AsBackground)
    $bg = $AsBackground -or $Background
    Ensure-Config
    Repair-LimbStores
    $bindPort = Get-BindPort
    Write-Host "Starting MN2 Limb Daemon head..."
    Write-Host "  Python: $Python"
    Write-Host "  Config: $ConfigPath"
    Write-Host "  UI:     http://127.0.0.1:$bindPort/"

    $argList = @("-m", "mn2_limb_daemon", "--config", $ConfigPath)
    if ($bg) {
        $logDir = Join-Path $DaemonDir "logs"
        New-Item -ItemType Directory -Force -Path $logDir | Out-Null
        $outLog = Join-Path $logDir "head.out.log"
        $errLog = Join-Path $logDir "head.err.log"
        $proc = Start-Process -FilePath $Python -ArgumentList $argList `
            -WorkingDirectory $RepoDir `
            -RedirectStandardOutput $outLog `
            -RedirectStandardError $errLog `
            -PassThru -WindowStyle Hidden
        $pidFile = Join-Path $DaemonDir "head.pid"
        Set-Content -Path $pidFile -Value $proc.Id -Encoding ASCII
        Write-Host "Background PID $($proc.Id) (pid file: $pidFile)"
        $script:LastDaemonExit = 0
        return
    }
    Push-Location $RepoDir
    try {
        & $Python @argList
        if ($null -eq $LASTEXITCODE) {
            $script:LastDaemonExit = 0
        } else {
            $script:LastDaemonExit = [int]$LASTEXITCODE
        }
    } finally {
        Pop-Location
    }
}

function Stop-Head {
    $stopScript = Join-Path $PSScriptRoot "stop.ps1"  # pragma: allowlist secret
    if (Test-Path $stopScript) {
        & $stopScript
        $script:LastDaemonExit = 0
        return
    }
    Write-Host "stop.ps1 missing"
    $script:LastDaemonExit = 1
}

function Show-Status {
    Ensure-Config
    $bindPort = Get-BindPort
    $base = "http://127.0.0.1:$bindPort"
    Write-Host "MN2 Limb Daemon status"
    Write-Host "  UI:   $base/"
    Write-Host "  Port: $bindPort"
    $pidFile = Join-Path $DaemonDir "head.pid"
    if (Test-Path $pidFile) {
        $procId = (Get-Content $pidFile -Raw).Trim()
        Write-Host "  PID:  $procId (from head.pid)"
    } else {
        Write-Host "  PID:  (no head.pid)"
    }

    try {
        $health = Invoke-RestMethod -Uri "$base/api/health" -TimeoutSec 3
        Write-Host ("  Health: {0}" -f ($health | ConvertTo-Json -Compress))
    } catch {
        Write-Host "  Health: unreachable ($($_.Exception.Message))"
        # Fall back to local tools catalog (works without a running head).
        Invoke-Daemon tools
        return
    }

    try {
        $status = Invoke-RestMethod -Uri "$base/api/status" -TimeoutSec 5
        $tools = $status.tools
        Write-Host ("  Tier: {0}" -f $tools.entitlements)
        Write-Host ("  Owned upgrades: {0}" -f (($tools.upgrades_owned -join ", ")))
        if ($tools.upgrade_grants) {
            Write-Host ("  Grants: {0}" -f ($tools.upgrade_grants | ConvertTo-Json -Compress))
        }
        foreach ($limb in $status.limbs) {
            $detail = $limb.detail
            $extra = ""
            if ($detail.max_jobs_per_tick) { $extra += " jobs/tick=$($detail.max_jobs_per_tick)" }
            if ($detail.max_calls_per_tick) { $extra += " calls/tick=$($detail.max_calls_per_tick)" }
            if ($detail.auto_amount_mn2) { $extra += " auto=$($detail.auto_amount_mn2)" }
            if ($detail.capacity_per_mn2) { $extra += " cap/mn2=$($detail.capacity_per_mn2)" }
            $on = if ($limb.enabled) { "on" } else { "off" }
            Write-Host ("  Limb {0}: {1} events={2}{3}" -f $limb.name, $on, $limb.events, $extra)
        }
        $script:LastDaemonExit = 0
    } catch {
        Write-Host "  Status fetch failed: $($_.Exception.Message)"
        $script:LastDaemonExit = 1
    }
}

function Show-Menu {
    while ($true) {
        $bindPort = Get-BindPort
        Write-Host ""
        Write-Host "MN2 Limb Daemon — launcher (usable money loops)"
        Write-Host "  Python: $Python"
        Write-Host "  Repo:   $RepoDir"
        Write-Host "  UI:     http://127.0.0.1:$bindPort/"
        Write-Host ""
        Write-Host "  --- Head ---"
        Write-Host "  1) Start head UI"
        Write-Host "  2) Start head UI (background)"
        Write-Host "  3) Status (head + grants)"
        Write-Host "  4) Stop head"
        Write-Host ""
        Write-Host "  --- One-tap plays (do the work) ---"
        Write-Host "  5) Play catalog"
        Write-Host "  6) Play tour (safe money-loop demo)"
        Write-Host "  7) Mission earn (claim→submit→pay)"
        Write-Host "  8) Escrow round (open→fund→release)"
        Write-Host "  9) Buy cheapest pack"
        Write-Host " 10) House battle 0.05"
        Write-Host " 11) Duel 0.05"
        Write-Host " 12) Issue passport"
        Write-Host " 13) Relay ping (register+post)"
        Write-Host " 14) Run cron due"
        Write-Host " 15) Watchtower open case"
        Write-Host " 16) Tip 0.05 (money machine)"
        Write-Host " 17) Buy Hands Basic upgrade"
        Write-Host ""
        Write-Host "  --- Quick quotes / inspect ---"
        Write-Host " 18) Fee quote 1.0"
        Write-Host " 19) Treasury quote 1.0"
        Write-Host " 20) Wallet probe"
        Write-Host " 21) Tools catalog"
        Write-Host " 22) Money machine snapshot"
        Write-Host " 23) Missions list"
        Write-Host " 24) Escrow list"
        Write-Host " 25) Battle status"
        Write-Host " 26) Mobile companion TUI"
        Write-Host " 27) Ideas backlog"
        Write-Host " 28) Entitlements"
        Write-Host " 29) Money machine ensure offers"
        Write-Host "  0) Exit"
        Write-Host ""
        $choice = Read-Host "Select"
        switch ($choice) {
            "1"  { Start-Head; return }
            "2"  { Start-Head -AsBackground }
            "3"  { Show-Status }
            "4"  { Stop-Head }
            "5"  { Invoke-Daemon play list }
            "6"  { Invoke-Daemon play tour }
            "7"  { Invoke-Daemon play mission_earn }
            "8"  { Invoke-Daemon play escrow_round }
            "9"  { Invoke-Daemon play pack_buy }
            "10" { Invoke-Daemon play battle_house }
            "11" { Invoke-Daemon play battle_duel }
            "12" { Invoke-Daemon play passport_issue }
            "13" { Invoke-Daemon play relay_ping }
            "14" { Invoke-Daemon play cron_due }
            "15" { Invoke-Daemon play watchtower_case }
            "16" { Invoke-Daemon play tip }
            "17" { Invoke-Daemon play hands_basic }
            "18" { Invoke-Daemon play fee_quote }
            "19" { Invoke-Daemon play treasury_quote }
            "20" { Invoke-Daemon play wallet_probe }
            "21" { Invoke-Daemon tools }
            "22" { Invoke-Daemon machine snapshot }
            "23" { Invoke-Daemon missions list }
            "24" { Invoke-Daemon escrow list }
            "25" { Invoke-Daemon battle status }
            "26" { Invoke-Daemon mobile tui }
            "27" { Invoke-Daemon ideas }
            "28" { Invoke-Daemon entitlements }
            "29" { Invoke-Daemon machine ensure }
            "0"  {
                $script:LastDaemonExit = 0
                return
            }
            default {
                Write-Host "Unknown choice: $choice"
                $script:LastDaemonExit = 1
            }
        }
        Write-Host ""
        Write-Host "(press Enter to return to menu)"
        [void](Read-Host)
    }
}

function Show-Help {
    Write-Host @"
MN2 Limb Daemon start.ps1

Actions:
  menu         Interactive looping launcher (default)
  start/serve  Start head controller UI
  stop         Stop head (calls stop.ps1)
  status/stat  Head health + limb grants (alias: status.ps1 / stat.ps1)
  tools        List installed tools
  ideas        Tool ideas backlog
  fee          Fee quote (pass amount via -Extra)
  wallet       Wallet probe / newaddress
  entitlements License tier
  upgrades     Paid upgrades (list|buy <id>)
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
  machine      Money machine (snapshot|tip|buy|ensure) — alias: economy
  play         One-tap usable mechanics (list|tour|mission_earn|escrow_round|…)

Examples:
  .\start.ps1
  .\start.ps1 -Background
  .\start.ps1 -Action start -Port 8765 -Background
  .\start.ps1 -Action status
  .\start.ps1 -Action stop
  .\start.ps1 -Action upgrades
  .\start.ps1 -Action upgrades -Extra buy,hands_basic
  .\start.ps1 -Action mobile -Extra tui
  .\start.ps1 -Action machine
  .\start.ps1 -Action machine -Extra tip,0.05
  .\start.ps1 -Action machine -Extra buy
  .\start.ps1 -Action play
  .\start.ps1 -Action play -Extra tour
  .\start.ps1 -Action play -Extra mission_earn
  .\status.ps1
  .\stat.ps1
"@
}

# Normalize aliases
if ($Action -eq "scheduler") { $Action = "cron" }
if ($Action -eq "serve") { $Action = "start" }
if ($Action -eq "stat") { $Action = "status" }
if ($Action -eq "economy") { $Action = "machine" }

# -Extra may arrive as a single comma-separated string from some callers
if ($Extra.Count -eq 1 -and $Extra[0] -match ",") {
    $Extra = @($Extra[0].Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ })
}

switch ($Action) {
    "help" { Show-Help; exit 0 }
    "menu" { Show-Menu; exit $script:LastDaemonExit }
    "start" { Start-Head; exit $script:LastDaemonExit }
    "stop" { Stop-Head; exit $script:LastDaemonExit }
    "status" { Show-Status; exit $script:LastDaemonExit }
    default {
        Ensure-Config
        $cli = @($Action) + @($Extra)
        if ($Action -eq "mobile" -and $Extra.Count -eq 0) {
            $cli = @("mobile", "snapshot")
        }
        if ($Action -eq "machine" -and $Extra.Count -eq 0) {
            $cli = @("machine", "snapshot")
        }
        if ($Action -eq "play" -and $Extra.Count -eq 0) {
            $cli = @("play", "list")
        }
        if ($Action -eq "upgrades" -and $Extra.Count -eq 0) {
            $cli = @("upgrades", "list")
        }
        Invoke-Daemon @cli
        exit $script:LastDaemonExit
    }
}
