#define MyVersion "0.2.6"
[Setup]
AppId=Alannahubba.DontBuyMic
AppName=DontBuyMic
AppVersion={#MyVersion}
VersionInfoVersion={#MyVersion}.0
AppPublisher=Alannahubba
AppPublisherURL=https://github.com/Alannahubba/DontBuyMic
DefaultDirName={localappdata}\Programs\DontBuyMic
DefaultGroupName=DontBuyMic
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
MinVersion=10.0
DisableProgramGroupPage=yes
DisableDirPage=yes
SetupIconFile=..\assets\DontBuyMic.ico
UninstallDisplayIcon={app}\DontBuyMic.exe
WizardStyle=modern
Compression=lzma2/normal
SolidCompression=yes
OutputDir=..\build\release-026
OutputBaseFilename=DontBuyMic_Setup
AppMutex=Local\DontBuyMic.SingleInstance.Mutex
SetupMutex=Local\DontBuyMic.Setup
CloseApplications=no
RestartApplications=no
ChangesAssociations=no
InfoBeforeFile=notice.txt
[Languages]
Name: "ko"; MessagesFile: "compiler:Languages\Korean.isl"
[Tasks]
Name: "desktop"; Description: "바탕 화면에 바로가기 만들기"
Name: "cable"; Description: "PC 마이크 모드용 VB-CABLE 설치 (이미 설치된 경우 건너뜀)"
[Files]
Source: "..\build\release-026\DontBuyMic.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\assets\DontBuyMic.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\tools\adb\NOTICE.txt"; DestDir: "{app}"; DestName: "ADB-NOTICE.txt"; Flags: ignoreversion
Source: "notice.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\build\vb46\driver\*"; DestDir: "{tmp}\VB46"; Flags: recursesubdirs deleteafterinstall; Tasks: cable; Check: NeedCable
[Icons]
Name: "{group}\DontBuyMic"; Filename: "{app}\DontBuyMic.exe"; IconFilename: "{app}\DontBuyMic.ico"
Name: "{userdesktop}\DontBuyMic"; Filename: "{app}\DontBuyMic.exe"; IconFilename: "{app}\DontBuyMic.ico"; Tasks: desktop
Name: "{group}\DontBuyMic 제거"; Filename: "{uninstallexe}"
Name: "{group}\VB-CABLE 안내"; Filename: "{app}\notice.txt"
[Run]
Filename: "{app}\DontBuyMic.exe"; Description: "DontBuyMic 실행"; Flags: postinstall nowait skipifsilent
[Code]
var
  Checked, Missing, RestartForCable: Boolean;

function CablePresent: Boolean;
var
  Locator, WMI, Rows: Variant;
  Names: TArrayOfString;
  I: Integer;
  Key, Value: String;
begin
  Result := False;
  Key := 'SYSTEM\CurrentControlSet\Control\Class\{4d36e96c-e325-11ce-bfc1-08002be10318}\';
  if RegGetSubkeyNames(HKLM, Key, Names) then
    for I := 0 to GetArrayLength(Names)-1 do
      if RegQueryStringValue(HKLM, Key + Names[I], 'DriverDesc', Value) then
        if CompareText(Value, 'VB-Audio Virtual Cable') = 0 then begin
          Result := True;
          Exit;
        end;
  Locator := CreateOleObject('WbemScripting.SWbemLocator');
  WMI := Locator.ConnectServer('.', 'root\CIMV2');
  Rows := WMI.ExecQuery('SELECT Name FROM Win32_SoundDevice WHERE Name = ''VB-Audio Virtual Cable''');
  Result := Rows.Count > 0;
end;

procedure WarnCable(MessageText: String);
begin
  Log('VB-CABLE: ' + MessageText);
  SuppressibleMsgBox(MessageText + #13#10 + '스피커 모드는 사용할 수 있습니다. PC 마이크 모드는 https://vb-audio.com/Cable/ 에서 드라이버를 확인하세요.', mbInformation, MB_OK, IDOK);
end;

function NeedCable: Boolean;
begin
  if not Checked then begin
    Checked := True;
    try
      Missing := not CablePresent;
      if not Missing then Log('VB-CABLE already installed. Skipping driver.');
    except
      Missing := False;
      WarnCable('장치 조회에 실패하여 중복 설치 방지를 위해 드라이버 설치를 건너뛰었습니다.');
    end;
  end;
  Result := Missing;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code, I: Integer;
  Folder: String;
begin
  if CurStep <> ssPostInstall then Exit;
  if not WizardIsTaskSelected('cable') then Exit;
  if not NeedCable then Exit;
  Folder := ExpandConstant('{tmp}\VB46');
  try
    if CablePresent then Exit;
    if not ShellExec('runas', Folder + '\VBCABLE_Setup_x64.exe', '-i -h', Folder, SW_SHOWNORMAL, ewWaitUntilTerminated, Code) then begin
      WarnCable('드라이버 관리자 실행 실패 (' + IntToStr(Code) + ') ' + SysErrorMessage(Code));
      Exit;
    end;
    Log('VB-CABLE setup exit=' + IntToStr(Code));
    for I := 1 to 8 do begin
      if CablePresent then begin
        RestartForCable := True;
        Exit;
      end;
      Sleep(750);
    end;
    WarnCable('드라이버 등록을 확인하지 못했습니다. 설치 종료 코드 ' + IntToStr(Code) + '. PC를 재시작한 뒤 장치를 확인하세요.');
  except
    WarnCable('드라이버 확인 오류 ' + GetExceptionMessage);
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and RestartForCable then
    WizardForm.FinishedLabel.Caption := 'VB-CABLE 설치 완료. 작업을 저장한 다음 PC를 다시 시작하세요.';
end;

