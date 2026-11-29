# Compile installers\windows_installer\setup.exe from setup_src\Program.cs using built-in .NET Framework csc.exe
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PkgRoot = Split-Path -Parent (Split-Path -Parent $ScriptDir)
$SrcFile = Join-Path $ScriptDir "setup_src\Program.cs"
$IconFile = Join-Path $PkgRoot "pime_plugin\icon.ico"
$OutExe = Join-Path $ScriptDir "setup.exe"

$CscCandidates = @(
    "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
    "C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"
)
$Csc = $CscCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Csc) {
    throw "Could not find .NET Framework csc.exe."
}

$cscArgs = @(
    "/nologo",
    "/target:exe",
    "/optimize+",
    "/utf8output",
    "/reference:System.IO.Compression.FileSystem.dll",
    "/out:$OutExe"
)
if (Test-Path $IconFile) {
    $cscArgs += "/win32icon:$IconFile"
}
$cscArgs += $SrcFile

Write-Host "Building $OutExe using $Csc..." -ForegroundColor Cyan
& $Csc @cscArgs
if ($LASTEXITCODE -ne 0) {
    throw "csc.exe compilation failed with exit code $LASTEXITCODE"
}

Write-Host "Successfully built: $OutExe" -ForegroundColor Green
