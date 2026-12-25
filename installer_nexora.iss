; Inno Setup Script for Nexora POS — Homeopathic Edition
; Builds a proper Windows Setup Wizard (Program Files, Start Menu, Desktop Icon,
; Add/Remove Programs registration, automatic cleanup of old running instances,
; and clean non-elevated post-install launch so the app window always appears).

#define MyAppName "Nexora Homeopathic POS"
#define MyAppVersion "3.6"
#define MyAppPublisher "Nexora POS"
#define MyAppExeName "Nexora_Hemopathic_v3.6.exe"
#define MyAppFolder "Nexora_Hemopathic_v3.6"

[Setup]
AppId={{8C3A9E2B-4F1D-4D87-A9C4-7B9E21C6F001}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableDirPage=no
DisableProgramGroupPage=no
DisableReadyPage=no
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=assets\app-icon.ico
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\app-icon.ico
OutputDir=dist_installer
OutputBaseFilename=Nexora_Hemopathic_v3.6_Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
; Checked by default so the user immediately gets a Desktop shortcut like standard Windows software
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; Package the fast --onedir build so the installed app starts instantly without temp extraction locks
Source: "dist\{#MyAppFolder}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "assets\app-icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\app-icon.ico"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\app-icon.ico"; Tasks: desktopicon

[Run]
; CRITICAL: runasoriginaluser launches the app as the logged-in user (not elevated Admin),
; so the Edge/Chrome app window always appears cleanly right after clicking Finish.
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Code]
procedure KillRunningNexora();
var
  ResultCode: Integer;
begin
  // Cleanly terminate any old/stuck Nexora background processes before install/uninstall
  // so Windows never shows a "File In Use" error.
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM Nexora_Hemopathic*.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM NexoraPOS_Homeopathic_Edition.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    KillRunningNexora();
  end;
end;

function InitializeUninstall(): Boolean;
begin
  KillRunningNexora();
  Result := True;
end;
