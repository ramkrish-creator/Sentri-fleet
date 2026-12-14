$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
  & .\.venv\Scripts\python.exe -m sentri stop
  if ($LASTEXITCODE -ne 0) { throw 'SENTRI stop failed.' }
} finally { Pop-Location }

