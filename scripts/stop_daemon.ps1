# Stop Neural Bopomofo IME inference server on Windows
$ErrorActionPreference = "Stop"

$procs = Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%ime_engine%server.py%'" -ErrorAction SilentlyContinue
if (-not $procs) {
    Write-Host "Neural Bopomofo daemon is not running." -ForegroundColor Yellow
    exit 0
}

foreach ($p in $procs) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "Stopped Neural Bopomofo daemon (PID $($p.ProcessId))." -ForegroundColor Green
}
