$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$client = New-Object System.Net.Sockets.TcpClient
try { $client.Connect('127.0.0.1',8787); exit 0 } catch {} finally { $client.Dispose() }
$env:TEMP = Join-Path $PSScriptRoot '.sites-runtime\tmp'
$env:TMP = $env:TEMP
$env:WRANGLER_LOG_PATH = Join-Path $PSScriptRoot '.sites-runtime\wrangler-logs'
$node = (Get-Command node.exe -ErrorAction Stop).Source
$stdout = Join-Path $PSScriptRoot '.sites-runtime\dashboard-stdout.log'
$stderr = Join-Path $PSScriptRoot '.sites-runtime\dashboard-stderr.log'
$p = Start-Process -FilePath $node -ArgumentList '.\node_modules\vinext\dist\cli.js','dev','--port','8787','--host','127.0.0.1' -WorkingDirectory $PSScriptRoot -RedirectStandardOutput $stdout -RedirectStandardError $stderr -WindowStyle Hidden -Wait -PassThru
exit $p.ExitCode