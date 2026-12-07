# Compile installers\windows_installer\setup.exe (AnyCPU) and optional dist\ZhiYin-v<ver>-win-<arch>-setup.exe
param(
    [string]$Version = "1.0.0-beta",
    [switch]$BuildDist
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PkgRoot = Split-Path -Parent (Split-Path -Parent $ScriptDir)
$SrcFile = Join-Path $ScriptDir "setup_src\Program.cs"
$IconFile = Join-Path $PkgRoot "pime_plugin\icon.ico"
$OutExe = Join-Path $ScriptDir "setup.exe"
$DistDir = Join-Path $PkgRoot "dist"

$CscCandidates = @(
    "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
    "C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"
)
$Csc = $CscCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Csc) {
    throw "Could not find .NET Framework csc.exe."
}

function Invoke-CscBuild {
    param([string]$TargetPath, [string]$Platform = "anycpu")
    $cscArgs = @(
        "/nologo",
        "/target:exe",
        "/platform:$Platform",
        "/optimize+",
        "/utf8output",
        "/reference:System.IO.Compression.FileSystem.dll",
        "/out:$TargetPath"
    )
    if (Test-Path $IconFile) {
        $cscArgs += "/win32icon:$IconFile"
    }
    $cscArgs += $SrcFile

    Write-Host "Building $TargetPath ($Platform) using $Csc..." -ForegroundColor Cyan
    & $Csc @cscArgs
    if ($LASTEXITCODE -ne 0) {
        throw "csc.exe compilation failed with exit code $LASTEXITCODE"
    }
}

Invoke-CscBuild -TargetPath $OutExe -Platform "anycpu"
Write-Host "Successfully built: $OutExe" -ForegroundColor Green

if ($BuildDist) {
    New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
    $IsccCandidates = @(
        (Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe"
    ) | Where-Object { $_ -and (Test-Path $_) }
    $Iscc = $IsccCandidates | Select-Object -First 1
    $IssFile = Join-Path $PkgRoot "packaging\windows\ZhiYin.iss"

    if ($Iscc -and (Test-Path $IssFile)) {
        foreach ($arch in @("x64", "arm64")) {
            Write-Host "Building Inno Setup installer ($arch)..." -ForegroundColor Cyan
            & $Iscc "/DArch=$arch" "/DMyAppVersion=$Version" $IssFile
            if ($LASTEXITCODE -ne 0) {
                throw "ISCC.exe failed for $arch with exit code $LASTEXITCODE"
            }
        }
    } else {
        Write-Host "Inno Setup (ISCC.exe) not found; building standalone setup.exe for x64 and arm64..." -ForegroundColor Yellow
        Invoke-CscBuild -TargetPath (Join-Path $DistDir "ZhiYin-v$Version-win-x64-setup.exe") -Platform "x64"
        Invoke-CscBuild -TargetPath (Join-Path $DistDir "ZhiYin-v$Version-win-arm64-setup.exe") -Platform "anycpu"
    }
}
