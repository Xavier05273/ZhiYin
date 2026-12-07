# Setup native Windows Python environment for Neural Bopomofo IME
param(
    [switch]$SkipModels
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PkgRoot = Split-Path -Parent $ScriptDir
$VenvDir = Join-Path $PkgRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPip = Join-Path $VenvDir "Scripts\pip.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Host "[1/3] Creating Python virtual environment at $VenvDir..." -ForegroundColor Cyan
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pyCmd) {
        $winget = Get-Command winget -ErrorAction SilentlyContinue
        if ($winget) {
            Write-Host "Python 3 not found. Installing Python 3.12 via winget..." -ForegroundColor Yellow
            & winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
            $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
            $pyCmd = Get-Command python -ErrorAction SilentlyContinue
        }
        if (-not $pyCmd) {
            throw "Python 3 is not installed or not in PATH. Please install Python 3.10+ from https://www.python.org/downloads/ (check 'Add Python to PATH') or run setup.exe --wsl."
        }
    }
    & python -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create venv." }
} else {
    Write-Host "[1/3] Found existing virtual environment at $VenvDir" -ForegroundColor Green
}

Write-Host "[2/3] Installing Python dependencies..." -ForegroundColor Cyan
& $VenvPython -m pip install --upgrade pip
& $VenvPip install -r (Join-Path $PkgRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    throw "pip install failed. If compiling 'kenlm' failed on Windows, install Microsoft C++ Build Tools (Desktop development with C++) or use WSL2 mode: setup.exe --wsl"
}

if (-not $SkipModels) {
    $LmPath = Join-Path $PkgRoot "models\lm4_133m_0013_quant.bin"
    $OnnxPath = Join-Path $PkgRoot "models\reranker_full_kv_int8.onnx"
    if ((-not (Test-Path $LmPath)) -or (-not (Test-Path $OnnxPath))) {
        Write-Host "[3/3] Downloading model weights..." -ForegroundColor Cyan
        & $VenvPython (Join-Path $ScriptDir "download_models.py")
        if ($LASTEXITCODE -ne 0) { throw "Model download failed." }
    } else {
        Write-Host "[3/3] Model weights already present." -ForegroundColor Green
    }
}

Write-Host "Windows environment setup complete!" -ForegroundColor Green
