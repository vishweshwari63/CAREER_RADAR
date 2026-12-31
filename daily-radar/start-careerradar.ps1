$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:TEMP = Join-Path $PSScriptRoot '.sites-runtime\tmp'
$env:TMP = $env:TEMP
$env:WRANGLER_LOG_PATH = Join-Path $PSScriptRoot '.sites-runtime\wrangler-logs'
node .\node_modules\vinext\dist\cli.js dev --port 8787 --host 127.0.0.1
