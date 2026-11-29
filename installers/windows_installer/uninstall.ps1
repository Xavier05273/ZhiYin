# Neural Bopomofo IME Windows Uninstaller
$ErrorActionPreference = "Stop"

$currentPrincipal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $currentPrincipal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell.exe -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`"" -Verb RunAs -Wait
    exit $LASTEXITCODE
}

foreach ($candidate in @("C:\Program Files (x86)\PIME", "C:\Program Files\PIME")) {
    $target = Join-Path $candidate "python\input_methods\neural_bopomofo"
    if (Test-Path $target) {
        Get-Process -Name "PIMELauncher" -ErrorAction SilentlyContinue | Stop-Process -Force
        foreach ($arch in @("x86", "x64")) {
            $dll = Join-Path $candidate "$arch\PIMETextService.dll"
            if (Test-Path $dll) {
                Start-Process -FilePath "regsvr32.exe" -ArgumentList "/s /u `"$dll`"" -Wait
            }
        }
        Remove-Item -Path $target -Recurse -Force
        foreach ($arch in @("x86", "x64")) {
            $dll = Join-Path $candidate "$arch\PIMETextService.dll"
            if (Test-Path $dll) {
                Start-Process -FilePath "regsvr32.exe" -ArgumentList "/s `"$dll`"" -Wait
            }
        }
        $launcher = Join-Path $candidate "PIMELauncher.exe"
        if (Test-Path $launcher) {
            Start-Process -FilePath $launcher
        }
        Write-Host "Uninstalled Neural Bopomofo from $candidate." -ForegroundColor Green
    }
}
