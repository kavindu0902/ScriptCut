; Per-user ScriptCut installer. No admin prompt.
; AppVersion is passed by build.py as /DAppVersion=...

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

#define AppName "ScriptCut"
#define AppPublisher "ScriptCut"
#define AppExeName "ScriptCut.exe"

[Setup]
AppId={{B7E4C2A1-9D58-4F30-A6C1-5E8B0D3F7A12}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\ScriptCut
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ScriptCut-Setup-{#AppVersion}
SetupIconFile=..\assets\scriptcut.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=yes
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "..\dist\ScriptCut\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon; IconFilename: "{app}\{#AppExeName}"

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Open ScriptCut"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Leave %USERPROFILE%\ScriptCut projects, models, and logs in place.
Type: filesandordirs; Name: "{app}"
