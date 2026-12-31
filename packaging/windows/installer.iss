; Inno Setup 6 installer script for GPT-Full-Exporter (Windows) - optional, future phase.
; NOTE: 0.4.0 ships the portable build only (per owner request). This script is kept for a later phase;
; packaging\windows\build_windows.ps1 does NOT invoke Inno Setup and produces no installer.
; Build later after build_windows.ps1 has produced the signed executables, then sign the setup EXE separately.
; Example:
;   iscc /DMyAppVersion=0.4.0 /DMyDistDir=.private\dist /DMyOutputDir=.private\dist packaging\windows\installer.iss
#ifndef MyAppVersion
  #define MyAppVersion "0.4.0"
#endif
#ifndef MyDistDir
  #define MyDistDir "..\..\.private\dist"
#endif
#ifndef MyOutputDir
  #define MyOutputDir "..\..\.private\dist"
#endif

[Setup]
AppId={{8E8F6B2A-7C1D-4E0C-9C6E-5D5F0A2B9C11}
AppName=GPT-Full-Exporter
AppVersion={#MyAppVersion}
AppPublisher=GPT-Full-Exporter contributors
AppPublisherURL=https://github.com/solcoteh/GPT-Full-Exporter
DefaultDirName={autopf}\GPT-Full-Exporter
DefaultGroupName=GPT-Full-Exporter
DisableProgramGroupPage=yes
OutputDir={#MyOutputDir}
OutputBaseFilename=GPT-Full-Exporter-Setup-{#MyAppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
UninstallDisplayName=GPT-Full-Exporter
LicenseFile=
InfoBeforeFile=

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut for the GUI"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "addtopath"; Description: "Add the CLI to the user PATH"; GroupDescription: "Command line:"; Flags: unchecked

[Files]
Source: "{#MyDistDir}\gpt-full-exporter.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#MyDistDir}\gpt-full-exporter-gui.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#MyDistDir}\GPT-Full-Exporter-portable\README.txt"; DestDir: "{app}"; Flags: ignoreversion isreadme

[Icons]
Name: "{autoprograms}\GPT-Full-Exporter GUI"; Filename: "{app}\gpt-full-exporter-gui.exe"
Name: "{autodesktop}\GPT-Full-Exporter GUI"; Filename: "{app}\gpt-full-exporter-gui.exe"; Tasks: desktopicon
Name: "{autoprograms}\GPT-Full-Exporter README"; Filename: "{app}\README.txt"

[Run]
Filename: "{app}\gpt-full-exporter-gui.exe"; Description: "Launch GPT-Full-Exporter GUI"; Flags: nowait postinstall skipifsilent

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Check: NeedsAddPath('{app}'); Tasks: addtopath

[Code]
function NeedsAddPath(Param: string): boolean;
var
  OrigPath: string;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', OrigPath) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + ExpandConstant(Param) + ';', ';' + OrigPath + ';') = 0;
end;
