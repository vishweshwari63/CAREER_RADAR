$ErrorActionPreference = 'Stop'
$project = 'C:\Users\vishw\CareerRadar'
try {
    $health = Invoke-RestMethod 'http://127.0.0.1:8000/health' -TimeoutSec 5
    if ($health.service -eq 'CareerRadar Backend') { exit 0 }
} catch { }

$socket = [System.Net.Sockets.TcpClient]::new()
try {
    $connection = $socket.ConnectAsync('127.0.0.1', 8000)
    if ($connection.Wait(1000) -and $socket.Connected) { throw 'Port 8000 is already in use.' }
} catch {
    if ($_.Exception.Message -eq 'Port 8000 is already in use.') { throw }
} finally { $socket.Dispose() }

$python = Join-Path $project '.venv\Scripts\python.exe'
$logs = Join-Path $project 'logs'
$process = Start-Process -FilePath $python -ArgumentList @('-m','uvicorn','backend.app.main:app','--host','127.0.0.1','--port','8000') `
    -WorkingDirectory $project -WindowStyle Hidden -Wait -PassThru `
    -RedirectStandardOutput (Join-Path $logs 'scheduled_backend_stdout.log') `
    -RedirectStandardError (Join-Path $logs 'scheduled_backend_stderr.log')
exit $process.ExitCode
