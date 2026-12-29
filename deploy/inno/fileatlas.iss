; Windows 安裝程式（M16，D44）：由 src/scripts/build_exe.py --installer 呼叫 ISCC 編譯，不要單獨編譯。
; 單一使用者安裝、不需要系統管理員；設定與資料都在 {localappdata}\fileatlas（不是攜帶模式），升級與移除都不會動到。
;
; 命令列定義：AppVersion、NumericVersion（檔案版本資訊只接受數字）、SourceDir（PyInstaller 的 onedir）、OutputDir、OutputName

#ifndef AppVersion
  #error 請用 src/scripts/build_exe.py --installer 建置
#endif
; 與 fileatlas.config 的 config_dir()、data_dir() 相同：platformdirs 在 Windows 上兩者都是 LOCALAPPDATA 底下這個資料夾
#define DataDir "{localappdata}\fileatlas"
#define ProjectUrl "https://github.com/HoDZadkiel/FileAtlas"

[Setup]
; AppId 不能改：升級與移除都靠它找到既有安裝；[Code] 的 UninstallKey 也要相同
AppId={{6D0B5C0E-3E0A-4B7B-9C51-0F6A2B8D7E44}
AppName=FileAtlas
AppVersion={#AppVersion}
AppPublisher=HoDZadkiel
VersionInfoVersion={#NumericVersion}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DefaultDirName={localappdata}\Programs\FileAtlas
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
; [Code] 的 AddToPath／RemoveFromPath 改了使用者的 PATH，通知已開啟的程式（例如檔案總管）重新讀取
ChangesEnvironment=yes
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

; 文字依語言分檔（D49）：一般訊息在 *.isl，這個產品自己的文字在 lang\，程式只用 CustomMessage 的 key。
; 第一個是沒有符合 Windows 語言時的預設；zh_tw 不能改名，升級時靠它沿用上次的選擇。
; LicenseFile 是使用前須知與免責說明：要選「我同意」才能繼續（安靜安裝不顯示）
[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl,lang\en.isl"; LicenseFile: "lang\disclaimer.en.txt"
Name: "zh_tw"; MessagesFile: "compiler:Default.isl,ChineseTraditional.isl,lang\zh-Hant.isl"; LicenseFile: "disclaimer.txt"
Name: "zh_cn"; MessagesFile: "compiler:Default.isl,ChineseSimplified.isl,lang\zh-Hans.isl"; LicenseFile: "lang\disclaimer.zh-Hans.txt"
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl,lang\ja.isl"; LicenseFile: "lang\disclaimer.ja.txt"

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIcon}"; Flags: unchecked
; 第一次安裝預設勾選；升級時不勾選，否則從設定 App 安靜升級會改到使用者沒有選擇的 PATH
Name: "addpath"; Description: "{cm:AddPathTask}"; Check: not IsUpgrade
Name: "addpathlater"; Description: "{cm:AddPathTask}"; Flags: unchecked; Check: IsUpgrade and not InPath
; 二選一（exclusive），預設不自動啟動
Name: "noautostart"; Description: "{cm:StartupNone}"; GroupDescription: "{cm:StartupGroup}"; Flags: exclusive; Check: ResidentNotInstalledHere
Name: "resident"; Description: "{cm:ResidentTask}"; GroupDescription: "{cm:StartupGroup}"; Flags: exclusive unchecked; Check: ResidentNotInstalledHere

[Dirs]
; 在複製任何檔案之前收緊權限（見 [Code] 的 ProtectInstallDir）
Name: "{app}"; AfterInstall: ProtectInstallDir

[Files]
; portable 標記、以及在 onedir 裡試跑留下的設定與資料都不能帶進安裝版
Source: "{#SourceDir}\*"; DestDir: "{app}"; Excludes: "\portable,\fileatlas.yaml,\data"; Flags: ignoreversion recursesubdirs createallsubdirs
; 起始設定只有註解依語言不同
Source: "lang\fileatlas.en.yaml"; DestDir: "{#DataDir}"; DestName: "fileatlas.yaml"; Languages: en; Flags: onlyifdoesntexist uninsneveruninstall
Source: "fileatlas.yaml"; DestDir: "{#DataDir}"; DestName: "fileatlas.yaml"; Languages: zh_tw; Flags: onlyifdoesntexist uninsneveruninstall
Source: "lang\fileatlas.zh-Hans.yaml"; DestDir: "{#DataDir}"; DestName: "fileatlas.yaml"; Languages: zh_cn; Flags: onlyifdoesntexist uninsneveruninstall
Source: "lang\fileatlas.ja.yaml"; DestDir: "{#DataDir}"; DestName: "fileatlas.yaml"; Languages: ja; Flags: onlyifdoesntexist uninsneveruninstall

[UninstallDelete]
; 升級完成後刪不掉的舊版備份（見 [Code] 的 BackUpOldVersion）
Type: filesandordirs; Name: "{app}\_internal.old"
Type: files; Name: "{app}\fileatlas.exe.old"
Type: files; Name: "{app}\fileatlasw.exe.old"

[Icons]
Name: "{userprograms}\{cm:SettingsShortcut}"; Filename: "{app}\fileatlasw.exe"; Parameters: "app"; WorkingDir: "{app}"
Name: "{userdesktop}\{cm:SettingsShortcut}"; Filename: "{app}\fileatlasw.exe"; Parameters: "app"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{userdesktop}\{cm:SettingsShortcut}"; Filename: "{app}\fileatlasw.exe"; Parameters: "app"; WorkingDir: "{app}"; Check: KeepDesktopShortcut
; 沒有加入 PATH 時，從這裡開啟的命令列也可以直接執行 fileatlas，不必記安裝位置
Name: "{userprograms}\{cm:CommandShortcut}"; Filename: "{cmd}"; Parameters: "/k title FileAtlas"; WorkingDir: "{app}"; IconFilename: "{app}\fileatlasw.exe"

[Run]
Filename: "{app}\fileatlasw.exe"; Parameters: "app"; Description: "{cm:OpenSettingsFirst}"; Flags: nowait postinstall skipifsilent; Check: IsFirstInstall
Filename: "{app}\fileatlasw.exe"; Parameters: "app"; Description: "{cm:LaunchSettings}"; Flags: nowait postinstall skipifsilent; Check: not IsFirstInstall
; 設定 App 直接升級時以安靜模式執行（D58）：完成後把視窗開回來
Filename: "{app}\fileatlasw.exe"; Parameters: "app"; Flags: nowait skipifnotsilent; Check: HasParam('/REOPEN')

#include "lang\shortcuts.iss"

[Code]
const
  TaskName = 'FileAtlas';  // 與 fileatlas.platform.service.TASK_NAME 相同
  IconTaskName = 'FileAtlas Icon';  // 與 fileatlas.platform.service._icon_task() 相同
  NotifyKey = 'Control Panel\NotifyIconSettings';
  EnvironmentKey = 'Environment';
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6D0B5C0E-3E0A-4B7B-9C51-0F6A2B8D7E44}_is1';

var
  RestartTask: Boolean;
  BackedUp: Boolean;
  BackupDir: String;
  FirstInstall: Boolean;
  HadDesktopShortcut: Boolean;
  NewParentDir: String;

function HasParam(const Name: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Name) = 0 then
      Result := True;
end;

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

// ---- 使用者的 PATH（D59）：只加入與移除安裝資料夾這一項，其他內容原樣保留 ----

// 去掉 Dir 之後的 PATH；Found 是原本有沒有。
// 不用 Pos 找分號：有中文時它算的是位元組，和 Copy 的字元位置對不上，會切壞使用者的 PATH
function PathWithout(Path, Dir: String; var Found: Boolean): String;
var
  Item: String;
  I: Integer;
  First: Boolean;
begin
  Result := '';
  Found := False;
  First := True;
  Item := '';
  Path := Path + ';';
  for I := 1 to Length(Path) do
    if Path[I] <> ';' then
      Item := Item + Path[I]
    else
    begin
      if CompareText(RemoveBackslashUnlessRoot(RemoveQuotes(Item)), RemoveBackslashUnlessRoot(Dir)) = 0 then
        Found := True
      else
      begin
        if not First then
          Result := Result + ';';
        Result := Result + Item;
        First := False;
      end;
      Item := '';
    end;
end;

function InPath: Boolean;
var
  Path: String;
begin
  Result := False;
  if RegQueryStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Path) then
    PathWithout(Path, InstallDir, Result);
end;

procedure AddToPath;
var
  Path: String;
begin
  // 有這個值卻讀不到：不能當成空的寫回去，會清掉使用者的 PATH
  if not RegQueryStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Path)
    and RegValueExists(HKEY_CURRENT_USER, EnvironmentKey, 'Path') then
  begin
    SuppressibleMsgBox(FmtMessage(CustomMessage('AddPathFailed'), [InstallDir]), mbError, MB_OK, IDOK);
    Exit;
  end;
  if InPath then
    Exit;
  if (Path <> '') and (Path[Length(Path)] <> ';') then
    Path := Path + ';';
  if not RegWriteExpandStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Path + RemoveBackslashUnlessRoot(InstallDir)) then
    SuppressibleMsgBox(FmtMessage(CustomMessage('AddPathFailed'), [InstallDir]), mbError, MB_OK, IDOK);
