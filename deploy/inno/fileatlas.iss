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
; 新建的每一層資料夾由 [Code] 的 CreateDirs 建立（從一開始就限制權限），列在這裡，移除時才會一起刪除
#define NewDirIndex 0
#sub NewDirEntry
Name: "{code:NewDir|{#NewDirIndex}}"; Flags: uninsalwaysuninstall; Check: HasNewDir({#NewDirIndex})
#endsub
#for {NewDirIndex = 0; NewDirIndex < 8; NewDirIndex++} NewDirEntry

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
; 設定 App 直接升級後重新開啟視窗（/REOPEN）不寫在這裡：這一段在 ssPostInstall 之前執行，資料庫還沒升級

#include "lang\shortcuts.iss"

[Code]
const
  TaskName = 'FileAtlas';  // 與 fileatlas.platform.service.TASK_NAME 相同
  IconTaskName = 'FileAtlas Icon';  // 與 fileatlas.platform.service._icon_task() 相同
  NotifyKey = 'Control Panel\NotifyIconSettings';
  EnvironmentKey = 'Environment';
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6D0B5C0E-3E0A-4B7B-9C51-0F6A2B8D7E44}_is1';
  // 與 fileatlas.platform.acl 的 WRITE、REPLACE 相同；磁碟的根目錄不能刪除或改名，所以少了刪除
  WriteRights = $500D0046;
  ReplaceRights = $100D0040;
  RootReplaceRights = $100C0040;

type
  TSecurityAttributes = record
    Size: LongWord;
    Descriptor: LongWord;
    Inherit: LongWord;
  end;

var
  RestartTask: Boolean;
  BackedUp: Boolean;
  BackupDir: String;
  FirstInstall: Boolean;
  HadDesktopShortcut: Boolean;
  NewDirs: TArrayOfString;  // 這次新建的資料夾，上層在前
  CurrentSid: String;

// 安裝程式本身是 32 位元，指標用 LongWord
function GetCurrentProcess: THandle;
external 'GetCurrentProcess@kernel32.dll stdcall';
function OpenProcessToken(Process: THandle; Access: LongWord; var Token: THandle): Boolean;
external 'OpenProcessToken@advapi32.dll stdcall';
function GetTokenInformation(Token: THandle; InfoClass: Integer; Buffer: AnsiString; Size: LongWord; var Needed: LongWord): Boolean;
external 'GetTokenInformation@advapi32.dll stdcall';
function CloseHandle(Handle: THandle): Boolean;
external 'CloseHandle@kernel32.dll stdcall';
function LocalFree(Memory: LongWord): LongWord;
external 'LocalFree@kernel32.dll stdcall';
function GetFileSecurity(Path: String; Info: LongWord; Buffer: AnsiString; Size: LongWord; var Needed: LongWord): Boolean;
external 'GetFileSecurityW@advapi32.dll stdcall';
function LookupAccountSid(SystemName: LongWord; Sid: AnsiString; Name: String; var NameSize: LongWord; Domain: String;
  var DomainSize: LongWord; var Use: LongWord): Boolean;
external 'LookupAccountSidW@advapi32.dll stdcall';
function ConvertSddl(Sddl: String; Revision: LongWord; var Descriptor: LongWord; Size: LongWord): Boolean;
external 'ConvertStringSecurityDescriptorToSecurityDescriptorW@advapi32.dll stdcall';
function GetSecurityDescriptorDacl(Descriptor: LongWord; var Present, Dacl, Defaulted: LongWord): Boolean;
external 'GetSecurityDescriptorDacl@advapi32.dll stdcall';
function SetNamedSecurityInfo(Path: String; ObjectType: Integer; Info, Owner, Group, Dacl, Sacl: LongWord): LongWord;
external 'SetNamedSecurityInfoW@advapi32.dll stdcall';
function CreateDirectory(Path: String; var Attributes: TSecurityAttributes): Boolean;
external 'CreateDirectoryW@kernel32.dll stdcall';
function OpenFile(Path: String; Access, Share, Security, Disposition, Flags, Template: LongWord): THandle;
external 'CreateFileW@kernel32.dll stdcall';
function GetFinalPathNameByHandle(Handle: THandle; Path: String; Size, Flags: LongWord): LongWord;
external 'GetFinalPathNameByHandleW@kernel32.dll stdcall';
function GetDriveType(Root: String): LongWord;
external 'GetDriveTypeW@kernel32.dll stdcall';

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

// ---- 帳號（SID）。Offset 從 0 算起 ----

// 小端序的整數
function NumberAt(const Data: AnsiString; Offset, Count: Integer): Int64;
var
  I: Integer;
begin
  Result := 0;
  for I := Count downto 1 do
    Result := Result * 256 + Ord(Data[Offset + I]);
end;

function SidAt(const Data: AnsiString; Offset: Integer): String;
var
  I: Integer;
begin
  Result := 'S-1-' + IntToStr(NumberAt(Data, Offset + 7, 1));
  for I := 0 to NumberAt(Data, Offset + 1, 1) - 1 do
    Result := Result + '-' + IntToStr(NumberAt(Data, Offset + 8 + 4 * I, 4));
end;

// 目前使用者的 SID；查不到時引發例外
function UserSid: String;
var
  Token: THandle;
  Data: AnsiString;
  Size: LongWord;
begin
  if CurrentSid = '' then
  begin
    if not OpenProcessToken(GetCurrentProcess, 8, Token) then  // TOKEN_QUERY
      RaiseException('OpenProcessToken: ' + SysErrorMessage(DLLGetLastError));
    try
      SetLength(Data, 256);
      // TokenUser：指標與屬性各 4 個位元組，後面接著 SID
      if not GetTokenInformation(Token, 1, Data, 256, Size) or (NumberAt(Data, 8, 1) <> 1) then
        RaiseException('GetTokenInformation: ' + SysErrorMessage(DLLGetLastError));
      CurrentSid := SidAt(Data, 8);
    finally
      CloseHandle(Token);
    end;
  end;
  Result := CurrentSid;
end;

// ---- 排程工作（D36）。根資料夾由這台電腦的所有帳號共用，所以只認以目前使用者身分執行的；
// 它也可能屬於免安裝 zip：不是指向安裝資料夾的就不能動 ----

function TaskFolder: Variant;
var
  Service: Variant;
begin
  Service := CreateOleObject('Schedule.Service');
  Service.Connect;
  Result := Service.GetFolder('\');
end;

// 與 fileatlas.platform.service._find_task 相同：名稱被其他帳號用掉時，後面會加上「 (8 個英數字)」
function IsTaskName(const Name, Base: String): Boolean;
begin
  Result := (CompareText(Name, Base) = 0) or
    ((Length(Name) = Length(Base) + 11) and (CompareText(Copy(Name, 1, Length(Base) + 2), Base + ' (') = 0));
end;

function IsOwnTask(const Task: Variant): Boolean;
var
  Xml: Variant;
  User: String;
begin
  Result := False;
  try
    Xml := CreateOleObject('Msxml2.DOMDocument.6.0');
    Xml.async := False;
    Xml.loadXML(Task.Xml);
    // COM 的 Principal.UserId 只有帳號名稱，不同網域可能同名；XML 裡是 SID
    User := Xml.selectSingleNode('/*/*[local-name()="Principals"]/*[local-name()="Principal"]/*[local-name()="UserId"]').text;
    Result := CompareText(User, UserSid) = 0;
  except
    Log('不是目前使用者的排程工作：' + GetExceptionMessage);  // 例如以群組身分執行的，沒有 UserId
  end;
end;

// 沒有這個工作時引發例外
function GetTask(const Base: String): Variant;
var
  Folder, Tasks, Task: Variant;
  I: Integer;
begin
  Folder := TaskFolder;
  Tasks := Folder.GetTasks(1);  // TASK_ENUM_HIDDEN
  for I := 1 to Tasks.Count do
  begin
    Task := Tasks.Item(I);
    if IsTaskName(Task.Name, Base) then
      if IsOwnTask(Task) then
      begin
        Result := Task;
        Exit;
      end;
  end;
  RaiseException(Base);
end;

// 排程工作要執行的程式；沒有這個工作時回傳空字串
function TaskTarget(const Base: String): String;
var
  Task: Variant;
begin
  Result := '';
  try
    Task := GetTask(Base);
    Result := Task.Definition.Actions.Item(1).Path;
  except
    Log('沒有排程工作：' + GetExceptionMessage);
  end;
end;

function ResidentNotInstalledHere: Boolean;
begin
  Result := not InInstallDir(TaskTarget(TaskName));
end;

function TaskRunning: Boolean;
var
  Task: Variant;
begin
  Result := False;
  try
    Task := GetTask(TaskName);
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
    Task := GetTask(TaskName);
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
    Task := GetTask(TaskName);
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
  Result := not DirExists(Dir);  // 列不出內容時不能當成空的
  if FindFirst(AddBackslash(Dir) + '*', Rec) then
  try
    Result := True;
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

// ---- 這台電腦的其他帳號：能改寫程式就能以使用者的身分執行。安裝前確認資料夾與所有上層，複製檔案前再確認一次；
// 判斷方式與 fileatlas.platform.acl 相同，讀不到權限時一律當成不安全 ----

// 解開連結之後的實際位置，還不存在的部分照原樣接在後面；查不到、或不在有代號的本機磁碟時回傳空字串
function FinalPath(Dir: String): String;
var
  Handle: THandle;
  Rest, Buffer: String;
  Size: LongWord;
begin
  Result := '';
  Rest := '';
  while not DirExists(Dir) and (ExtractFileDir(Dir) <> Dir) do
  begin
    Rest := '\' + ExtractFileName(Dir) + Rest;
    Dir := ExtractFileDir(Dir);
  end;
  Handle := OpenFile(Dir, 0, 7, 0, 3, $02000000, 0);  // OPEN_EXISTING、FILE_FLAG_BACKUP_SEMANTICS（資料夾需要）
  if Handle = $FFFFFFFF then  // INVALID_HANDLE_VALUE
    Exit;
  SetLength(Buffer, 4096);
  Size := GetFinalPathNameByHandle(Handle, Buffer, 4096, 0);
  CloseHandle(Handle);
  if (Size > 6) and (Size < 4096) and (Copy(Buffer, 1, 4) = '\\?\') and (Buffer[6] = ':') then
    Result := RemoveBackslashUnlessRoot(RemoveBackslash(Copy(Buffer, 5, Size - 4)) + Rest);
end;

function FullInstallDir: String;
begin
  Result := RemoveBackslashUnlessRoot(ExpandFileName(InstallDir));
end;

// 預設位置所在的資料夾，本來就只有使用者自己能寫入：不更動權限，也不擋
function InLocalAppData(const Dir: String): Boolean;
var
  Real, Local: String;
begin
  Real := FinalPath(Dir);
  Local := FinalPath(ExpandConstant('{localappdata}'));
  if (Real = '') and (Local = '') then  // 使用者資料夾掛載在沒有代號的磁碟
    Result := SameOrInside(Dir, ExpandConstant('{localappdata}'))
  else
    Result := (Real <> '') and (Local <> '') and SameOrInside(Real, Local);
end;

// 擁有者與 DACL（self-relative security descriptor）；讀不到時引發例外
function SecurityOf(const Path: String): AnsiString;
var
  Size: LongWord;
begin
  Result := '';
  Size := 0;
  GetFileSecurity(Path, 5, Result, 0, Size);  // OWNER、DACL
  SetLength(Result, Size);
  if (Size = 0) or not GetFileSecurity(Path, 5, Result, Size, Size) then
    RaiseException(SysErrorMessage(DLLGetLastError));
end;

// 去掉最後一段：同一台電腦或同一個網域的帳號，這部分相同
function SidDomain(const Sid: String): String;
var
  I: Integer;
begin
  I := Length(Sid);
  while (I > 0) and (Sid[I] <> '-') do
    I := I - 1;
  Result := Copy(Sid, 1, I);
end;

// 重新安裝 Windows 前的帳號、從別台電腦拿來的磁碟：SID 沒有對應的帳號，沒有人能用它登入
function HasNoAccount(const Data: AnsiString; Offset: Integer): Boolean;
var
  Sid: AnsiString;
  Name, Domain: String;
  I: Integer;
  NameSize, DomainSize, Use: LongWord;
begin
  Result := False;
  if SidDomain(SidAt(Data, Offset)) = SidDomain(UserSid) then
    Exit;  // 網域離線時也查不到，不能當成不存在
  SetLength(Sid, 8 + 4 * NumberAt(Data, Offset + 1, 1));
  for I := 1 to Length(Sid) do
    Sid[I] := Data[Offset + I];
  NameSize := 512;
  DomainSize := 512;
  SetLength(Name, NameSize);
  SetLength(Domain, DomainSize);
  if not LookupAccountSid(0, Sid, Name, NameSize, Domain, DomainSize, Use) then
    Result := DLLGetLastError = 1332;  // ERROR_NONE_MAPPED
end;

// 不是使用者自己，也不是本來就能控制整台電腦的 SYSTEM、Administrators、TrustedInstaller；
// S-1-3-4 是擁有者（另外檢查），S-1-15-… 是 Windows 應用程式的沙箱，不是帳號
function IsOtherAccount(const Data: AnsiString; Offset: Integer): Boolean;
var
  Sid: String;
begin
  Sid := SidAt(Data, Offset);
  Result := (Sid <> UserSid) and (Sid <> 'S-1-5-18') and (Sid <> 'S-1-5-32-544') and (Sid <> 'S-1-3-4') and
    (Sid <> 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464') and (Copy(Sid, 1, 7) <> 'S-1-15-');
  if Result then
    Result := not HasNoAccount(Data, Offset);
end;

function OwnedByOther(const Path: String): Boolean;
var
  Data: AnsiString;
begin
  Result := True;
  try
    Data := SecurityOf(Path);
    Result := (NumberAt(Data, 4, 4) = 0) or IsOtherAccount(Data, NumberAt(Data, 4, 4));
  except
    Log('查不到擁有者：' + Path + '：' + GetExceptionMessage);
  end;
end;

// 其他帳號是擁有者（隨時可以改權限），或有 Rights 裡的任何一項
function OthersCan(const Path: String; Rights: LongWord): Boolean;
var
  Data: AnsiString;
  At, I, Kind: Integer;
  Mask: LongWord;
begin
  Result := True;
  if OwnedByOther(Path) then
    Exit;
  try
    Data := SecurityOf(Path);
    At := NumberAt(Data, 16, 4);
    if At = 0 then
      Exit;  // 沒有 DACL（例如 FAT、exFAT）：所有人都能寫入
    I := NumberAt(Data, At + 4, 2);
    At := At + 8;
    while I > 0 do
    begin
      Kind := NumberAt(Data, At, 1);
      Mask := NumberAt(Data, At + 4, 4);
      // 0、9 是允許，4、5、11 是檔案用不到的其他允許格式；旗標 8 只給底下繼承
      if ((Kind = 0) or (Kind = 9) or (Kind = 4) or (Kind = 5) or (Kind = 11)) and
        ((NumberAt(Data, At + 1, 1) div 8) mod 2 = 0) and ((Mask and Rights) <> 0) then
        if (Kind = 4) or (Kind = 5) or (Kind = 11) or IsOtherAccount(Data, At + 8) then
          Exit;
      At := At + NumberAt(Data, At + 2, 2);
      I := I - 1;
    end;
    Result := False;
  except
    Log('讀不到權限：' + Path + '：' + GetExceptionMessage);
  end;
end;

// 其他帳號可以整個換掉（刪除、改名、改權限）的上層資料夾；沒有時為空字串
function ReplaceableParent(Dir: String): String;
var
  Rights: LongWord;
begin
  Result := '';
  while (Result = '') and (ExtractFileDir(Dir) <> Dir) do
  begin
    Dir := ExtractFileDir(Dir);
    Rights := ReplaceRights;
    if ExtractFileDir(Dir) = Dir then
      Rights := RootReplaceRights;
    if DirExists(Dir) and OthersCan(Dir, Rights) then
      Result := Dir;
  end;
end;

// 升級到安裝紀錄裡的位置
function IsRecordedDir: Boolean;
begin
  Result := (WizardForm.PrevAppDir <> '') and IsFileAtlasDir(InstallDir) and
    (CompareText(FinalPath(WizardForm.PrevAppDir), FinalPath(FullInstallDir)) = 0);
end;

// 只有使用者、SYSTEM、Administrators 可以寫入，其他帳號只能讀取；在使用者資料夾底下時不能讀取。
// New 為 True 時建立資料夾，已經存在就失敗；否則換掉原本的全部權限，並套用到底下繼承的項目
function ProtectDir(const Dir: String; New: Boolean): Boolean;
var
  Sddl: String;
  Descriptor, Present, Dacl, Defaulted: LongWord;
  Attributes: TSecurityAttributes;
begin
  Result := False;
  Sddl := 'D:P(A;OICI;FA;;;' + UserSid + ')(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)';
  if not SameOrInside(Dir, GetEnv('USERPROFILE')) then
    Sddl := Sddl + '(A;OICI;0x1200a9;;;BU)';
  if not ConvertSddl(Sddl, 1, Descriptor, 0) then
    Exit;
  if New then
  begin
    Attributes.Size := 12;
    Attributes.Descriptor := Descriptor;
    Attributes.Inherit := 0;
    Result := CreateDirectory(Dir, Attributes);
  end
  else if GetSecurityDescriptorDacl(Descriptor, Present, Dacl, Defaulted) then
    Result := SetNamedSecurityInfo(Dir, 1, $80000004, 0, 0, Dacl, 0) = 0;  // SE_FILE_OBJECT；DACL，不繼承
  LocalFree(Descriptor);
end;

// 從最上層開始建立還不存在的資料夾：一開始就限制權限，中間沒有其他帳號可以寫入的時候
function CreateDirs(const Dir: String): Boolean;
begin
  Result := DirExists(Dir);
  if Result or (ExtractFileDir(Dir) = Dir) then
    Exit;
  Result := CreateDirs(ExtractFileDir(Dir));
  if Result then
    Result := ProtectDir(Dir, True);
  if Result then
  begin
    SetArrayLength(NewDirs, GetArrayLength(NewDirs) + 1);
    NewDirs[GetArrayLength(NewDirs) - 1] := Dir;
  end;
end;

// 沒有裝成時，刪掉這次新建的空資料夾
procedure RemoveNewDirs;
var
  I: Integer;
begin
  for I := GetArrayLength(NewDirs) - 1 downto 0 do
    RemoveDir(NewDirs[I]);
  SetArrayLength(NewDirs, 0);
end;

// [Dirs] 用
function HasNewDir(Index: Integer): Boolean;
begin
  Result := Index < GetArrayLength(NewDirs);
end;

function NewDir(Index: String): String;
begin
  Result := NewDirs[StrToInt(Index)];
end;

// 資料夾裡第一個屬於其他帳號、或其他帳號可以改寫的項目；沒有時為空字串
function ForeignItem(const Dir: String): String;
var
  Rec: TFindRec;
begin
  Result := '';
  if FindFirst(AddBackslash(Dir) + '*', Rec) then
  try
    repeat
      if (Rec.Name <> '.') and (Rec.Name <> '..') then
        if OthersCan(AddBackslash(Dir) + Rec.Name, WriteRights) then
          Result := AddBackslash(Dir) + Rec.Name;
    until (Result <> '') or not FindNext(Rec);
  finally
    FindClose(Rec);
  end;
end;

// 不能安裝在這裡的原因；可以時回傳空字串
function DirProblem: String;
var
  Dir, Real, Data, Parent: String;
begin
  Result := '';
  Dir := FullInstallDir;
  Real := FinalPath(Dir);
  Data := ExpandConstant('{#DataDir}');
  if SameOrInside(Dir, Data) or SameOrInside(Data, Dir) or
    ((Real <> '') and (SameOrInside(Real, FinalPath(Data)) or SameOrInside(FinalPath(Data), Real))) then
    Result := FmtMessage(CustomMessage('DirOverlap'), [Dir, Data])
  else if FileExists(AddBackslash(Dir) + 'portable') then
    Result := FmtMessage(CustomMessage('DirPortable'), [Dir])
  else if not IsEmptyOrMissing(Dir) and not IsFileAtlasDir(Dir) then
    Result := FmtMessage(CustomMessage('DirNotEmpty'), [Dir])
  else if InLocalAppData(Dir) then
  begin
    if DirExists(Dir) and not IsFileAtlasDir(Dir) and OwnedByOther(Dir) then
      Result := FmtMessage(CustomMessage('DirOtherOwner'), [Dir]);
  end
  else if (Real = '') or (DirExists(Real) and OwnedByOther(Real)) then
    Result := FmtMessage(CustomMessage('DirOtherOwner'), [Dir])
  else if not IsRecordedDir then
  begin
    // 只升級、不擋：程式本來就在那裡，擋下來只會讓使用者留在舊版（見 WarnSharedParent）
    Parent := ReplaceableParent(Real);
    if Parent <> '' then
      Result := FmtMessage(CustomMessage('DirSharedParent'), [Dir, Parent])
    else if CompareText(Real, Dir) <> 0 then
      Result := FmtMessage(CustomMessage('DirIsLink'), [Dir, Real]);
  end;
  if (Result = '') and not CanCreateIn(Dir) then
    Result := FmtMessage(CustomMessage('DirNoPermission'), [Dir]);
end;

// 建立安裝資料夾或收緊既有的權限，再確認一次擁有者、內容與權限。回傳不能使用的原因；在複製任何檔案之前呼叫
function SecureInstallDir: String;
var
  Dir, Item: String;
begin
  Result := '';
  Dir := FinalPath(FullInstallDir);
  if InLocalAppData(FullInstallDir) then
    Exit;
  if not CreateDirs(Dir) then
    Result := FmtMessage(CustomMessage('DirCannotProtect'), [Dir])
  else
  begin
    if OthersCan(Dir, WriteRights) then
      if not ProtectDir(Dir, False) then
        Log('無法收緊權限：' + Dir);
    if OthersCan(Dir, WriteRights) then  // 不看上面成功與否，只看實際的結果
      Result := FmtMessage(CustomMessage('DirCannotProtect'), [Dir])
    else
      Result := DirProblem;
  end;
  if Result = '' then
  begin
    Item := ForeignItem(Dir);
    if Item <> '' then
      Result := FmtMessage(CustomMessage('DirForeignItem'), [Item]);
  end;
end;

procedure WarnSharedParent;
var
  Dir, Parent, Text: String;
begin
  Dir := FullInstallDir;
  if InLocalAppData(Dir) or not IsRecordedDir then
    Exit;
  Parent := ReplaceableParent(FinalPath(Dir));
  if (Parent = '') and (CompareText(Dir, FinalPath(Dir)) <> 0) then
    Parent := ReplaceableParent(AddBackslash(Dir) + 'x');  // 經過連結：連結本身與它的上層也不能被換掉
  if Parent = '' then
    Exit;
  Text := FmtMessage(CustomMessage('UpgradeSharedParent'), [Dir, Parent]);
  if WizardSilent then
    Log(Text)
  else
    MsgBox(Text, mbInformation, MB_OK);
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

// 本機磁碟上的完整路徑。只看字串與磁碟機類型：開啟網路位置的檔案，會用使用者的帳號登入那台電腦
function IsLocalPath(const Path: String): Boolean;
var
  Kind: LongWord;
begin
  Result := (Length(Path) > 3) and (Path[2] = ':') and (Path[3] = '\');
  if Result then
  begin
    Kind := GetDriveType(Copy(Path, 1, 3));
    Result := (Kind = 2) or (Kind = 3) or (Kind = 6);  // 抽取式、固定、RAM 磁碟
  end;
end;

// Path 是某一份 FileAtlas 的執行檔時，把它的資料夾加進清單（不重複）
procedure AddCopy(Dirs: TStringList; const Path: String);
var
  Exe, Dir: String;
begin
  Exe := RemoveQuotes(Path);
  if IsLocalPath(Exe) and (Pos('fileatlas', Lowercase(ExtractFileName(Exe))) = 1) and FileExists(Exe) then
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
  AddCopy(Result, TaskTarget(TaskName));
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

// 安裝紀錄不見了（例如被清理工具刪掉），但程式還在：找回原本的位置（解開連結之後的）。
// 這是猜的，所以資料夾與執行檔都要屬於自己，而且其他帳號不能改寫或換掉
function LostInstall: String;
var
  Dirs: TStringList;
  Dir: String;
  I: Integer;
begin
  Result := '';
  Dirs := FindCopies;
  try
    for I := 0 to Dirs.Count - 1 do
    begin
      Dir := FinalPath(Dirs[I]);
      if (Result = '') and (Dir <> '') and not IsPortable(Dir) and FileExists(AddBackslash(Dir) + 'unins000.exe')
        and not OwnedByOther(Dir) and not OwnedByOther(AddBackslash(Dir) + 'unins000.exe')
        and not OwnedByOther(AddBackslash(Dir) + 'fileatlas.exe') then
        if InLocalAppData(Dir) then
          Result := Dirs[I]
        else if (ReplaceableParent(Dir) = '') and not OthersCan(Dir, WriteRights) then
          Result := Dir;
    end;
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

procedure LockLocation(Locked: Boolean);
begin
  WizardForm.DirEdit.ReadOnly := Locked;
  WizardForm.DirBrowseButton.Enabled := not Locked;
  if Locked then
  begin
    WizardForm.SelectDirBrowseLabel.Caption := CustomMessage('UpgradeCannotMove');
    WizardForm.DirEdit.Color := clBtnFace;
  end
  else
  begin
    WizardForm.SelectDirBrowseLabel.Caption := SetupMessage(msgSelectDirBrowseLabel);
    WizardForm.DirEdit.Color := clWindow;
  end;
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
  LockLocation(True);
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
    begin
      LockLocation(False);  // 原本的位置不能用：讓使用者改選其他位置
      SuppressibleMsgBox(Other, mbError, MB_OK, IDOK);
    end
    else if not WizardSilent and not IsFileAtlasDir(InstallDir) then
    begin
      Other := OtherCopies('');
      if Other <> '' then
        Result := MsgBox(FmtMessage(CustomMessage('OtherCopy'), [Other]), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
    end
    else
      WarnSharedParent;
  end
  else if (CurPageID = wpSelectTasks) and WizardIsTaskSelected('resident') then
  begin
    Other := TaskTarget(TaskName);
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
  if Result = '' then
    Result := SecureInstallDir;
  if Result <> '' then
  begin
    RemoveNewDirs;
    LockLocation(False);
    Exit;
  end;
  FirstInstall := not FileExists(ExpandConstant('{#DataDir}\fileatlas.yaml'));
  HadDesktopShortcut := AnyDesktopShortcut;  // 要在 [InstallDelete] 之前記下
  if InInstallDir(TaskTarget(TaskName)) and TaskRunning then
  begin
    RestartTask := True;
    StopTask;
  end;
  if not StopProcesses then
    Result := CustomMessage('StopFailed')
  else if not BackUpOldVersion then
    Result := FmtMessage(CustomMessage('ReplaceFailed'), [InstallDir]);
  if Result <> '' then
    RemoveNewDirs;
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

// 設定 App 直接升級時以安靜模式執行（D58）：完成或還原後把視窗開回來
procedure ReopenSettings;
var
  Code: Integer;
begin
  if not WizardSilent or not HasParam('/REOPEN') then
    Exit;
  if not Exec(AddBackslash(InstallDir) + 'fileatlasw.exe', 'app', InstallDir, SW_SHOWNORMAL, ewNoWait, Code) then
    Log('無法重新開啟設定視窗：' + SysErrorMessage(Code));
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
    if not RunCli('service install', 'ServiceFailed') and OtherWasRunning and not InInstallDir(TaskTarget(TaskName)) then
      StartTask;  // 沒有換成這一份：把原本的服務啟動回來
  end
  else if InInstallDir(TaskTarget(TaskName)) then
    RunCli('service install --icon-only', 'ServiceFailed');  // 舊版開啟的常駐沒有系統匣圖示（D56）
  if RestartTask then
    StartTask;
  ReopenSettings;  // 放在最後：資料庫升級前開啟只會看到版本錯誤
end;

// 升級中途取消或失敗：還原舊版，再把停掉的服務啟動回來
procedure DeinitializeSetup;
var
  Restored: Boolean;
begin
  Restored := BackedUp;
  if BackedUp then
    RestoreOldVersion;
  RemoveNewDirs;  // 只會刪掉空的：安裝完成時不受影響
  if RestartTask then
    StartTask;
  if Restored then
    ReopenSettings;
end;

// ---- 移除 ----

// 兩個工作各自判斷：另一個可能已經改成指向別份 FileAtlas，或被使用者刪掉
procedure RemoveTask(const Base: String);
var
  Folder, Task: Variant;
begin
  if not InInstallDir(TaskTarget(Base)) then
    Exit;
  try
    Task := GetTask(Base);
    Folder := TaskFolder;
    Folder.DeleteTask(Task.Name, 0);
  except
    SuppressibleMsgBox(FmtMessage(CustomMessage('RemoveTaskFailed'), [Base, GetExceptionMessage]),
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
    // 先移除排程工作再結束行程：工作設有失敗後重試，順序相反時可能又被啟動
    RemoveTask(IconTaskName);
    if InInstallDir(TaskTarget(TaskName)) then
      StopTask;
    RemoveTask(TaskName);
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
