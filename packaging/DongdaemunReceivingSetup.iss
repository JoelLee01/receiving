; Inno Setup wrapper for Portable ZIP.
; Build: ISCC.exe packaging\DongdaemunReceivingSetup.iss

#define MyAppName "동대문 사입입고 Local Agent"
#define MyAppVersion "0.2.10"
#define MyAppPublisher "Byelle"
#define MyAppExeName "start-agent.bat"
#define MyZipSource "..\dist\DongdaemunReceiving-offline-portable-win-x64-v0.2.14.zip"

[Setup]
AppId={{A7C3E9F1-4B2D-4E8A-9C11-0D5F2A6B8E01}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\DongdaemunReceiving
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=DongdaemunReceivingSetup
Compression=lzma
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
; Per-user install starts the Agent, which must follow the storage junction.
; Inno Setup 6.7 RedirectionGuard is inherited when PrivilegesRequired=lowest
; and blocks junctions created by this non-elevated Setup (WinError 448).
RedirectionGuard=no
CloseApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#MyZipSource}"; DestDir: "{app}\package"; DestName: "portable.zip"; Flags: ignoreversion
Source: "install-from-setup.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "agent-common.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "update-agent.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "show-pairing-code.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "show-pairing-code.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "start-agent.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "verify-agent-install.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "FIX-AGENT-NOW.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "FIX-AGENT-NOW.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "TOKEN_STORAGE.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autodesktop}\동대문 사입입고 Agent"; Filename: "{app}\start-agent.bat"; WorkingDir: "{app}"
Name: "{autodesktop}\동대문 사입입고 연결코드"; Filename: "{app}\show-pairing-code.bat"; WorkingDir: "{app}"
Name: "{autodesktop}\동대문 사입입고 설치복구"; Filename: "{app}\FIX-AGENT-NOW.cmd"; WorkingDir: "{app}"
Name: "{group}\동대문 사입입고 Agent"; Filename: "{app}\start-agent.bat"; WorkingDir: "{app}"
Name: "{group}\연결 코드"; Filename: "{app}\show-pairing-code.bat"; WorkingDir: "{app}"
Name: "{group}\설치 복구 (Agent)"; Filename: "{app}\FIX-AGENT-NOW.cmd"; WorkingDir: "{app}"

[Run]
Filename: "{app}\start-agent.bat"; Description: "지금 Local Agent 실행"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  AppDir: String;
  LogPath: String;
  FailPath: String;
  FailText: AnsiString;
begin
  if CurStep = ssPostInstall then
  begin
    AppDir := ExpandConstant('{app}');
    LogPath := AppDir + '\logs\install-from-setup.log';
    if not FileExists(LogPath) then
      LogPath := AppDir + '\install-from-setup.log';
    WizardForm.StatusLabel.Caption := '프로그램 파일 압축 해제 및 Agent 시작 중 (몇 분 소요)…';
    if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
      '-NoProfile -ExecutionPolicy Bypass -File "' + AppDir + '\install-from-setup.ps1" -AppDir "' + AppDir + '"',
      '', SW_SHOW, ewWaitUntilTerminated, ResultCode) then
    begin
      MsgBox('설치 스크립트를 실행하지 못했습니다.', mbError, MB_OK);
      Abort;
    end;
    if ResultCode <> 0 then
    begin
      FailPath := AppDir + '\logs\last-fail.txt';
      FailText := '';
      if FileExists(FailPath) then
        LoadStringFromFile(FailPath, FailText);
      if FailText = '' then
        FailText := 'stage=unknown'#13#10'code=' + IntToStr(ResultCode) + #13#10'path=' + AppDir + #13#10'message=설치 스크립트가 실패 내용을 남기지 못했습니다.';
      MsgBox('설치가 완료되지 않았습니다.'#13#10#13#10 + FailText + #13#10#13#10'로그: ' + LogPath + #13#10'바탕화면: DongdaemunReceiving-install-fail.txt', mbError, MB_OK);
      Abort;
    end;
  end;
end;
