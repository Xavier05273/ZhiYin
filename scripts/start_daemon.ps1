# Start Neural Bopomofo IME inference server natively on Windows
param(
    [int]$Port = 18493,
    [int]$WaitSeconds = 15
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PkgRoot = Split-Path -Parent $ScriptDir
$PythonW = Join-Path $PkgRoot ".venv\Scripts\pythonw.exe"
$PythonExe = Join-Path $PkgRoot ".venv\Scripts\python.exe"
$ServerPy = Join-Path $PkgRoot "ime_engine\server.py"
$LogFile = Join-Path $env:TEMP "neural_bopomofo_ime.log"

if (-not (Test-Path $PythonW)) {
    if (Test-Path $PythonExe) {
        $PythonW = $PythonExe
    } else {
        throw "Virtual environment not found at $PkgRoot\.venv. Run scripts\setup_windows.ps1 first."
    }
}

function Test-PortListening {
    param([int]$TargetPort)
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $async = $client.BeginConnect("127.0.0.1", $TargetPort, $null, $null)
        $ok = $async.AsyncWaitHandle.WaitOne(200, $false)
        if ($ok -and $client.Connected) {
            $client.EndConnect($async)
            $client.Close()
            return $true
        }
        $client.Close()
    } catch {}
    return $false
}

if (Test-PortListening -TargetPort $Port) {
    Write-Host "Inference server is already listening on 127.0.0.1:$Port." -ForegroundColor Green
    exit 0
}

$env:NEURAL_IME_PORT = "$Port"
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $PythonW
$psi.Arguments = "`"$ServerPy`""
$psi.WorkingDirectory = $PkgRoot
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$psi.RedirectStandardOutput = $false
$psi.RedirectStandardError = $false

# Start detached via pythonw (logs handled or redirected if using python.exe)
$proc = Start-Process -FilePath $PythonW -ArgumentList "`"$ServerPy`"" -WorkingDirectory $PkgRoot -WindowStyle Hidden -PassThru

$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline) {
    if (Test-PortListening -TargetPort $Port) {
        Write-Host "Inference server started (PID $($proc.Id)) on 127.0.0.1:$Port." -ForegroundColor Green
        exit 0
    }
    Start-Sleep -Milliseconds 300
}

Write-Warning "Inference server launched (PID $($proc.Id)), still warming up models. Check $LogFile if needed."
