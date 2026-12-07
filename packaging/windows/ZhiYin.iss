; Inno Setup script for ZhiYin
; Build x64:   iscc.exe /DArch=x64 /DMyAppVersion=1.0.0-beta packaging\windows\ZhiYin.iss
; Build arm64: iscc.exe /DArch=arm64 /DMyAppVersion=1.0.0-beta packaging\windows\ZhiYin.iss
; Produces: dist\ZhiYin-v<ver>-win-<arch>-setup.exe

#define MyAppName "ZhiYin"
#ifndef MyAppVersion
  #define MyAppVersion "1.0.0-beta"
#endif
#ifndef Arch
  #define Arch "x64"
#endif
#define MyAppPublisher "ZhiYin"
#define MyAppURL "https://github.com/Xavier05273/ZhiYin"
#define RepoRoot "..\.."

[Setup]
AppId={{8E4A7C21-5F3B-4A9E-9D12-6B8F4C1E3A77}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={localappdata}\Programs\ZhiYin
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
PrivilegesRequired=admin
OutputDir={#RepoRoot}\dist
OutputBaseFilename=ZhiYin-v{#MyAppVersion}-win-{#Arch}-setup
SetupIconFile={#RepoRoot}\pime_plugin\icon.ico
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
#if Arch == "arm64"
ArchitecturesAllowed=arm64
ArchitecturesInstallIn64BitMode=arm64
#else
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#RepoRoot}\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#RepoRoot}\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#RepoRoot}\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#RepoRoot}\ime_engine\*"; DestDir: "{app}\ime_engine"; Excludes: "__pycache__,*.pyc,*.pyo"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RepoRoot}\pime_plugin\*"; DestDir: "{app}\pime_plugin"; Excludes: "__pycache__,*.pyc,daemon_config.json"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RepoRoot}\models\*"; DestDir: "{app}\models"; Excludes: "user_memory.db*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RepoRoot}\scripts\*"; DestDir: "{app}\scripts"; Excludes: "__pycache__,*.pyc"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RepoRoot}\installers\windows_installer\install.ps1"; DestDir: "{app}\installers\windows_installer"; Flags: ignoreversion
Source: "{#RepoRoot}\installers\windows_installer\install.bat"; DestDir: "{app}\installers\windows_installer"; Flags: ignoreversion
Source: "{#RepoRoot}\installers\windows_installer\uninstall.ps1"; DestDir: "{app}\installers\windows_installer"; Flags: ignoreversion

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\installers\windows_installer\install.ps1"" -NoPause"; StatusMsg: "正在設定 Python 環境、下載模型並註冊 PIME 輸入法..."; Flags: runhidden waituntilterminated

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\installers\windows_installer\uninstall.ps1"""; Flags: runhidden waituntilterminated; RunOnceId: "ZhiYinUninstall"
