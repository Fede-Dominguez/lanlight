; Inno Setup script for LAN Light (per-user install, no admin needed).
;   iscc /DAppVersion=1.1.0 packaging\windows\installer.iss
; Expects the PyInstaller output in dist\LANLight (see build.py).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define Root "..\.."

[Setup]
AppId={{6B7E2C1A-4F0D-4E8B-9C55-1A2B3C4D5E6F}
AppName=LAN Light
AppVersion={#AppVersion}
AppVerName=LAN Light {#AppVersion}
AppPublisher=Fede Dominguez
AppPublisherURL=https://github.com/Fede-Dominguez/lanlight
AppSupportURL=https://github.com/Fede-Dominguez/lanlight/issues
DefaultDirName={localappdata}\Programs\LAN Light
DefaultGroupName=LAN Light
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#Root}\dist
OutputBaseFilename=LANLight-Setup-{#AppVersion}
SetupIconFile={#Root}\build\windows\lanlight.ico
UninstallDisplayIcon={app}\LANLight.exe
LicenseFile={#Root}\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
AppMutex=LANLightRunning

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Iniciar LAN Light con Windows (en la bandeja)"; GroupDescription: "Opciones:"; Flags: unchecked

[Files]
Source: "{#Root}\dist\LANLight\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\LAN Light"; Filename: "{app}\LANLight.exe"
Name: "{group}\Desinstalar LAN Light"; Filename: "{uninstallexe}"
Name: "{autodesktop}\LAN Light"; Filename: "{app}\LANLight.exe"; Tasks: desktopicon

[Registry]
; same value the panel's "Start with Windows" checkbox writes
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "LAN Light"; ValueData: """{app}\LANLight.exe"" --tray"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{app}\LANLight.exe"; Description: "{cm:LaunchProgram,LAN Light}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  { the checkbox in the panel may have added it even if the task wasn't picked }
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'LAN Light');
end;
