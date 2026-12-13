param([int]$Port = 8767)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExecutable = Join-Path $projectRoot '.venv/Scripts/python.exe'
$reviewDirectory = Join-Path $projectRoot 'artifacts/eval-lab'
Push-Location $projectRoot
try {
    & $pythonExecutable scripts/eval_lab.py prepare
    if ($LASTEXITCODE -ne 0) { throw 'Dataset validation failed; review server was not started.' }
    Write-Host "Review workspace: http://127.0.0.1:$Port/"
    & $pythonExecutable -m http.server $Port --bind 127.0.0.1 --directory $reviewDirectory
} finally {
    Pop-Location
}
