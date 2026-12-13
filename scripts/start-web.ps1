$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExecutable = Join-Path $projectRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonExecutable)) {
    throw 'Create .venv and install requirements-core.txt first.'
}
Push-Location -LiteralPath $projectRoot
try {
    & $pythonExecutable -m educator.web @args
} finally {
    Pop-Location
}
