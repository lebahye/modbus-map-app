; Per-user installer. Does not ask for an administrator password.
; Surveys live in %APPDATA%\ModbusMAP. Uninstall does not delete that folder.

#define MyAppName "Modbus MAP"
#define MyAppVersion "1.2.2"
#define MyAppExeName "ModbusMAP.exe"

[Setup]
AppId={{8F4E2C1A-6B7D-4E9A-9C3F-1A2B3C4D5E6F}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
DefaultDirName={localappdata}\ModbusMAP
DefaultGroupName=Modbus MAP
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableWelcomePage=no
OutputDir=..\release-out
OutputBaseFilename=ModbusMAP-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
CloseApplications=no
RestartApplications=no
WizardStyle=modern

[Messages]
WelcomeLabel2=This installs Modbus MAP for you only. It does not need an administrator password. Your surveys stay in your personal AppData folder and are kept if you uninstall.

[Files]
Source: "..\dist\ModbusMAP.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Modbus MAP"; Filename: "{app}\{#MyAppExeName}"; Comment: "Open the Modbus MAP survey"
Name: "{userdesktop}\Modbus MAP"; Filename: "{app}\{#MyAppExeName}"; Comment: "Open the Modbus MAP survey"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Open Modbus MAP"; Flags: nowait postinstall skipifsilent
