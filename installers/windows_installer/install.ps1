# Neural Bopomofo IME Windows Installer (PIME)
param(
    [string]$WslDistro = "",
    [switch]$UseWsl,
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"

# Auto-elevate to Administrator if needed
$currentPrincipal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $currentPrincipal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Requesting Administrator privileges..." -ForegroundColor Yellow
    $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    if ($WslDistro) { $argList += " -WslDistro `"$WslDistro`"" }
    if ($UseWsl) { $argList += " -UseWsl" }
    if ($NoPause) { $argList += " -NoPause" }
    Start-Process powershell.exe -ArgumentList $argList -Verb RunAs -Wait
    exit $LASTEXITCODE
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PkgRoot = Split-Path -Parent (Split-Path -Parent $ScriptDir)
$PluginSrc = Join-Path $PkgRoot "pime_plugin"

$IsWslPath = $PkgRoot -match '^\\\\wsl(?:\.localhost|\$)\\([^\\]+)\\(.*)$'
$RunInWsl = $UseWsl -or $IsWslPath

if ($RunInWsl) {
    $LinuxPkgRoot = $null
    if ($IsWslPath) {
        if (-not $WslDistro) { $WslDistro = $Matches[1] }
        $LinuxPkgRoot = "/" + ($Matches[2] -replace '\\', '/')
    } else {
        $wslArgs = @()
        if ($WslDistro) { $wslArgs += @("-d", $WslDistro) }
        $wslArgs += @("--", "wslpath", "-u", $PkgRoot)
        $LinuxPkgRoot = (& wsl.exe @wslArgs).Trim()
    }
    $StartDaemonLinux = "$LinuxPkgRoot/scripts/start_daemon.sh"
} else {
    $VenvPythonW = Join-Path $PkgRoot ".venv\Scripts\pythonw.exe"
    $VenvPython = Join-Path $PkgRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $VenvPython)) {
        Write-Host "[0/4] Setting up Windows Python environment..." -ForegroundColor Cyan
        & (Join-Path $PkgRoot "scripts\setup_windows.ps1")
    }
    if (-not (Test-Path $VenvPythonW)) {
        $VenvPythonW = $VenvPython
    }
    $ServerPy = Join-Path $PkgRoot "ime_engine\server.py"
    $LogPath = Join-Path $env:TEMP "neural_bopomofo_ime.log"
}

# 1. Locate or install PIME
$PimeDir = $null
foreach ($candidate in @("C:\Program Files (x86)\PIME", "C:\Program Files\PIME")) {
    if (Test-Path $candidate) {
        $PimeDir = $candidate
        break
    }
}

if (-not $PimeDir) {
    $PimeUrl = "https://github.com/EasyIME/PIME/releases/download/v1.3.0-stable/PIME-1.3.0-stable-setup.exe"
    $SetupExe = Join-Path $env:TEMP "PIME-1.3.0-stable-setup.exe"
    Write-Host "[1/4] Downloading PIME 1.3.0..." -ForegroundColor Cyan
    Invoke-WebRequest -Uri $PimeUrl -OutFile $SetupExe -UseBasicParsing
    Write-Host "[1/4] Installing PIME silently..." -ForegroundColor Cyan
    Start-Process -FilePath $SetupExe -ArgumentList "/S" -Wait
    foreach ($candidate in @("C:\Program Files (x86)\PIME", "C:\Program Files\PIME")) {
        if (Test-Path $candidate) {
            $PimeDir = $candidate
            break
        }
    }
    if (-not $PimeDir) {
        throw "PIME installation failed or directory not found."
    }
} else {
    Write-Host "[1/4] Found existing PIME at $PimeDir" -ForegroundColor Green
}

# 2. Stop PIME processes (and any existing Windows IME server)
Write-Host "[2/4] Stopping PIME background processes..." -ForegroundColor Cyan
Get-Process -Name "PIMELauncher" -ErrorAction SilentlyContinue | Stop-Process -Force
if (-not $RunInWsl) {
    Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%ime_engine%server.py%'" -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

# 3. Copy plugin files and write daemon_config.json
$TargetPluginDir = Join-Path $PimeDir "python\input_methods\neural_bopomofo"
Write-Host "[3/4] Installing plugin to $TargetPluginDir..." -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $TargetPluginDir | Out-Null
Copy-Item -Path (Join-Path $PluginSrc "*") -Destination $TargetPluginDir -Recurse -Force

if ($RunInWsl) {
    $DaemonCfg = @{
        mode = "wsl"
        wsl_distro = $WslDistro
        start_daemon_path = $StartDaemonLinux
    } | ConvertTo-Json
} else {
    $DaemonCfg = @{
        mode = "windows"
        windows_python = $VenvPythonW
        server_path = $ServerPy
        log_path = $LogPath
    } | ConvertTo-Json
}
[System.IO.File]::WriteAllText((Join-Path $TargetPluginDir "daemon_config.json"), $DaemonCfg, [System.Text.UTF8Encoding]::new($false))

# 4. Register PIME TSF DLLs so Windows recognizes the new IME profile
Write-Host "[4/4] Registering Windows TSF input method..." -ForegroundColor Cyan
foreach ($arch in @("x86", "x64", "arm64")) {
    $dll = Join-Path $PimeDir "$arch\PIMETextService.dll"
    if (Test-Path $dll) {
        Start-Process -FilePath "regsvr32.exe" -ArgumentList "/s `"$dll`"" -Wait
    }
}

# 5. Warm up inference daemon & start PIMELauncher
if ($RunInWsl) {
    Write-Host "Starting WSL2 Neural Bopomofo inference daemon ($StartDaemonLinux)..." -ForegroundColor Cyan
    if ($WslDistro) {
        wsl.exe -d $WslDistro -- $StartDaemonLinux
    } else {
        wsl.exe -- $StartDaemonLinux
    }
} else {
    Write-Host "Starting native Windows Neural Bopomofo inference daemon..." -ForegroundColor Cyan
    & (Join-Path $PkgRoot "scripts\start_daemon.ps1")
}

$Launcher = Join-Path $PimeDir "PIMELauncher.exe"
if (Test-Path $Launcher) {
    Start-Process -FilePath $Launcher
}

Write-Host ""
Write-Host "Installation complete! Press Win + Space and select 'ZhiYin'." -ForegroundColor Green
if (-not $NoPause) {
    Read-Host "Press Enter to exit"
}
