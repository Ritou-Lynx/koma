; Inno Setup script for the Koma Windows installer (per-user install, no admin required).

#ifndef MyAppVersion
#define MyAppVersion "0.1.0"
#endif
#ifndef PayloadDir
#define PayloadDir "..\build\payload"
#endif
#ifndef OutputDir
#define OutputDir "..\build\release"
#endif
#ifndef WebView2Setup
#define WebView2Setup "..\build\tools\MicrosoftEdgeWebview2Setup.exe"
#endif

[Setup]
AppId={{7E4B1C2A-6D3F-4B8E-9C1A-5F2D8A9B3E61}
AppName=Koma
AppVersion={#MyAppVersion}
AppVerName=Koma {#MyAppVersion}
AppPublisher=Ritou-Lynx
AppPublisherURL=https://github.com/Ritou-Lynx/koma
AppSupportURL=https://github.com/Ritou-Lynx/koma/issues
AppUpdatesURL=https://github.com/Ritou-Lynx/koma/releases
DefaultDirName={localappdata}\Programs\Koma
DefaultGroupName=Koma
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename=Koma-Setup-{#MyAppVersion}
SetupIconFile=..\echo.ico
UninstallDisplayIcon={app}\echo.ico
UninstallDisplayName=Koma
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Never let an overwrite install clobber per-machine user config, study data or local media.
; Leading backslash anchors each pattern to the install root (otherwise "media\*" would also
; exclude backend\app\media\*, which is tracked application source).
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Excludes: "\.env,\backend\.data\*,\media\*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#WebView2Setup}"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWebView2

[Icons]
Name: "{autoprograms}\Koma"; Filename: "{app}\runtime\python\pythonw.exe"; Parameters: """{app}\desktop_app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\echo.ico"
Name: "{autodesktop}\Koma"; Filename: "{app}\runtime\python\pythonw.exe"; Parameters: """{app}\desktop_app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\echo.ico"; Tasks: desktopicon
Name: "{autoprograms}\Uninstall Koma"; Filename: "{uninstallexe}"

[Run]
; Rewrite pip console-script launchers so bundled tools (ffsubsync, yt-dlp) point at the installed runtime.
Filename: "{app}\runtime\python\python.exe"; Parameters: """{app}\packaging\fix_entrypoints.py"" ""{app}\runtime\python"""; WorkingDir: "{app}"; StatusMsg: "Finalizing bundled runtime..."; Flags: runhidden waituntilterminated
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "Installing Microsoft Edge WebView2 Runtime..."; Flags: runhidden waituntilterminated; Check: NeedsWebView2
Filename: "{app}\runtime\python\pythonw.exe"; Description: "{cm:LaunchProgram,Koma}"; Parameters: """{app}\desktop_app.py"""; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[Code]
const
  WebView2Client = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function IsWebView2Installed(): Boolean;
begin
  Result :=
    RegKeyExists(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\' + WebView2Client) or
    RegKeyExists(HKLM, 'Software\Microsoft\EdgeUpdate\Clients\' + WebView2Client) or
    RegKeyExists(HKLM, 'Software\WOW6432Node\Microsoft\EdgeUpdate\Clients\' + WebView2Client);
end;

function NeedsWebView2(): Boolean;
begin
  Result := not IsWebView2Installed();
end;
