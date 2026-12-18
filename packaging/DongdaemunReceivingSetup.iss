; Inno Setup wrapper for Portable ZIP (A안).
; Build: open in Inno Setup Compiler, or:
;   ISCC.exe packaging\DongdaemunReceivingSetup.iss
;
; Before compile, set MyZipSource to a verified portable zip path
; (run packaging\verify-portable-zip.ps1 first — must PASS).

#define MyAppName "동대문 사입입고 Local Agent"
#define MyAppVersion "0.2.2"
#define MyAppPublisher "Byelle"
#define MyAppExeName "start-agent.bat"
; Update this path to the audited portable zip before building Setup.exe
; Portable zip must pass packaging\verify-portable-app-modules.ps1 (all backend/app/*.py == repo).
#define MyZipSource "..\dist\DongdaemunReceiving-offline-portable-win-x64-v0.2.2.zip"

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
; Never delete user storage on uninstall/upgrade of files we don't own under storage\
CloseApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
; Ship the portable zip; install.ps1 extracts/configures without touching existing storage on update.
Source: "{#MyZipSource}"; DestDir: "{app}\package"; DestName: "portable.zip"; Flags: ignoreversion
Source: "install-from-setup.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "show-pairing-code.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "show-pairing-code.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "start-agent.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "verify-agent-install.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "repair-setup-extract.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "FIX-AGENT-NOW.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "FIX-AGENT-NOW.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "TOKEN_STORAGE.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; Targets are shipped in [Files] so shortcuts never open Windows "찾아보기" if Run is slow/fails mid-way.
Name: "{autodesktop}\동대문 사입입고 Agent"; Filename: "{app}\start-agent.bat"; WorkingDir: "{app}"
Name: "{autodesktop}\동대문 사입입고 연결코드"; Filename: "{app}\show-pairing-code.bat"; WorkingDir: "{app}"
Name: "{autodesktop}\동대문 사입입고 설치복구"; Filename: "{app}\FIX-AGENT-NOW.cmd"; WorkingDir: "{app}"
Name: "{group}\동대문 사입입고 Agent"; Filename: "{app}\start-agent.bat"; WorkingDir: "{app}"
Name: "{group}\연결 코드"; Filename: "{app}\show-pairing-code.bat"; WorkingDir: "{app}"
Name: "{group}\설치 복구 (Agent)"; Filename: "{app}\FIX-AGENT-NOW.cmd"; WorkingDir: "{app}"

[Run]
; Must finish extracting portable.zip into payload before Agent is usable.
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\install-from-setup.ps1"" -AppDir ""{app}"""; StatusMsg: "프로그램 파일 압축 해제 중 (몇 분 소요, 창을 닫지 마세요)…"; Flags: waituntilterminated
Filename: "{app}\start-agent.bat"; Description: "지금 Local Agent 실행"; Flags: nowait postinstall skipifsilent
