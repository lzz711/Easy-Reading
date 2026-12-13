param(
    [int]$Port = 8783,
    [string]$Workspace,
    [switch]$Dev
)

$ErrorActionPreference = 'Stop'
$ApiPort = 8784
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExecutable = Join-Path $projectRoot '.venv/Scripts/python.exe'
$nextExecutable = Join-Path $projectRoot 'node_modules/next/dist/bin/next'
if (-not (Test-Path -LiteralPath $pythonExecutable)) {
    throw 'Create .venv and install requirements-web.txt first.'
}
if (-not (Test-Path -LiteralPath $nextExecutable)) {
    throw 'Run npm ci first.'
}
if (-not $Dev -and -not (Test-Path -LiteralPath (Join-Path $projectRoot '.next/BUILD_ID'))) {
    throw 'Run npm run build first, or launch with -Dev.'
}
if ($Port -eq $ApiPort) { throw 'The front-end and API ports must be different.' }

$environmentUpdates = @{
    EDUCATOR_UI_ORIGIN = "http://127.0.0.1:$Port"
    EDUCATOR_API_ORIGIN = "http://127.0.0.1:$ApiPort"
}
if ($Workspace) {
    $environmentUpdates.EDUCATOR_WORKSPACE = [System.IO.Path]::GetFullPath($Workspace)
}
$previousEnvironment = @{}
$apiProcess = $null
Push-Location -LiteralPath $projectRoot
try {
    foreach ($name in $environmentUpdates.Keys) {
        $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name, $environmentUpdates[$name])
    }
    $apiProcess = Start-Process -FilePath $pythonExecutable -WorkingDirectory $projectRoot -PassThru -WindowStyle Hidden `
        -ArgumentList @('-B', '-m', 'educator.web', '--api-only', '--port', $ApiPort)
    $client = [System.Net.Http.HttpClient]::new([System.Net.Http.HttpClientHandler]@{ UseProxy = $false })
    $ready = $false
    try {
        $client.Timeout = [TimeSpan]::FromSeconds(1)
        for ($attempt = 0; $attempt -lt 50 -and -not $apiProcess.HasExited; $attempt++) {
            try {
                $response = $client.GetAsync("$($environmentUpdates.EDUCATOR_API_ORIGIN)/openapi.json").GetAwaiter().GetResult()
                $ready = $response.IsSuccessStatusCode
                $response.Dispose()
                if ($ready) { break }
            } catch [System.Net.Http.HttpRequestException] {
                Start-Sleep -Milliseconds 200
            } catch [System.OperationCanceledException] {
                Start-Sleep -Milliseconds 200
            }
        }
    } finally {
        $client.Dispose()
    }
    if (-not $ready -or $apiProcess.HasExited) {
        throw "FastAPI could not start on port $ApiPort."
    }

    $mode = if ($Dev) { 'dev' } else { 'start' }
    & node $nextExecutable $mode --hostname 127.0.0.1 --port $Port
    if ($LASTEXITCODE -ne 0) { throw "Next.js exited with code $LASTEXITCODE." }
} finally {
    if ($apiProcess -and -not $apiProcess.HasExited) {
        # A Windows virtual-environment launcher can have a child Python process.
        & taskkill.exe /PID $apiProcess.Id /T /F *> $null
    }
    foreach ($name in $previousEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name])
    }
    Pop-Location
}
