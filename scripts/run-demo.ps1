$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExecutable = Join-Path $projectRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonExecutable)) {
    throw 'Create .venv and install requirements-core.txt first. See README.md.'
}
Push-Location -LiteralPath $projectRoot
try {
    & $pythonExecutable -m educator index examples/economics-demo.md
    if ($LASTEXITCODE -ne 0) { throw 'Index failed' }
    & $pythonExecutable -m educator ask '需求和需求量有什么区别？' --dry-run --output artifacts/demo-answer
    if ($LASTEXITCODE -ne 0) { throw 'Retrieval failed' }
    & $pythonExecutable -m educator eval
    if ($LASTEXITCODE -ne 0) { throw 'Evaluation failed' }
    & $pythonExecutable -m educator doctor
    if ($LASTEXITCODE -ne 0) { throw 'Configuration check failed' }
} finally {
    Pop-Location
}
