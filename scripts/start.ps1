$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
  & .\.venv\Scripts\python.exe -m sentri start
  if ($LASTEXITCODE -ne 0) { throw 'SENTRI start failed.' }
} finally { Pop-Location }

