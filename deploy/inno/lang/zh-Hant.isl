; 繁體中文：這個產品自己的文字；安裝程式的一般訊息在 ..\ChineseTraditional.isl
[Messages]
FinishedLabel=FileAtlas 已安裝完成。%n%n下一步：從開始功能表開啟「FileAtlas 設定」，加入要掃描的資料夾、啟動服務、建立 API key%n進階設定：%LOCALAPPDATA%\fileatlas\fileatlas.yaml%n%n【試用版】請先用不重要的小資料夾試用，不要指定整顆磁碟（例如 D:\）或整個使用者資料夾；重要檔案請先備份。
FinishedLabelNoIcons=FileAtlas 已安裝完成。%n%n【試用版】請先用不重要的小資料夾試用，不要指定整顆磁碟（例如 D:\）或整個使用者資料夾；重要檔案請先備份。
UninstalledAll=%1 已移除。%n%n以下項目不會自動處理：%n・Claude Desktop 等程式的 MCP 設定中指向 fileatlas.exe 的項目%n・曾經允許的防火牆規則（刪除需要系統管理員）%n・被掃描資料夾裡的 .fileatlasdelete

[CustomMessages]
LanguageCode=zh-Hant
SettingsShortcut=FileAtlas 設定
CommandShortcut=FileAtlas 命令列
DesktopIcon=在桌面建立「FileAtlas 設定」捷徑
AddPathTask=讓終端機可以直接執行 fileatlas 指令（加入使用者的 PATH）
AddPathFailed=無法把 %1 加入 PATH。FileAtlas 仍可正常使用；要在終端機執行，請從開始功能表開啟「FileAtlas 命令列」。
StartupGroup=自動啟動 FileAtlas 服務（之後可在「FileAtlas 設定」切換）：
StartupNone=不自動啟動
ResidentTask=登入 Windows 時啟動
OpenSettingsFirst=開啟「FileAtlas 設定」，加入要掃描的資料夾
LaunchSettings=開啟 FileAtlas 設定
ProjectPage=GitHub 專案頁面(&G)
OpenPageFailed=無法開啟瀏覽器，請自行前往：%n%1
StartTaskFailed=無法重新啟動背景服務：%1%n下次登入時會自動啟動，也可以在「FileAtlas 設定」查看。
RestoreFailed=無法還原舊版的 %1，請重新執行安裝程式。
DirOverlap=%1 和設定、索引資料庫的資料夾（%2）重疊，移除程式時可能刪到資料。請改用其他位置。
DirPortable=%1 是免安裝版（攜帶模式）的資料夾，請改用其他位置。
DirNotEmpty=%1 裡已經有其他檔案，請改用空的或新的資料夾。
DirNoPermission=沒有權限寫入 %1。安裝程式不使用系統管理員權限，請改用自己可以寫入的位置。
DirOtherOwner=%1 屬於這台電腦的其他帳號，對方可以換掉裡面的程式，請改用其他資料夾。
UpgradeInPlace=這台電腦已經安裝 FileAtlas %1，會在原本的位置換成 %2：
Downgrade=已經安裝較新的 FileAtlas %1，這個安裝檔是 %2。%n%n舊版讀不懂新版的索引資料庫，所以不能換回舊版。請到 GitHub 專案頁面下載最新版。
OtherCopy=這台電腦還有另一份 FileAtlas：%n%n%1%n每一份各有自己的設定、索引和 API key，只有一份能設成登入時自動啟動。只想保留一份時，請先按「否」，處理原本那一份再安裝。%n%n仍要再安裝一份嗎？
PortableCopy=免安裝版
MemoOtherCopies=這台電腦上的其他 FileAtlas（不會更動）：
UpgradeCannotMove=升級時不能更改位置。要換位置，請先移除 FileAtlas（選擇保留資料），再重新安裝。
OtherResident=已經有另一份 FileAtlas 設成登入時自動啟動：%n%n%1%n%n繼續的話會停止它，改成啟動這次安裝的版本。要繼續嗎？
MemoData=設定與索引資料庫：
MemoUpgrade=升級：
MemoUpgradeStop=會先結束執行中的 FileAtlas（設定視窗、服務、MCP 連線）。
MemoUpgradeKeep=設定與索引資料庫會保留。
StopFailed=無法結束執行中的 FileAtlas，請手動結束後再試一次。
ReplaceFailed=無法更換 %1 裡的檔案，請關閉正在使用這個資料夾的程式後再試一次。
MigrateFailed=建立或升級資料庫失敗：%1%n%n排除問題後可在命令列執行：%n%2
ServiceFailed=設定登入時自動啟動失敗：%1%n%n排除問題後可在命令列執行：%n%2
StatusMigrate=正在準備資料庫…
StatusAutostart=正在設定自動啟動…
RemoveTaskFailed=無法刪除排程工作「%1」，請在「工作排程器」手動刪除。%n%2
AskDeleteData=要一併刪除索引資料庫、設定與日誌嗎？%n%n%1%n%n刪除後無法復原：變更歷史、agent 紀錄、API key 與遮蔽用的金鑰都會消失。%n用其他方式安裝的 FileAtlas 也使用這個資料夾。被掃描的檔案不受影響。%n%n選「否」會保留，重新安裝後可以接續使用。
DeleteDataFailed=無法完全刪除 %1，請手動刪除。
UninstallStopFailed=無法結束執行中的 FileAtlas，部分檔案可能刪不掉。
