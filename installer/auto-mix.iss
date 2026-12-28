; Inno Setup script for the 0.05 AUTO MIX Windows installer. Run by installer/build.ps1.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{B7A5D0C2-3F4E-4C1B-8E57-005A0D31C505}
AppName=0.05 AUTO MIX
AppVersion={#AppVersion}
AppPublisher=0.05
DefaultDirName={autopf}\0.05 AUTO MIX
DisableProgramGroupPage=yes
DefaultGroupName=0.05 AUTO MIX
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=0.05-AUTO-MIX-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\0.05 AUTO MIX.exe
SetupIconFile=icon.ico
CloseApplications=yes
; presets and settings live in %LOCALAPPDATA%\0.05 AUTO MIX. Upgrading or uninstalling leaves them alone.

[Tasks]
Name: "desktopicon"; Description: "Desktop shortcut"
Name: "firewall"; Description: "Let the 24R's meters and the band's tablet through Windows Firewall (this app only, local network only)"
Name: "claude"; Description: "Let Claude on this PC read the mix (it can't change anything)"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\auto-mix\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\0.05 AUTO MIX"; Filename: "{app}\0.05 AUTO MIX.exe"; WorkingDir: "{app}"
Name: "{group}\0.05 AUTO MIX (pretend desk)"; Filename: "{app}\0.05 AUTO MIX.exe"; Parameters: "--sim --port 8766"; WorkingDir: "{app}"
Name: "{group}\Uninstall 0.05 AUTO MIX"; Filename: "{uninstallexe}"
Name: "{autodesktop}\0.05 AUTO MIX"; Filename: "{app}\0.05 AUTO MIX.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
; remove first, so reinstalling doesn't leave two
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""0.05 AUTO MIX"""; Flags: runhidden; Tasks: firewall
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""0.05 AUTO MIX"" dir=in action=allow protocol=UDP remoteip=localsubnet program=""{app}\0.05 AUTO MIX.exe"" enable=yes profile=any"; Flags: runhidden; StatusMsg: "Letting the 24R's meters through the firewall..."; Tasks: firewall
; the band's tablet. Nothing listens there until it's turned on in the app
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""0.05 AUTO MIX"" dir=in action=allow protocol=TCP localport=8766 remoteip=localsubnet program=""{app}\0.05 AUTO MIX.exe"" enable=yes profile=any"; Flags: runhidden; Tasks: firewall
Filename: "{app}\auto-mix.exe"; Parameters: "claude-setup"; Flags: runhidden runasoriginaluser; StatusMsg: "Adding it to Claude..."; Tasks: claude
Filename: "{app}\0.05 AUTO MIX.exe"; Description: "Open 0.05 AUTO MIX now"; Flags: postinstall nowait skipifsilent
; after an update from inside the app
Filename: "{app}\0.05 AUTO MIX.exe"; Flags: nowait runasoriginaluser; Check: Updating

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""0.05 AUTO MIX"""; Flags: runhidden; RunOnceId: "firewall"
Filename: "{app}\auto-mix.exe"; Parameters: "claude-remove"; Flags: runhidden; RunOnceId: "claude"

[Code]
{ started by the app itself, see auto_mix/update.py }
function Updating(): Boolean;
begin
  Result := ExpandConstant('{param:update|0}') = '1';
end;

function InitializeSetup(): Boolean;
begin
  { runs once Windows has had its Yes: tells the app it can close }
  if Updating() then
    CreateMutex('0.05AutoMixUpdate');
  Result := True;
end;

{ Claude keeps copies of auto-mix.exe running with "mcp". They have no window, so Windows can't ask them to close, and
  Setup can freeze trying. They hold nothing worth saving, so they're ended. The app itself is never ended here. }
procedure EndClaudesCopies();
var
  Found, One: Variant;
  I: Integer;
  Line, Path: String;
begin
  try
    Found := CreateOleObject('WbemScripting.SWbemLocator');
    Found := Found.ConnectServer('.', 'root\cimv2');
    Found := Found.ExecQuery('SELECT * FROM Win32_Process WHERE Name = "auto-mix.exe"');
    for I := 0 to Found.Count - 1 do begin
      One := Found.ItemIndex(I);
      if VarIsNull(One.CommandLine) or VarIsNull(One.ExecutablePath) then
        continue;
      Line := One.CommandLine;
      Line := Trim(Line);
      Path := One.ExecutablePath;
      if (Copy(Line, Length(Line) - 3, 4) = ' mcp') and (CompareText(Path, ExpandConstant('{app}\auto-mix.exe')) = 0) then begin
        Log('Ending a copy that Claude had running');
        One.Terminate();
        Sleep(500);  { its files are let go just after }
      end;
    end;
  except
    Log('Could not look for copies that Claude has running: ' + GetExceptionMessage);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    EndClaudesCopies();
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  I: Integer;
begin
  EndClaudesCopies();
  Result := '';
  if not Updating() then
    exit;
  for I := 1 to 60 do begin
    if not CheckForMutexes('0.05AutoMixClosing') then
      exit;
    Sleep(500);
  end;
  Result := '0.05 AUTO MIX is still open. Close it and try again.';
end;
