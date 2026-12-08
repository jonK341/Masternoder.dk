# Windows-safe MN2 RPC helper (local QT on 127.0.0.1:17645).
# The file in %AppData%\MasterNoder2\masternoder2-cli is a LINUX binary (ELF),
# not a Windows .exe — do not double-click it.
#
# Usage examples:
#   .\mn2_local_cli.ps1 getblockcount
#   .\mn2_local_cli.ps1 getbalance
#   .\mn2_local_cli.ps1 listmasternodeconf
#   .\mn2_local_cli.ps1 startmasternode alias false MN2_Masternode_2

param(
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$RpcArgs
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path (Join-Path $Repo ".venv\Scripts\python.exe"))) {
  $Repo = "C:\Users\jonkh\Documents\Masternoder.dk"
}
$Py = Join-Path $Repo ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
  throw "Python venv not found at $Py"
}
if (-not $RpcArgs -or $RpcArgs.Count -eq 0) {
  Write-Host @"
MN2 local RPC helper
  .\mn2_local_cli.ps1 getblockcount
  .\mn2_local_cli.ps1 getbalance
  .\mn2_local_cli.ps1 listmasternodeconf
  .\mn2_local_cli.ps1 startmasternode alias false MN2_Masternode_2

NOTE: %AppData%\MasterNoder2\masternoder2-cli is Linux ELF — use this script or the QT Debug console.
"@
  exit 0
}

$method = $RpcArgs[0]
$params = @()
if ($RpcArgs.Count -gt 1) {
  $params = $RpcArgs[1..($RpcArgs.Count - 1)]
}

$paramsJson = ($params | ConvertTo-Json -Compress)
if ($params.Count -eq 1) {
  # ConvertTo-Json on a single string becomes a bare JSON string, not an array.
  $paramsJson = "[$paramsJson]"
} elseif ($params.Count -eq 0) {
  $paramsJson = "[]"
}

$code = @"
import json, sys
from mn2_limb_daemon.head.config import load_config
from mn2_limb_daemon.rpc.client import Mn2RpcClient
c = load_config()
rpc = Mn2RpcClient(url=c['mn2_rpc_url'], user=c['mn2_rpc_user'], password=c['mn2_rpc_password'])
method = sys.argv[1]
params = json.loads(sys.argv[2])
# Coerce numeric-looking params
fixed = []
for p in params:
    if isinstance(p, str):
        if p.lower() in ('true', 'false'):
            fixed.append(p.lower() == 'true')
            continue
        try:
            if '.' in p:
                fixed.append(float(p))
            else:
                fixed.append(int(p))
            continue
        except ValueError:
            pass
    fixed.append(p)
res = rpc.call(method, fixed)
print(json.dumps(res, indent=2) if not isinstance(res, (str, int, float, bool)) or isinstance(res, (dict, list)) else res)
"@

& $Py -c $code $method $paramsJson
