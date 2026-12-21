; IO - Windows installer (Inno Setup 6).
; Build: packaging\windows\stage.ps1 -Version <v> -Compile
;   (ISCC /DAppVersion=<v> /DStageDir=<staged files> /DOutDir=<dist> io.iss)
;
; Per-user install (no admin) to %LOCALAPPDATA%\Programs\IO. After copying the
; files it runs setup-deps.ps1 in a visible console, which installs Python +
; IO's packages with the bundled uv and - only after asking - Docker Desktop,
; Ollama and the models. "Update & restart" in IO runs this setup with
; /SILENT /RELAUNCH: files are replaced, setup-deps.ps1 -Update re-syncs, IO
; reopens.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef StageDir
  #define StageDir "..\..\build\windows\stage"
#endif
#ifndef OutDir
  #define OutDir "..\..\dist"
#endif

[Setup]
AppId={{6F0B3C55-2D7A-4B8E-9E51-10A5517A0001}
AppName=IO
AppVersion={#AppVersion}
AppVerName=IO {#AppVersion}
AppPublisher=IO
AppPublisherURL=https://github.com/Aashir-Adnan/IO
AppSupportURL=https://github.com/Aashir-Adnan/IO/issues
DefaultDirName={localappdata}\Programs\IO
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutDir}
OutputBaseFilename=IO-{#AppVersion}-windows-x64-setup
SetupIconFile={#StageDir}\assets\io.ico
UninstallDisplayIcon={app}\assets\io.ico
UninstallDisplayName=IO
InfoBeforeFile=downloads.txt
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=no
RestartApplications=no

[Messages]
WelcomeLabel2=This installs IO [ver], a private assistant that runs on this computer.%n%nThe next page lists everything setup downloads, where from, and how big. Third-party software (Docker Desktop, Ollama) is only installed if you say yes.

[Tasks]
Name: desktopicon; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: docker; Description: "If Docker Desktop is missing, offer to install it (winget; admin rights, ~600 MB; asked again)"; GroupDescription: "Third-party software (only if missing):"
Name: ollama; Description: "If Ollama is missing, offer to install it (ollama.com, ~1 GB; asked again)"; GroupDescription: "Third-party software (only if missing):"
Name: model; Description: "Download the local AI model now (2.5 GB)"; GroupDescription: "Downloads (otherwise later):"
Name: extras; Description: "Download the memory-search and voice models now (~580 MB)"; GroupDescription: "Downloads (otherwise later):"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[InstallDelete]
; an update replaces the source tree wholesale (no stale modules), keeps
; .venv, python\, config.local.toml and install.json
Type: filesandordirs; Name: "{app}\io_assistant"
Type: filesandordirs; Name: "{app}\frontend"

[Icons]
Name: "{autoprograms}\IO"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m io_assistant.app_entry"; WorkingDir: "{app}"; IconFilename: "{app}\assets\io.ico"; Comment: "Your private assistant"
Name: "{autodesktop}\IO"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m io_assistant.app_entry"; WorkingDir: "{app}"; IconFilename: "{app}\assets\io.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m io_assistant.app_entry"; WorkingDir: "{app}"; Description: "Open IO"; Flags: postinstall nowait skipifsilent
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m io_assistant.app_entry"; WorkingDir: "{app}"; Flags: nowait; Check: IsRelaunch

[UninstallDelete]
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\io_assistant"
Type: filesandordirs; Name: "{app}\frontend"
Type: files; Name: "{app}\install.json"

[Code]
function HasSwitch(const S: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), S) = 0 then
      Result := True;
end;

function IsRelaunch: Boolean;
begin
  Result := HasSwitch('/RELAUNCH');
end;

function DepsArgs: String;
begin
  Result := '';
  if WizardSilent then
  begin
    Result := ' -Update';
    Exit;
  end;
  if WizardIsTaskSelected('docker') then Result := Result + ' -InstallDocker';
  if WizardIsTaskSelected('ollama') then Result := Result + ' -InstallOllama';
  if WizardIsTaskSelected('model') then Result := Result + ' -PullModel';
  if WizardIsTaskSelected('extras') then Result := Result + ' -Extras';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Params: String;
  Show: Integer;
begin
  if CurStep <> ssPostInstall then Exit;
  Params := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\setup-deps.ps1') +
            '" -AppDir "' + ExpandConstant('{app}') + '"' + DepsArgs;
  if WizardSilent then Show := SW_SHOWMINIMIZED else Show := SW_SHOW;
  WizardForm.StatusLabel.Caption := 'Setting up Python and IO''s dependencies (see the console window)...';
  if not Exec('powershell.exe', Params, ExpandConstant('{app}'), Show, ewWaitUntilTerminated, ResultCode) then
    MsgBox('Could not start the dependency setup (PowerShell).', mbError, MB_OK)
  else if (ResultCode <> 0) and not WizardSilent then
    MsgBox('Installing IO''s Python environment failed. Check your internet connection and run this setup again.' + #13#10#13#10 +
           'Log: ' + ExpandConstant('{%USERPROFILE}\.local\share\io\setup.log'), mbError, MB_OK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
  DataDir: String;
begin
  if CurUninstallStep <> usPostUninstall then Exit;
  DataDir := ExpandConstant('{%USERPROFILE}\.local\share\io');
  if UninstallSilent then Exit;
  if MsgBox('Also delete your IO data?' + #13#10#13#10 +
            'This removes IO''s database (the Docker volume "io_pgdata"), downloaded models and backups in ' +
            DataDir + '. It cannot be undone.' + #13#10#13#10 +
            'Docker Desktop and Ollama stay installed either way.',
            mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
  begin
    // compose project "io": container io-db-1, volume io_io_pgdata
    Exec('docker', 'rm -f io-db-1 io-searxng-1', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Exec('docker', 'volume rm io_io_pgdata', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    DelTree(DataDir, True, True, True);
  end;
end;
