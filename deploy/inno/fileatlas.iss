; Windows 安裝程式（M16，D44）：由 src/scripts/build_exe.py --installer 呼叫 ISCC 編譯，不要單獨編譯。
; 單一使用者安裝、不需要系統管理員；設定與資料都在 {localappdata}\fileatlas（不是攜帶模式），升級與移除都不會動到。
;
; 命令列定義：AppVersion、NumericVersion（檔案版本資訊只接受數字）、SourceDir（PyInstaller 的 onedir）、OutputDir、OutputName

#ifndef AppVersion
  #error 請用 src/scripts/build_exe.py --installer 建置
#endif
; 與 fileatlas.config 的 config_dir()、data_dir() 相同：platformdirs 在 Windows 上兩者都是 LOCALAPPDATA 底下這個資料夾
#define DataDir "{localappdata}\fileatlas"

[Setup]
; AppId 不能改：升級與移除都靠它找到既有安裝
AppId={{6D0B5C0E-3E0A-4B7B-9C51-0F6A2B8D7E44}
AppName=FileAtlas
AppVersion={#AppVersion}
AppPublisher=HoDZadkiel
VersionInfoVersion={#NumericVersion}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DefaultDirName={localappdata}\Programs\FileAtlas
; 使用前須知與免責說明：要選「我同意」才能繼續（安靜安裝不顯示）
LicenseFile=disclaimer.txt
; 第一次安裝可以選位置；升級也顯示這一頁，但不能改（見 [Code] 的 InitializeWizard）
DisableDirPage=no
; 已存在的資料夾由 [Code] 的 DirProblem 檢查：不是空的、也不是 FileAtlas 就不能用
DirExistsWarning=no
; 常駐在登入時啟動，網路磁碟可能還沒連上
AllowNetworkDrive=no
AllowUNCPath=no
AlwaysShowDirOnReadyPage=yes
DisableProgramGroupPage=yes
; 附加工作每次都從不勾選開始：使用者可能已經在設定 App 停用常駐，升級時不能自動開回來
UsePreviousTasks=no
; 執行中的行程由下面的 [Code] 依路徑結束，不用 Restart Manager
CloseApplications=no
UninstallDisplayName=FileAtlas
UninstallDisplayIcon={app}\fileatlasw.exe
WizardStyle=modern
; 圖示由 src/scripts/make_icons.py 產生
SetupIconFile=..\pyinstaller\fileatlas.ico
WizardImageFile=wizard.bmp
WizardSmallImageFile=wizard-small.bmp
Compression=lzma2/max
SolidCompression=yes
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}

[Languages]
Name: "zh_tw"; MessagesFile: "compiler:Default.isl,ChineseTraditional.isl"

[Messages]
FinishedLabel=FileAtlas 已安裝完成。%n%n下一步：從開始功能表開啟「FileAtlas 設定」，加入要掃描的資料夾、啟動服務、建立 API key%n進階設定：%LOCALAPPDATA%\fileatlas\fileatlas.yaml%n%n【試用版】請先用不重要的小資料夾試用，不要指定整顆磁碟（例如 D:\）或整個使用者資料夾；重要檔案請先備份。
FinishedLabelNoIcons=FileAtlas 已安裝完成。%n%n【試用版】請先用不重要的小資料夾試用，不要指定整顆磁碟（例如 D:\）或整個使用者資料夾；重要檔案請先備份。
UninstalledAll=%1 已移除。%n%n以下項目不會自動處理：%n・Claude Desktop 等程式的 MCP 設定中指向 fileatlas.exe 的項目%n・曾經允許的防火牆規則（刪除需要系統管理員）%n・被掃描資料夾裡的 .fileatlasdelete

[Tasks]
Name: "desktopicon"; Description: "在桌面建立「FileAtlas 設定」捷徑"; Flags: unchecked
Name: "resident"; Description: "登入時自動啟動 FileAtlas 服務（之後可在「FileAtlas 設定」切換）"; Flags: unchecked; Check: ResidentNotInstalledHere

[Files]
; portable 標記、以及在 onedir 裡試跑留下的設定與資料都不能帶進安裝版
Source: "{#SourceDir}\*"; DestDir: "{app}"; Excludes: "\portable,\fileatlas.yaml,\data"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "fileatlas.yaml"; DestDir: "{#DataDir}"; Flags: onlyifdoesntexist uninsneveruninstall

[UninstallDelete]
; 升級完成後刪不掉的舊版備份（見 [Code] 的 BackUpOldVersion）
Type: filesandordirs; Name: "{app}\_internal.old"
Type: files; Name: "{app}\fileatlas.exe.old"
Type: files; Name: "{app}\fileatlasw.exe.old"

[Icons]
Name: "{userprograms}\FileAtlas 設定"; Filename: "{app}\fileatlasw.exe"; Parameters: "app"; WorkingDir: "{app}"
Name: "{userdesktop}\FileAtlas 設定"; Filename: "{app}\fileatlasw.exe"; Parameters: "app"; WorkingDir: "{app}"; Tasks: desktopicon
; 安裝程式不改 PATH：從這裡開啟的命令列可以直接執行 fileatlas，不必記安裝位置
Name: "{userprograms}\FileAtlas 命令列"; Filename: "{cmd}"; Parameters: "/k title FileAtlas"; WorkingDir: "{app}"; IconFilename: "{app}\fileatlasw.exe"

[Run]
Filename: "{app}\fileatlasw.exe"; Parameters: "app"; Description: "開啟「FileAtlas 設定」，加入要掃描的資料夾"; Flags: nowait postinstall skipifsilent; Check: IsFirstInstall
Filename: "{app}\fileatlasw.exe"; Parameters: "app"; Description: "{cm:LaunchProgram,FileAtlas 設定}"; Flags: nowait postinstall skipifsilent unchecked; Check: not IsFirstInstall

[Code]
const
  TaskName = 'FileAtlas';  // 與 fileatlas.platform.service.TASK_NAME 相同
  NotifyKey = 'Control Panel\NotifyIconSettings';

var
  RestartTask: Boolean;
  BackedUp: Boolean;
  BackupDir: String;
  FirstInstall: Boolean;

function InstallDir: String;
begin
  if IsUninstaller then
    Result := ExpandConstant('{app}')
  else
    Result := WizardDirValue;  // [Tasks] 的 Check 可能在 {app} 可用之前執行
end;

function InInstallDir(const Path: String): Boolean;
begin
  Result := Pos(Lowercase(AddBackslash(InstallDir)), Lowercase(RemoveQuotes(Path))) = 1;
end;

// ---- 排程工作（D36）。同一個使用者只有一個，可能屬於免安裝 zip：不是指向安裝資料夾的就不能動 ----

function TaskFolder: Variant;
var
  Service: Variant;
begin
  Service := CreateOleObject('Schedule.Service');
  Service.Connect;
  Result := Service.GetFolder('\');
end;

// 沒有這個工作時引發例外
function GetTask: Variant;
var
  Folder: Variant;
begin
  Folder := TaskFolder;
  Result := Folder.GetTask(TaskName);
end;

// 排程工作要執行的程式；沒有這個工作時回傳空字串
function TaskTarget: String;
var
  Task: Variant;
begin
  Result := '';
  try
    Task := GetTask;
    Result := Task.Definition.Actions.Item(1).Path;
  except
    Log('沒有排程工作：' + GetExceptionMessage);
  end;
end;

function ResidentNotInstalledHere: Boolean;
begin
  Result := not InInstallDir(TaskTarget);
end;

function TaskRunning: Boolean;
var
  Task: Variant;
begin
  Result := False;
  try
    Task := GetTask;
    Result := Task.State = 4;  // TASK_STATE_RUNNING
  except
    Log('讀不到排程工作狀態：' + GetExceptionMessage);
  end;
end;

procedure StopTask;
var
  Task: Variant;
begin
  try
    Task := GetTask;
    Task.Stop(0);
  except
    Log('停止排程工作失敗：' + GetExceptionMessage);
  end;
end;

procedure StartTask;
var
  Task: Variant;
begin
  RestartTask := False;
  try
    Task := GetTask;
    Task.Run('');
  except
    SuppressibleMsgBox('無法重新啟動背景服務：' + GetExceptionMessage + #13#10 +
      '下次登入時會自動啟動，也可以在「FileAtlas 設定」查看。', mbError, MB_OK, IDOK);
  end;
end;

// ---- 執行中的行程：只結束安裝資料夾裡的 FileAtlas ----

function EndProcesses(Terminate: Boolean): Integer;
var
  Wmi, Items, Item: Variant;
  I: Integer;
begin
  Result := 0;
  Wmi := CreateOleObject('WbemScripting.SWbemLocator');
  Wmi := Wmi.ConnectServer('.', 'root\cimv2');
  Items := Wmi.ExecQuery('SELECT * FROM Win32_Process WHERE Name = ''fileatlas.exe'' OR Name = ''fileatlasw.exe''');
  for I := 0 to Items.Count - 1 do
  begin
    Item := Items.ItemIndex(I);
    if not VarIsNull(Item.ExecutablePath) then
      if InInstallDir(Item.ExecutablePath) then
      begin
        Result := Result + 1;
        if Terminate then
        try
          Item.Terminate(0);
        except
          Log('結束行程失敗：' + GetExceptionMessage);  // 可能剛好自己結束了
        end;
      end;
  end;
end;

// 結束後等到行程真的消失，檔案才不會被鎖住
function StopProcesses: Boolean;
var
  I: Integer;
begin
  Result := False;
  try
    for I := 1 to 20 do
    begin
      if EndProcesses(True) = 0 then
      begin
        Result := True;
        Exit;
      end;
      Sleep(500);
    end;
  except
    Log('列舉行程失敗：' + GetExceptionMessage);
  end;
end;

// ---- 升級失敗時的還原：Inno 取消或失敗時只刪掉新放的檔案，不會還原被取代的。
// 先把舊版改名保留，檔案全部換好才刪；_internal 整個改名，也就不會留下舊版才有的程式庫檔案 ----

function BackupItem(I: Integer): String;
begin
  case I of
    0: Result := '_internal';
    1: Result := 'fileatlasw.exe';
  else
    Result := 'fileatlas.exe';
  end;
  Result := BackupDir + Result;
end;

function Exists(const Path: String): Boolean;
begin
  Result := FileExists(Path) or DirExists(Path);
end;

// DelTree 的資料夾模式刪不掉單一檔案
procedure Remove(const Path: String);
begin
  if DirExists(Path) then
    DelTree(Path, True, True, True)
  else
    DeleteFile(Path);
end;

procedure RestoreOldVersion;
var
  I: Integer;
begin
  BackedUp := False;
  for I := 0 to 2 do
    if Exists(BackupItem(I) + '.old') then
    begin
      Remove(BackupItem(I));
      if not RenameFile(BackupItem(I) + '.old', BackupItem(I)) then
        SuppressibleMsgBox('無法還原舊版的 ' + BackupItem(I) + '，請重新執行安裝程式。', mbError, MB_OK, IDOK);
    end;
end;

// 失敗時已經改名的會還原
function BackUpOldVersion: Boolean;
var
  I: Integer;
begin
  Result := True;
  BackupDir := AddBackslash(InstallDir);
  for I := 0 to 2 do
  begin
    // 上次升級留下的備份：目前的檔案還在就是沒刪乾淨，不在就是中途斷電，要先還原
    if Exists(BackupItem(I) + '.old') then
      if Exists(BackupItem(I)) then
        Remove(BackupItem(I) + '.old')
      else
        RenameFile(BackupItem(I) + '.old', BackupItem(I));
  end;
  BackedUp := True;
  for I := 0 to 2 do
    if Result and Exists(BackupItem(I)) then
      Result := RenameFile(BackupItem(I), BackupItem(I) + '.old');
  if not Result then
    RestoreOldVersion;
end;

procedure DeleteBackup;
var
  I: Integer;
begin
  BackedUp := False;
  for I := 0 to 2 do
    Remove(BackupItem(I) + '.old');
end;

// ---- 安裝位置 ----

function IsFirstInstall: Boolean;
begin
  Result := FirstInstall;
end;

// Path 就是 Dir，或在 Dir 底下
function SameOrInside(const Path, Dir: String): Boolean;
begin
  Result := Pos(Lowercase(AddBackslash(Dir)), Lowercase(AddBackslash(Path))) = 1;
end;

function IsFileAtlasDir(const Dir: String): Boolean;
begin
  // .old：上次升級中途斷電，執行檔還沒改回來
  Result := FileExists(AddBackslash(Dir) + 'fileatlas.exe') or FileExists(AddBackslash(Dir) + 'fileatlas.exe.old');
end;

function IsEmptyOrMissing(const Dir: String): Boolean;
var
  Rec: TFindRec;
begin
  Result := True;
  if FindFirst(AddBackslash(Dir) + '*', Rec) then
  try
    repeat
      if (Rec.Name <> '.') and (Rec.Name <> '..') then
        Result := False;
    until not Result or not FindNext(Rec);
  finally
    FindClose(Rec);
  end;
end;

// 在最接近的既有上層試建資料夾。不試建檔案：一般使用者可以在 C:\ 建立資料夾，但不能建立檔案
function CanCreateIn(Dir: String): Boolean;
var
  Probe: String;
begin
  while not DirExists(Dir) and (ExtractFileDir(Dir) <> Dir) do
    Dir := ExtractFileDir(Dir);
  Probe := AddBackslash(Dir) + 'fileatlas-setup-' + GetDateTimeString('yyyymmddhhnnss', #0, #0);
  Result := CreateDir(Probe);
  if Result then
    RemoveDir(Probe);
end;

// 不能安裝在這裡的原因；可以時回傳空字串
function DirProblem: String;
var
  Dir, Data: String;
begin
  Result := '';
  Dir := RemoveBackslashUnlessRoot(ExpandFileName(InstallDir));
  Data := ExpandConstant('{#DataDir}');
  if SameOrInside(Dir, Data) or SameOrInside(Data, Dir) then
    Result := Dir + ' 和設定、索引資料庫的資料夾（' + Data + '）重疊，移除程式時可能刪到資料。請改用其他位置。'
  else if FileExists(AddBackslash(Dir) + 'portable') then
    Result := Dir + ' 是免安裝版（攜帶模式）的資料夾，請改用其他位置。'
  else if not IsEmptyOrMissing(Dir) and not IsFileAtlasDir(Dir) then
    Result := Dir + ' 裡已經有其他檔案，請改用空的或新的資料夾。'
  else if not CanCreateIn(Dir) then
    Result := '沒有權限寫入 ' + Dir + '。安裝程式不使用系統管理員權限，請改用自己可以寫入的位置。';
end;

// 升級裝回原本的位置：換位置會留下兩份程式。仍然顯示這一頁並說明原因，不要讓人以為沒有這個選項
procedure InitializeWizard;
begin
  if (WizardForm.PrevAppDir = '') or not IsFileAtlasDir(WizardForm.PrevAppDir)
    or (CompareText(WizardForm.PrevAppDir, WizardDirValue) <> 0) then
    Exit;
  WizardForm.SelectDirLabel.Caption := '這台電腦已經安裝 FileAtlas，會在原本的位置升級：';
  WizardForm.SelectDirBrowseLabel.Caption := '升級時不能更改位置。要換位置，請先移除 FileAtlas（選擇保留資料），再重新安裝。';
  WizardForm.DirEdit.ReadOnly := True;
  WizardForm.DirEdit.Color := clBtnFace;
  WizardForm.DirBrowseButton.Enabled := False;
end;

// ---- 安裝 ----

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Other: String;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    Other := DirProblem;
    Result := Other = '';
    if not Result then
      SuppressibleMsgBox(Other, mbError, MB_OK, IDOK);
  end
  else if (CurPageID = wpSelectTasks) and WizardIsTaskSelected('resident') then
  begin
    Other := TaskTarget;
    if Other <> '' then
      Result := SuppressibleMsgBox('已經有另一份 FileAtlas 設成登入時自動啟動：' + #13#10#13#10 + Other + #13#10#13#10 +
        '繼續的話會停止它，改成啟動這次安裝的版本。要繼續嗎？', mbConfirmation, MB_YESNO, IDYES) = IDYES;
  end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo,
  MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := MemoDirInfo + NewLine + NewLine + '設定與索引資料庫：' + NewLine + Space + ExpandConstant('{#DataDir}');
  if MemoTasksInfo <> '' then
    Result := Result + NewLine + NewLine + MemoTasksInfo;
  if FileExists(AddBackslash(InstallDir) + 'fileatlas.exe') then
    Result := Result + NewLine + NewLine + '升級：' + NewLine + Space +
      '會先結束執行中的 FileAtlas（設定視窗、服務、MCP 連線）。' + NewLine + Space + '設定與索引資料庫會保留。';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := DirProblem;  // 不論有沒有經過選擇位置的頁面，安裝前都再檢查一次
  if Result <> '' then
    Exit;
  FirstInstall := not FileExists(ExpandConstant('{#DataDir}\fileatlas.yaml'));
  if InInstallDir(TaskTarget) and TaskRunning then
  begin
    RestartTask := True;
    StopTask;
  end;
  if not StopProcesses then
    Result := '無法結束執行中的 FileAtlas，請手動結束後再試一次。'
  else if not BackUpOldVersion then
    Result := '無法更換 ' + InstallDir + ' 裡的檔案，請關閉正在使用這個資料夾的程式後再試一次。';
end;

// 執行安裝好的 fileatlas.exe；失敗時顯示它輸出的最後一行，安裝照常完成
function RunCli(const Params, What: String): Boolean;
var
  Code: Integer;
  Output: TExecOutput;
  Detail: String;
begin
  Detail := '';
  try
    Result := ExecAndCaptureOutput(ExpandConstant('{app}\fileatlas.exe'), Params, ExpandConstant('{app}'),
      SW_HIDE, ewWaitUntilTerminated, Code, Output) and (Code = 0);
    if GetArrayLength(Output.StdErr) > 0 then
      Detail := Output.StdErr[GetArrayLength(Output.StdErr) - 1];
  except
    Result := False;
    Detail := GetExceptionMessage;
  end;
  if not Result then
    SuppressibleMsgBox(What + '失敗：' + Detail + #13#10#13#10 + '排除問題後可在命令列執行：' + #13#10 +
      '"' + ExpandConstant('{app}\fileatlas.exe') + '" ' + Params, mbError, MB_OK, IDOK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  OtherWasRunning: Boolean;
begin
  if CurStep <> ssPostInstall then
    Exit;
  DeleteBackup;  // 檔案都換好了，之後不會再取消
  WizardForm.StatusLabel.Caption := '正在準備資料庫…';
  if RunCli('db migrate', '建立或升級資料庫') and WizardIsTaskSelected('resident') then
  begin
    OtherWasRunning := TaskRunning;
    StopTask;  // 可能是另一份 FileAtlas 的：先停止才會放開埠與 worker 租約
    WizardForm.StatusLabel.Caption := '正在設定自動啟動…';
    if not RunCli('service install', '設定登入時自動啟動') and OtherWasRunning and not InInstallDir(TaskTarget) then
      StartTask;  // 沒有換成這一份：把原本的服務啟動回來
  end;
  if RestartTask then
    StartTask;
end;

// 升級中途取消或失敗：還原舊版，再把停掉的服務啟動回來
procedure DeinitializeSetup;
begin
  if BackedUp then
    RestoreOldVersion;
  if RestartTask then
    StartTask;
end;

// ---- 移除 ----

function HasParam(const Name: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Name) = 0 then
      Result := True;
end;

// 先移除排程工作再結束行程：工作設有失敗後重試，順序相反時可能又被啟動
procedure RemoveTask;
var
  Folder: Variant;
begin
  if not InInstallDir(TaskTarget) then
    Exit;
  StopTask;
  try
    Folder := TaskFolder;
    Folder.DeleteTask(TaskName, 0);
  except
    SuppressibleMsgBox('無法刪除排程工作「' + TaskName + '」，請在「工作排程器」手動刪除。' + #13#10 +
      GetExceptionMessage, mbError, MB_OK, IDOK);
  end;
end;

// Windows 為每個系統匣圖示記下的顯示設定，程式移除後不會自己清掉
procedure RemoveTrayIconSettings;
var
  Keys: TArrayOfString;
  Path: String;
  I: Integer;
begin
  if not RegGetSubkeyNames(HKEY_CURRENT_USER, NotifyKey, Keys) then
    Exit;
  for I := 0 to GetArrayLength(Keys) - 1 do
    if RegQueryStringValue(HKEY_CURRENT_USER, NotifyKey + '\' + Keys[I], 'ExecutablePath', Path) then
      if InInstallDir(Path) then
        RegDeleteKeyIncludingSubkeys(HKEY_CURRENT_USER, NotifyKey + '\' + Keys[I]);
end;

procedure RemoveData;
var
  Dir: String;
  Ok: Boolean;
begin
  Dir := ExpandConstant('{#DataDir}');
  if UninstallSilent then
    Ok := HasParam('/DELETEDATA')
  else
    Ok := MsgBox('要一併刪除索引資料庫、設定與日誌嗎？' + #13#10#13#10 + Dir + #13#10#13#10 +
      '刪除後無法復原：變更歷史、agent 紀錄、API key 與遮蔽用的金鑰都會消失。' + #13#10 +
      '用其他方式安裝的 FileAtlas 也使用這個資料夾。被掃描的檔案不受影響。' + #13#10#13#10 +
      '選「否」會保留，重新安裝後可以接續使用。', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  if Ok and DirExists(Dir) and not DelTree(Dir, True, True, True) then
    SuppressibleMsgBox('無法完全刪除 ' + Dir + '，請手動刪除。', mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    RemoveTask;
    if not StopProcesses then
      SuppressibleMsgBox('無法結束執行中的 FileAtlas，部分檔案可能刪不掉。', mbError, MB_OK, IDOK);
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    RemoveTrayIconSettings;
    RemoveData;
  end;
end;
