param([switch]$UseInstalledPackages)
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
  $projectPython = Join-Path $PWD '.venv\Scripts\python.exe'
  if (-not (Test-Path -LiteralPath $projectPython)) {
    $venvArgs = @('-m', 'venv')
    if ($UseInstalledPackages) { $venvArgs += '--system-site-packages' }
    $venvArgs += '.venv'
    if (Get-Command py -ErrorAction SilentlyContinue) { & py -3.12 @venvArgs }
    else { & python @venvArgs }
    if ($LASTEXITCODE -ne 0) { throw 'Python virtual environment creation failed.' }
  }
  $verify = 'from importlib.metadata import version; from pathlib import Path; expected = dict(line.split("==") for line in Path("requirements.txt").read_text().splitlines() if line.strip()); assert all(version(name) == pin for name, pin in expected.items()); print("Pinned dependencies verified.")'
  if (-not $UseInstalledPackages) {
    & $projectPython -m pip install --disable-pip-version-check --requirement requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Install failed. When exact pinned packages are already installed, create a fresh venv with setup.ps1 -UseInstalledPackages.' }
  }
  & $projectPython -c $verify
  if ($LASTEXITCODE -ne 0) { throw 'Pinned packages are unavailable in this environment.' }
} finally { Pop-Location }

