$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
  & .\.venv\Scripts\python.exe -m unittest discover -s tests -v
  if ($LASTEXITCODE -ne 0) { throw 'SENTRI tests failed.' }
} finally { Pop-Location }

