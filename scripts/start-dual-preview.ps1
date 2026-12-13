param([string]$Python = '', [int]$Port = 8772, [string]$ReuseDeepSeekConfig = '')
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
if (!$Python) {$Python = Join-Path $projectRoot '.venv/Scripts/python.exe'}
Push-Location -LiteralPath $projectRoot
try {
    if ($ReuseDeepSeekConfig) {
        @'
import os
import sys
from urllib.parse import urlsplit
from dotenv import dotenv_values
from educator.web import main

values = dotenv_values(sys.argv[1])
if urlsplit(values.get('EDUCATOR_BASE_URL','')).hostname != 'api.deepseek.com':
    raise SystemExit('Reuse is allowed only for the configured DeepSeek endpoint.')
for suffix in ('PROVIDER','BASE_URL','API_KEY','MODEL','TIMEOUT','JSON_MODE','THINKING'):
    key = f'EDUCATOR_{suffix}'
    if values.get(key):
        os.environ[key] = values[key]
sys.argv = [sys.argv[0], '--port', sys.argv[2]]
main()
'@ | & $Python - $ReuseDeepSeekConfig $Port
    } else { & $Python -m educator.web --port $Port }
    exit $LASTEXITCODE
} finally { Pop-Location }
