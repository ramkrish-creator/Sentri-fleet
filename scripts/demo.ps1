$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
  & .\.venv\Scripts\python.exe -m sentri start
  if ($LASTEXITCODE -ne 0) { throw 'SENTRI start failed.' }
  Get-Content -LiteralPath docs/demo.md
  $fleetPort = if ($env:SENTRI_FLEET_PORT) { [int]$env:SENTRI_FLEET_PORT } else { 8000 }
  Start-Process "http://127.0.0.1:$fleetPort"
} finally { Pop-Location }