end;

procedure RemoveFromPath;
var
  Path: String;
  Found: Boolean;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Path) then
    Exit;
  Path := PathWithout(Path, InstallDir, Found);
  if Found and not RegWriteExpandStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Path) then
    Log('無法從 PATH 移除安裝資料夾');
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
    SuppressibleMsgBox(FmtMessage(CustomMessage('StartTaskFailed'), [GetExceptionMessage]), mbError, MB_OK, IDOK);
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
        SuppressibleMsgBox(FmtMessage(CustomMessage('RestoreFailed'), [BackupItem(I)]), mbError, MB_OK, IDOK);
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

// ---- 這台電腦的其他帳號：能改寫程式就能以使用者的身分執行，所以不使用別人的資料夾，也不讓別人寫入 ----

// 檔案或資料夾擁有者的 SID；查不到時回傳空字串
function OwnerOf(Path: String): String;
var
  Wmi, Items, Item: Variant;
begin
  Result := '';
  StringChangeEx(Path, '\', '\\', True);
  StringChangeEx(Path, '''', '\''', True);
  try
    Wmi := CreateOleObject('WbemScripting.SWbemLocator');
    Wmi := Wmi.ConnectServer('.', 'root\cimv2');
    Items := Wmi.ExecQuery('ASSOCIATORS OF {Win32_LogicalFileSecuritySetting.Path=''' + Path +
      '''} WHERE AssocClass=Win32_LogicalFileOwner ResultRole=Owner');
    if Items.Count = 1 then
    begin
      Item := Items.ItemIndex(0);
      Result := Item.SID;
    end;
  except
    Log('查不到擁有者：' + Path + '：' + GetExceptionMessage);
  end;
end;

// 自己（暫存資料夾是剛才由這個帳號建立的）、Administrators 或 SYSTEM
function IsOurs(const Owner: String): Boolean;
begin
  Result := (Owner <> '') and
    ((Owner = 'S-1-5-32-544') or (Owner = 'S-1-5-18') or (Owner = OwnerOf(ExpandConstant('{tmp}'))));
end;

// 只留使用者、SYSTEM、Administrators 可以寫入，其他帳號只能讀取。已經沒有繼承權限的不再更動，保留使用者自己的設定
procedure RestrictDir(const Dir: String);
var
  Code, I: Integer;
  Output: TExecOutput;
  Inherited_: Boolean;
begin
  Inherited_ := False;
  Code := -1;
  try
    if ExecAndCaptureOutput(ExpandConstant('{sys}\icacls.exe'), '"' + Dir + '"', '', SW_HIDE, ewWaitUntilTerminated, Code, Output) then
      for I := 0 to GetArrayLength(Output.StdOut) - 1 do
        if Pos('(I)', Output.StdOut[I]) > 0 then
          Inherited_ := True;
    if (Code = 0) and not Inherited_ then
      Exit;
    if not Exec(ExpandConstant('{sys}\icacls.exe'), '"' + Dir + '" /inheritance:r /grant:r "' + GetEnv('USERDOMAIN') + '\' +
      GetEnv('USERNAME') + ':(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-32-545:(OI)(CI)RX"',
      '', SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
      Log('無法收緊權限：' + Dir + '（' + IntToStr(Code) + '）');  // 不中止：設定 App 的「服務」頁會顯示警告
  except
    Log('無法收緊權限：' + Dir + '：' + GetExceptionMessage);
  end;
end;

// 使用者資料夾底下（預設位置）本來就只有自己能寫入；其他位置，例如 C:\ 底下新建的資料夾，預設所有帳號都能修改
procedure ProtectInstallDir;
var
  Dir: String;
begin
  Dir := RemoveBackslashUnlessRoot(ExpandFileName(InstallDir));
  if SameOrInside(Dir, GetEnv('USERPROFILE')) then
    Exit;
  if (NewParentDir <> '') and (CompareText(NewParentDir, Dir) <> 0) then
    RestrictDir(NewParentDir);  // 這次一起建立的上層資料夾：能改名的話，整個資料夾仍可以被換掉
  RestrictDir(Dir);
end;

// 還不存在的最上層資料夾；都存在時為空字串
function MissingTop(Dir: String): String;
begin
  Result := '';
  while not DirExists(Dir) and (ExtractFileDir(Dir) <> Dir) do
  begin
    Result := Dir;
    Dir := ExtractFileDir(Dir);
  end;
end;

// 不能安裝在這裡的原因；可以時回傳空字串
function DirProblem: String;
var
  Dir, Data, Owner: String;
begin
  Result := '';
  Dir := RemoveBackslashUnlessRoot(ExpandFileName(InstallDir));
  Data := ExpandConstant('{#DataDir}');
  if SameOrInside(Dir, Data) or SameOrInside(Data, Dir) then
    Result := FmtMessage(CustomMessage('DirOverlap'), [Dir, Data])
  else if FileExists(AddBackslash(Dir) + 'portable') then
    Result := FmtMessage(CustomMessage('DirPortable'), [Dir])
  else if not IsEmptyOrMissing(Dir) and not IsFileAtlasDir(Dir) then
    Result := FmtMessage(CustomMessage('DirNotEmpty'), [Dir])
  else if not CanCreateIn(Dir) then
    Result := FmtMessage(CustomMessage('DirNoPermission'), [Dir])
  else if DirExists(Dir) and not IsFileAtlasDir(Dir) then
  begin
    Owner := OwnerOf(Dir);  // 擁有者隨時可以改回權限；查不到時不擋
    if (Owner <> '') and not IsOurs(Owner) then
      Result := FmtMessage(CustomMessage('DirOtherOwner'), [Dir]);
  end;
end;

// ---- 已經在這台電腦上的 FileAtlas（D58）：避免不知不覺裝出第二份 ----

// 目前安裝的版本；沒有安裝紀錄時回傳空字串
function InstalledVersion: String;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, UninstallKey, 'DisplayVersion', Result) then
    Result := '';
end;

function IsPortable(const Dir: String): Boolean;
begin
  Result := FileExists(AddBackslash(Dir) + 'portable');
end;

// Path 是某一份 FileAtlas 的執行檔時，把它的資料夾加進清單（不重複）
procedure AddCopy(Dirs: TStringList; const Path: String);
var
  Exe, Dir: String;
begin
  Exe := RemoveQuotes(Path);
  if (Pos('fileatlas', Lowercase(ExtractFileName(Exe))) = 1) and FileExists(Exe) then
  begin
    Dir := ExtractFileDir(Exe);
    if IsFileAtlasDir(Dir) and (Dirs.IndexOf(Dir) < 0) then
      Dirs.Add(Dir);
  end;
end;

// 不搜尋整顆磁碟：從預設位置、排程工作、執行中的行程，以及 Windows 為系統匣圖示記下的路徑找。
// 從來沒有開過設定視窗、現在也沒有執行的免安裝版找不到
function FindCopies: TStringList;
var
  Wmi, Items, Item: Variant;
  Keys: TArrayOfString;
  Path: String;
  I: Integer;
begin
  Result := TStringList.Create;
  AddCopy(Result, ExpandConstant('{localappdata}\Programs\FileAtlas\fileatlas.exe'));
  AddCopy(Result, TaskTarget);
  try
    Wmi := CreateOleObject('WbemScripting.SWbemLocator');
    Wmi := Wmi.ConnectServer('.', 'root\cimv2');
    Items := Wmi.ExecQuery('SELECT * FROM Win32_Process WHERE Name = ''fileatlas.exe'' OR Name = ''fileatlasw.exe''');
    for I := 0 to Items.Count - 1 do
    begin
      Item := Items.ItemIndex(I);
      if not VarIsNull(Item.ExecutablePath) then
        AddCopy(Result, Item.ExecutablePath);
    end;
  except
    Log('列舉行程失敗：' + GetExceptionMessage);
  end;
  if RegGetSubkeyNames(HKEY_CURRENT_USER, NotifyKey, Keys) then
    for I := 0 to GetArrayLength(Keys) - 1 do
      if RegQueryStringValue(HKEY_CURRENT_USER, NotifyKey + '\' + Keys[I], 'ExecutablePath', Path) then
        AddCopy(Result, Path);
end;

// 安裝資料夾以外的，一行一份
function OtherCopies(const Space: String): String;
var
  Dirs: TStringList;
  I: Integer;
begin
  Result := '';
  Dirs := FindCopies;
  try
    for I := 0 to Dirs.Count - 1 do
      if CompareText(Dirs[I], RemoveBackslashUnlessRoot(ExpandFileName(InstallDir))) <> 0 then
      begin
        Result := Result + Space + Dirs[I];
        if IsPortable(Dirs[I]) then
          Result := Result + ' (' + CustomMessage('PortableCopy') + ')';
        Result := Result + #13#10;
      end;
  finally
    Dirs.Free;
  end;
end;

// 安裝紀錄不見了（例如被清理工具刪掉），但程式還在：找回原本的位置。
// 排程工作與行程可能是其他帳號的，指向他準備好的資料夾，所以資料夾與執行檔都要是自己的
function LostInstall: String;
var
  Dirs: TStringList;
  I: Integer;
begin
  Result := '';
  Dirs := FindCopies;
  try
    for I := 0 to Dirs.Count - 1 do
      if (Result = '') and not IsPortable(Dirs[I]) and FileExists(AddBackslash(Dirs[I]) + 'unins000.exe')
        and IsOurs(OwnerOf(Dirs[I])) and IsOurs(OwnerOf(AddBackslash(Dirs[I]) + 'unins000.exe'))
        and IsOurs(OwnerOf(AddBackslash(Dirs[I]) + 'fileatlas.exe')) then
        Result := Dirs[I];
  finally
    Dirs.Free;
  end;
end;

// 舊版不認得新版資料庫的格式，裝了也不能用
function InitializeSetup: Boolean;
var
  Old, New: Int64;
begin
  Result := True;
  if StrToVersion(InstalledVersion, Old) and StrToVersion('{#NumericVersion}', New) and (ComparePackedVersion(Old, New) > 0) then
  begin
    Result := False;
    SuppressibleMsgBox(FmtMessage(CustomMessage('Downgrade'), [InstalledVersion, '{#AppVersion}']), mbError, MB_OK, IDOK);
  end;
end;

// ---- 精靈畫面 ----

procedure OpenProjectPage(Sender: TObject);
var
  Code: Integer;
begin
  if not ShellExec('open', '{#ProjectUrl}', '', '', SW_SHOWNORMAL, ewNoWait, Code) then
    SuppressibleMsgBox(FmtMessage(CustomMessage('OpenPageFailed'), ['{#ProjectUrl}']), mbError, MB_OK, IDOK);
end;

// 每一頁的左下角都有：安裝前想先看說明、安裝後要找下一步都用得到
procedure AddProjectButton;
var
  Button: TNewButton;
begin
  Button := TNewButton.Create(WizardForm);
  Button.Parent := WizardForm;
  Button.Caption := CustomMessage('ProjectPage');
  Button.Left := WizardForm.ClientWidth - WizardForm.CancelButton.Left - WizardForm.CancelButton.Width;
  Button.Top := WizardForm.CancelButton.Top;
  Button.Height := WizardForm.CancelButton.Height;
  Button.Width := WizardForm.CalculateButtonWidth([Button.Caption]);
  Button.Anchors := [akLeft, akBottom];
  Button.OnClick := @OpenProjectPage;
end;

// 升級裝回原本的位置：換位置會留下兩份程式。仍然顯示這一頁並說明原因，不要讓人以為沒有這個選項
procedure InitializeWizard;
var
  Previous, Version: String;
begin
  AddProjectButton;
  Previous := RemoveBackslashUnlessRoot(WizardForm.PrevAppDir);
  if ((Previous = '') or not IsFileAtlasDir(Previous)) and (ExpandConstant('{param:DIR|}') = '') then
  begin
    Previous := LostInstall;
    if Previous <> '' then
      WizardForm.DirEdit.Text := Previous;
  end;
  if (Previous = '') or not IsFileAtlasDir(Previous)
    or (CompareText(Previous, RemoveBackslashUnlessRoot(WizardDirValue)) <> 0) then
    Exit;
  Version := InstalledVersion;
  if Version = '' then
    Version := '?';  // 安裝紀錄不見了，不知道是哪一版
  WizardForm.SelectDirLabel.Caption := FmtMessage(CustomMessage('UpgradeInPlace'), [Version, '{#AppVersion}']);
  WizardForm.SelectDirBrowseLabel.Caption := CustomMessage('UpgradeCannotMove');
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
      SuppressibleMsgBox(Other, mbError, MB_OK, IDOK)
    else if not WizardSilent and not IsFileAtlasDir(InstallDir) then
    begin
      Other := OtherCopies('');
      if Other <> '' then
        Result := MsgBox(FmtMessage(CustomMessage('OtherCopy'), [Other]), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
    end;
  end
  else if (CurPageID = wpSelectTasks) and WizardIsTaskSelected('resident') then
  begin
    Other := TaskTarget;
    if Other <> '' then
      Result := SuppressibleMsgBox(FmtMessage(CustomMessage('OtherResident'), [Other]),
        mbConfirmation, MB_YESNO, IDYES) = IDYES;
  end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo,
  MemoGroupInfo, MemoTasksInfo: String): String;
var
  Others: String;
begin
  Result := MemoDirInfo + NewLine + NewLine + CustomMessage('MemoData') + NewLine + Space + ExpandConstant('{#DataDir}');
  if MemoTasksInfo <> '' then
    Result := Result + NewLine + NewLine + MemoTasksInfo;
  if FileExists(AddBackslash(InstallDir) + 'fileatlas.exe') then
    Result := Result + NewLine + NewLine + CustomMessage('MemoUpgrade') + NewLine + Space +
      CustomMessage('MemoUpgradeStop') + NewLine + Space + CustomMessage('MemoUpgradeKeep');
  Others := OtherCopies(Space);
  if Others <> '' then
    Result := Result + NewLine + NewLine + CustomMessage('MemoOtherCopies') + NewLine + Others;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := DirProblem;  // 不論有沒有經過選擇位置的頁面，安裝前都再檢查一次
  if Result <> '' then
    Exit;
  NewParentDir := MissingTop(RemoveBackslashUnlessRoot(ExpandFileName(InstallDir)));
  FirstInstall := not FileExists(ExpandConstant('{#DataDir}\fileatlas.yaml'));
  HadDesktopShortcut := AnyDesktopShortcut;  // 要在 [InstallDelete] 之前記下
  if InInstallDir(TaskTarget) and TaskRunning then
  begin
    RestartTask := True;
    StopTask;
  end;
  if not StopProcesses then
    Result := CustomMessage('StopFailed')
  else if not BackUpOldVersion then
    Result := FmtMessage(CustomMessage('ReplaceFailed'), [InstallDir]);
end;

// 執行安裝好的 fileatlas.exe；失敗時顯示它輸出的最後一行，安裝照常完成
function RunCli(const Params, FailMessage: String): Boolean;
var
  Code: Integer;
  Output: TExecOutput;
  Detail: String;
  Command: String;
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
  begin
    Command := '"' + ExpandConstant('{app}\fileatlas.exe') + '" ' + Params;
    SuppressibleMsgBox(FmtMessage(CustomMessage(FailMessage), [Detail, Command]), mbError, MB_OK, IDOK);
  end;
end;

// 設定 App 的介面語言跟安裝時選的一樣；使用者之後改過的不覆蓋
procedure SaveLanguage;
var
  Path: String;
begin
  Path := ExpandConstant('{#DataDir}\language');
  if FirstInstall and not FileExists(Path) then
    if not SaveStringToFile(Path, CustomMessage('LanguageCode') + #10, False) then
      Log('寫入介面語言失敗：' + Path);
end;

// [Tasks] 用：選好的位置已經有 FileAtlas
function IsUpgrade: Boolean;
begin
  Result := IsFileAtlasDir(InstallDir);
end;

function KeepDesktopShortcut: Boolean;
begin
  Result := HadDesktopShortcut and not WizardIsTaskSelected('desktopicon');
end;

// 原本就有設定時，完成頁不要再教第一次使用的步驟
procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and not FirstInstall then
    WizardForm.FinishedLabel.Caption := FmtMessage(CustomMessage('FinishedKept'), ['{#AppVersion}'])
      + #13#10#13#10 + SetupMessage(msgClickFinish);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  OtherWasRunning: Boolean;
begin
  if CurStep <> ssPostInstall then
    Exit;
  DeleteBackup;  // 檔案都換好了，之後不會再取消
  SaveLanguage;
  if WizardIsTaskSelected('addpath') or WizardIsTaskSelected('addpathlater') then
    AddToPath;
  WizardForm.StatusLabel.Caption := CustomMessage('StatusMigrate');
  if RunCli('db migrate', 'MigrateFailed') and WizardIsTaskSelected('resident') then
  begin
    OtherWasRunning := TaskRunning;
    StopTask;  // 可能是另一份 FileAtlas 的：先停止才會放開埠與 worker 租約
    WizardForm.StatusLabel.Caption := CustomMessage('StatusAutostart');
    if not RunCli('service install', 'ServiceFailed') and OtherWasRunning and not InInstallDir(TaskTarget) then
      StartTask;  // 沒有換成這一份：把原本的服務啟動回來
  end
  else if InInstallDir(TaskTarget) then
    RunCli('service install --icon-only', 'ServiceFailed');  // 舊版開啟的常駐沒有系統匣圖示（D56）
  if RestartTask then
    StartTask;
end;

// 升級中途取消或失敗：還原舊版，再把停掉的服務啟動回來
procedure DeinitializeSetup;
var
  Restored: Boolean;
  Code: Integer;
begin
  Restored := BackedUp;
  if BackedUp then
    RestoreOldVersion;
  if RestartTask then
    StartTask;
  if Restored and HasParam('/REOPEN') then
    Exec(AddBackslash(InstallDir) + 'fileatlasw.exe', 'app', InstallDir, SW_SHOWNORMAL, ewNoWait, Code);
end;

// ---- 移除 ----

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
    Folder.DeleteTask(IconTaskName, 0);
  except
    Log('沒有圖示的排程工作：' + GetExceptionMessage);
  end;
  try
    Folder := TaskFolder;
    Folder.DeleteTask(TaskName, 0);
  except
    SuppressibleMsgBox(FmtMessage(CustomMessage('RemoveTaskFailed'), [TaskName, GetExceptionMessage]),
      mbError, MB_OK, IDOK);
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
    Ok := MsgBox(FmtMessage(CustomMessage('AskDeleteData'), [Dir]), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  if Ok and DirExists(Dir) and not DelTree(Dir, True, True, True) then
    SuppressibleMsgBox(FmtMessage(CustomMessage('DeleteDataFailed'), [Dir]), mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    RemoveTask;
    if not StopProcesses then
      SuppressibleMsgBox(CustomMessage('UninstallStopFailed'), mbError, MB_OK, IDOK);
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    RemoveTrayIconSettings;
    RemoveFromPath;
    RemoveData;
  end;
end;
