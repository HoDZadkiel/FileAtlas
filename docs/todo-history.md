# FileAtlas 進度紀錄（M1～M16）

> **已停用（2026-12-24）**：待辦的正本改為根目錄的 `todo.md`，本檔只留作歷史紀錄，不再更新；未勾選的項目以新的 `todo.md` 為準。
> 同名的 HTML 由 `uv run python src/scripts/todo_to_html.py` 產生，不要手改。
> 格式：`## 分頁`、`### 小節`、`- [ ]` 未完成、`- [x]` 已完成，縮排兩格為子項目；行尾 `（來源：…）` 標出處。完成的項目勾選後保留，不刪除；網頁的「未完成」分頁會自動彙整。
> 里程碑細節以 `docs/architecture.md` §8、§12 為準；工作紀錄見 `DEVLOG.md`。

已停用（2026-12-24），目前的待辦見根目錄 `todo.md`。

## M1～M5 核心

### 起步與設計

- [x] 建立專案骨架，完成套件調研（`docs/package-research.html`）：Windows、Linux 都能不靠 Docker 執行（來源：DEVLOG 2026-10-04）
- [x] 架構定案 D1～D19：掃描器只讀、agent 只查索引、所有變更都要先提出 Plan；完成 `docs/architecture.md`、`.html`、`.drawio`（來源：DEVLOG 2026-10-04）
- [x] 建立私人 GitHub repo，加上 Apache-2.0 授權（來源：DEVLOG 2026-10-19）

### M1：骨架與掃描

- [x] 設定檔、核心資料表（SQLite 與 PostgreSQL 共用）、migration、Windows／POSIX 目錄掃描（來源：DEVLOG 2026-10-04）
- [x] 增量判斷；大量刪除時先停下等人確認的安全閥（來源：DEVLOG 2026-10-04）
- [x] 使用者檢查 M1（來源：DEVLOG 2026-10-04）

### M2：特徵擷取與變更歷史

- [x] Extractor plugin：類型、hash、文字、圖片、PDF、Office；敏感檔與只在雲端的檔案不讀內容（來源：DEVLOG 2026-10-04）
- [x] 變更歷史與搬移偵測：檔案或資料夾搬走、改名後沿用原編號（來源：DEVLOG 2026-10-04）
- [x] 使用者檢查 M2（來源：DEVLOG 2026-10-04）

### M3：查詢介面

- [x] AtlasService、REST、MCP（stdio 與 HTTP），共用同一套查詢（來源：DEVLOG 2026-10-04）
- [x] API key 驗證、所有查詢寫入 audit log、masked 假名顯示（來源：DEVLOG 2026-10-04）
- [x] 使用者檢查 M3（來源：DEVLOG 2026-10-04）

### M4：Plan

- [x] agent 提出 Plan、驗證規則、改名樣板、只能在 CLI 核准（來源：DEVLOG 2026-10-04）
- [x] 匯出可自行執行的腳本（PowerShell／sh）（來源：DEVLOG 2026-10-04）
- [x] 使用者檢查 M4（來源：DEVLOG 2026-10-04）

### M5：Executor 與常駐服務

- [x] Executor：不覆寫、不跨磁碟、遇錯即停、可還原；移除改為移入隔離區（來源：DEVLOG 2026-10-04）
- [x] `fileatlas serve`：排程掃描與執行、metrics、Docker 部署檔（來源：DEVLOG 2026-10-04）
- [x] Linux 與 Docker 實測，修正 PostgreSQL 加總的型別問題（來源：git 2026-10-19）
- [x] 依檔案內容（不是副檔名）選擇 extractor；增量與完整掃描並用，agent 可要求完整掃描（來源：git 2026-10-19）
- [x] 決定不支援 Docker Swarm（來源：git 2026-10-19）

## M6～M11 搜尋與網頁

### M6a：標籤與全文搜尋

- [x] 規則標籤、內文擷取、全文搜尋（FTS5／pg_trgm）（來源：git 2026-10-19）

### M7：Executor 安全強化（D25～D29）

- [x] 取代既有檔案時保留舊檔、中斷復原、移除門檻、hash 驗證、purge 加強、操作紀錄、單步還原（來源：git 2026-10-19）

### M8：唯讀網頁介面（D30）

- [x] 帳密登入；瀏覽、搜尋、檔案詳情、重複檔、變更歷史、統計、Plan，全部唯讀（來源：git 2026-10-20）

### M8 之後的補強

- [x] GitHub Actions CI：Windows、Linux、PostgreSQL 16（來源：git 2026-10-20）
- [x] 變更歷史保留期限（D10，預設 365 天）與 `history prune`（來源：DEVLOG 2026-10-21）
- [x] JSON 格式日誌（來源：DEVLOG 2026-10-21）
- [x] Linux、macOS 上不覆寫的原子改名（來源：DEVLOG 2026-10-21）
- [x] 同一個資料庫只允許一個 worker（租約）（來源：DEVLOG 2026-10-21）
- [x] 搬移的檔案沿用既有特徵，不重讀內容（來源：DEVLOG 2026-10-21）
- [x] 有新工作時立即喚醒 worker（PostgreSQL 用 LISTEN／NOTIFY）（來源：DEVLOG 2026-10-21）
- [x] 可掃描 POSIX 超長路徑（來源：DEVLOG 2026-10-21）
- [x] 舊版 Office（doc／xls／ppt）擷取測試（來源：DEVLOG 2026-10-21）

### M9：網頁前端改用 Vue 3（D31）

- [x] Vue 3＋Vite＋TypeScript 重寫，功能與 M8 相同；安裝與執行不需要 Node（來源：DEVLOG 2026-10-24）
- [x] 網頁介面設計準則 `docs/ui-guidelines.md`（來源：DEVLOG 2026-10-24）
- [x] 補上畫面沒有顯示的欄位，E2E 測試增為 6 項（來源：DEVLOG 2026-10-24）
- [x] 確認 CI 新增的 `web`、`e2e` job 第一次執行通過（來源：DEVLOG 2026-12-12）
- [x] 使用者檢查 M9 並合併 PR HoDZadkiel/FileAtlas#16（來源：DEVLOG 2026-10-24）
- [x] 手動驗收：Windows、Linux 以 `uv run fileatlas serve` 原生執行（不裝 Node）開 `/ui`，含深色模式與手機寬度（來源：architecture.md §11.5）
  - [x] Windows（2026-12-16，Chromium）：1440px／390px × 淺色／深色 × clear／masked 共 80 個畫面，無破版、無對比不足、無 CSP 違規；E2E 6 項通過
  - [x] Linux（2026-12-16，WSL2 Ubuntu 26.04，Windows 的 Chromium 經 localhost 連入）：84 個畫面，另含 Linux 特有檔名（`:`、`?`、反斜線、大小寫同名、非 UTF-8、HTML 標籤）；完整測試 509 項通過
- [x] 在檔案詳情／Plan 內容頁切換 target 時，不再用舊編號查新 target（原本多一次 404）（2026-12-16；來源：DEVLOG 2026-12-16）
- [x] CI 補上 `web`、`e2e` job（來源：DEVLOG 2026-12-12）
- [x] `--faint` 色只有 2.6:1（淺）／3.8:1（深），不符 AA；仍用於文字的地方：`Pager.vue`「已顯示全部」、`TargetPicker.vue` 相對時間等。改用 `--muted` 或調深 `--faint`，改完重新建置產物（來源：DEVLOG 2026-10-24）→ 文字改用 `--muted`，`--faint` 只留給圖示與裝飾（2026-12-15）
- [ ] Nextcloud 用戶端的「忽略的檔案」加入 `node_modules`（來源：DEVLOG 2026-10-24）
- [ ] 正式 logo 與主色定案後回填 `docs/ui-guidelines.md` §5.1（來源：DEVLOG 2026-10-24）

### M10：部署共通基礎（D33、D34）

- [x] 掃描與執行可用不同路徑（`exec_root`）、部署 profile、攜帶模式、內建排除、大小寫偵測、資料庫位置檢查（來源：git 2026-10-20）
- [x] CI 加入 macOS；修正 macOS 上只改大小寫的改名（來源：git 2026-10-20）
- [x] 使用者檢查 M10 並合併 PR HoDZadkiel/FileAtlas#14（來源：DEVLOG 2026-10-24）

### M11：NAS 管理（已取消）

- 2026-12-13 決定取消：NAS 由使用者自行掛載到電腦，掃描的穩健性併入 M12（來源：DEVLOG 2026-12-13）

## M12～M14 部署與平台

### M12：共享儲存與 Executor 安全（D35）

- [x] M12：共享儲存的穩健性與 Executor 安全：網路檔案系統偵測與穩健性、Samba 整合測試、掛載指南、`min_idle_minutes`、兩個掛載的一致性檢查、隔離區可見性、斷線中止後的復原（來源：architecture.md §8）
- [x] 使用者檢查 M12 並合併分支 `claude/m12-shared-storage`（來源：DEVLOG 2026-12-13）→ PR HoDZadkiel/FileAtlas#18 已合併（2026-12-15）
- [x] 掃描端：網路錯誤分類、連續出錯就中止、列目錄逾時、讀取限速、掛載消失檢查（來源：DEVLOG 2026-12-13）
- [x] Executor：檔案閒置時間、兩個掛載是否一致、隔離區位置可設定、斷線時停下待復原（來源：DEVLOG 2026-12-13）
- [x] NAS 掛載指南 `docs/nas-mount.md` 與掃描效能測試工具（來源：DEVLOG 2026-12-13）
- [x] undo 中途共享斷線比照 execute 停下待復原（來源：DEVLOG 2026-12-13）
- [x] cifs 整合測試（`test_cifs.py`）在 2026-12-15 之後沒有重跑 → 2026-12-23 以 `d53be1a` 在 WSL2 的臨時容器（Samba＋真正的 cifs 掛載）重跑，5 項全部通過（SQLite，範圍同 CI 的 samba job）（來源：DEVLOG 2026-12-23）
- [ ] M12 實機驗收：依 `docs/nas-mount.md` §7 在 Windows、Linux 各跑一次（macOS 併入 M14）（來源：architecture.md §12.4）

### M13：Windows 免安裝版與背景常駐（D36）

- [x] M13：Windows 免安裝 exe：PyInstaller onedir、攜帶模式、工作排程器常駐（另含 Linux systemd --user）、CI 建置與冒煙測試（來源：architecture.md §8）
- [x] 使用者檢查 M13；M12 合併後把 `claude/m13-windows-exe` 的 PR 目標改為 main 再合併（來源：DEVLOG 2026-12-13）→ PR HoDZadkiel/FileAtlas#19 已合併（2026-12-15）
- [x] Linux systemd 常駐：kill -9、重新開機（linger）、登出再登入後自動啟動、移除（2026-12-23，duet 在容器內以 systemd 模擬；實體機器重新開機選做）（來源：DEVLOG 2026-12-23）
- [x] 免安裝版沒有解除封鎖時，設定 App（`fileatlas app`）無法啟動（2026-12-23 修正：啟動前檢查並提示解除封鎖的指令，手冊已更正）：.NET 拒絕載入帶下載標記的 `Python.Runtime.dll`，只顯示技術錯誤；手冊寫的「SmartScreen 選仍要執行」也不能解決。要給出清楚的提示並修正手冊（來源：DEVLOG 2026-12-23）
- [ ] M13 實機驗收：解壓 CI 的 zip、`Unblock-File`、`service install` 後登出再登入確認自動啟動、Claude Desktop 以 `fileatlas.exe mcp` 連線（來源：docs/usage.md「Windows 免安裝版」）
  - [x] 本機建置的 zip 解壓後執行（2026-12-23，`2499b46`；Actions 停用中，沒有 CI 的 zip）：`smoke_exe.py` 全部通過，含資料庫建立、掃描、`/ui`、MCP 列出 tool、無視窗版日誌（來源：DEVLOG 2026-12-23）
  - [x] `service install` 後登出再登入確認自動啟動（2026-12-23，本機打包的 `2499b46`）：登入時由排程工作啟動新行程，`/ui/` 回應 200（來源：DEVLOG 2026-12-23）
  - [x] 帶網路下載標記的 zip 解壓後，以 `Unblock-File` 解除封鎖能執行（2026-12-23，`8e9ed2e`；標記為模擬，沒有測 SmartScreen 畫面）：CLI、serve、MCP 與設定視窗都正常（來源：DEVLOG 2026-12-23）
  - [x] 真實 agent（agy CLI 1.5.20）以免安裝版 `fileatlas.exe mcp` 連線並查詢（2026-12-23，`2499b46`）（來源：DEVLOG 2026-12-23）
  - [ ] Claude Desktop 以 `fileatlas.exe mcp` 連線

### M14：macOS 原生

- [x] M14：macOS 原生：launchd 常駐、TCC 權限指南、Apple Silicon onedir 打包（tar.gz）、CI 建置與 launchd 冒煙測試、Release 同時發行兩個平台（來源：architecture.md §8）
- [x] 使用者檢查 M14；M13 合併後把 `claude/m14-macos` 的 PR 目標改為 main 再合併（來源：DEVLOG 2026-12-14）→ PR HoDZadkiel/FileAtlas#20 已合併（2026-12-15）
- [ ] M14 實機驗收（需要 Mac）：`xattr` 放行後能執行、TCC 未授權時「文件」記成 permission 錯誤、授權後掃得到、iCloud 只在雲端的檔案不觸發下載（D7）、登出再登入後 LaunchAgent 自動啟動、升級後重新授權；M12 掛載指南 §7 的 macOS 部分（來源：docs/usage.md「macOS 版」）

### 發行

- [x] 重新打包免安裝版與安裝程式（`44488ff`），含 CSV 與封鎖提示的修正（來源：DEVLOG 2026-12-23）
- [ ] 第一次發行：把 `__version__` 改成要發行的版本，推送同名 `v*` tag，到 GitHub 檢查草稿 Release 後發布（來源：architecture.md §12.5）
- [ ] 恢復 GitHub Actions 時：`release.yml` 加上 `--installer` 並發行 setup.exe（來源：architecture.md §14.4）

## M15～M16 權限與安裝

### M15a：Agent 權限（D37～D42）

- [x] M15 設計確認：里程碑順序（M12 前或 M14 後）、「改名」權限是否含 move／mkdir、本機設定 App 技術選型（來源：architecture.md §13.4）→ 先 M15a 再 M15b；rename 含 move／mkdir；App 用 pywebview＋Vue（2026-12-15）
- [x] M15a：權限細分、目錄白名單、`.fileatlasdelete`、永久移除（人工核准）、agent 紀錄補齊與 `audit list`、臨時模式（來源：architecture.md §13）
- [x] 使用者檢查 M15a；M14 合併後把 `claude/m15a-permissions`（疊在 `claude/m15-design` 上）的 PR 目標改為 main 再合併（來源：DEVLOG 2026-12-15）→ 審查修正後 PR HoDZadkiel/FileAtlas#21 已合併（2026-12-15）
- [x] M15a 手動驗收（2026-12-23 完成，使用者確認）：以真實 agent（Claude Desktop／Code）用白名單 key 查詢、提出永久移除並在 CLI 核准、`serve --run-mode ephemeral` 閒置結束（來源：docs/usage.md）
  - [x] 免安裝版 `fileatlas.exe mcp`（MCP client，2026-12-16）：白名單外查詢回 not_found、提出永久移除、核准輸入錯誤時不核准、audit 記錄完整；stdio 與 `serve --run-mode ephemeral` 閒置 1 分鐘後都自行結束
  - [x] Claude duet 第一輪（2026-12-16，`cdb71cf`，雲端容器）：第 1、2、4、7、8 節通過，沒有失敗；8 項疑點與建議已修正
  - [x] 第二輪（2026-12-16，`d584568`，WSL2）：真實 Claude Code 連線、使用者本人核准、第 6 節與 F3、F4 通過
  - [x] 使用者對核准畫面的意見（U1、U2）：改善排版與配色、強調重點 → 已重新設計（2026-12-17）
  - [x] 使用者確認新的核准畫面 → 2026-12-23 通過（一般移除、超過門檻、永久刪除三種畫面）（來源：DEVLOG 2026-12-23）
  - [x] 以 Claude Code 實際連線，並由使用者在 CLI 輸入 `DELETE <數量>` 核准執行（2026-12-16，WSL2）
  - 選做，未執行：以 Claude Desktop 連線 Windows 免安裝版（併入 M13 實機驗收）

### M15b：本機設定 App（D43）

- [x] M15b：本機設定 App（模式切換、key 權限、白名單勾選、紀錄檢視；依賴 M13／M14）（來源：architecture.md §13）→ `fileatlas app`（2026-12-15）
- [x] 使用者檢查 M15b（來源：DEVLOG 2026-12-15）→ 2026-12-23 通過；發現原生視窗「匯出 CSV」沒反應，已修正
- [x] 設定 App：API key 改成永久移除時多一道確認，後端以 `confirm_permanent` 檢查（2026-12-16；使用者要求）
- [ ] M15b 實機驗收：Windows 從免安裝版 `fileatlasw.exe app` 開啟（系統匣、關閉視窗只隱藏、啟用／停用常駐）；macOS 視窗與選單列圖示（需要 Mac）；Linux `fileatlas app` 以瀏覽器開啟（來源：docs/usage.md「設定 App」）
  - [x] Windows（2026-12-16，本機建置的免安裝版）：`fileatlasw.exe app` 開出 WebView2 視窗與系統匣 helper；關閉視窗只隱藏、行程仍在；一次性 token、Host、`X-FileAtlas-App`、Origin 檢查；臨時服務啟動／停止／馬上重啟（兩輪）、閒置自行結束並釋放租約；埠被手動 `serve` 佔用時拒絕常駐；啟用常駐建立排程工作 `\FileAtlas` 並回應、常駐中拒絕臨時、停用後工作移除；以上都寫入 audit（`interface=app`）
  - [x] Windows 系統匣選單（「開啟設定」重新顯示視窗、「結束 FileAtlas 設定」）與視窗內實際點擊（2026-12-23，使用者從原始碼執行；免安裝版未重測）
  - [x] Windows 免安裝版的視窗按「匯出 CSV」會跳出存檔對話框並存出檔案（2026-12-23，`2499b46`，自動點擊；資料庫沒有紀錄，只有欄位標題）（來源：DEVLOG 2026-12-23）
  - [x] 修正：Windows 停用常駐（`schtasks /End`）是強制終止，worker 租約沒有釋放，120 秒內改用臨時模式會失敗（`service uninstall` 同樣）（來源：DEVLOG 2026-12-16）
  - [x] Linux（2026-12-16，WSL2 Ubuntu 26.04）：`fileatlas app` 自動開瀏覽器；systemd 常駐啟用／停用、臨時服務啟動／停止兩輪、白名單 key 建立與撤銷、Host 與一次性 token 檢查、audit；Ctrl+C 結束後沒有殘留
  - [ ] macOS 視窗與選單列圖示（需要 Mac）

### M16：Windows 安裝程式（D44）

- [x] 使用者確認 M16 設計（D44、architecture.md §14）後再實作（來源：DEVLOG 2026-12-16）
- [x] M16：Windows 安裝與移除：Inno Setup 單一使用者安裝程式、移除時清除排程工作與系統匣設定、資料詢問後才刪（預設保留）、`smoke_installer.py`；免安裝 zip 保留（來源：architecture.md §14）
- [x] 刪除 M16 驗收留下的 `%LOCALAPPDATA%\fileatlas`、`%APPDATA%\fileatlas`，再用最終版安裝程式重跑一次 `smoke_installer.py`（來源：DEVLOG 2026-12-16）
- [ ] 使用者檢查 M16（來源：DEVLOG 2026-12-16）
  - [x] 以目前的 `main` 重建安裝程式，包進去的程式檔冒煙測試通過（2026-12-23，`557b775`）（來源：DEVLOG 2026-12-23）
  - [ ] 這份安裝程式的安裝、升級、移除：在另一個 Windows 帳號跑 `smoke_installer.py`（使用者的電腦有既有的 `mask_secret`，測試會拒絕執行）（來源：DEVLOG 2026-12-23）

### Plan 與介面改善

- [x] UI/UX 驗證報告 19 項（2026-12-16）：永久刪除的 Plan 不再寫成「移入隔離區」、警告移到核准指令之前、服務狀態、變更篩選、錯誤說明、鍵盤焦點、agent 紀錄分頁等（來源：DEVLOG 2026-12-16）
- [x] 網頁的 Plan 頁與列表標示「取代既有檔案」（`replace`，舊檔會移入隔離區）（2026-12-16）
- [x] CLI（`plan execute`、`plan show`）顯示 Plan 失敗的原因，包括第一步之前就停下的情況（來源：DEVLOG 2026-12-16）
- [x] Plan 指令與 `quarantine restore` 被拒絕時，audit 記下原因；masked 的 Plan 只記 `(masked)`（2026-12-17）
- [x] `propose_plan`／`get_plan` 的 `next_step` 寫出 Plan 編號與 `DELETE <數量>`（2026-12-17）
- [x] `quarantine purge` 有項目刪除失敗時，結束碼改為 1、audit 記為失敗（來源：DEVLOG 2026-12-17）
- [x] Plan 標題、理由、檔名中的控制字元改以代碼顯示，避免偽造核准畫面（來源：DEVLOG 2026-12-17）

## 品質與效能

### 效能

- [x] 大量搬移改為整批寫入，並修正沒用到索引的查詢：搬一萬個檔案的處理時間 107.9 秒 → 4.9 秒（2026-12-16；來源：DEVLOG 2026-10-21）
- [x] 掃描收尾不再逐一查詢每個消失檔案的子樹，刪除歷史改為整批寫入：PostgreSQL 索引兩萬筆時，搬一千個檔案的收尾 12.0 → 0.3 秒、刪一千個 9.0 → 0.2 秒（2026-12-16；來源：DEVLOG 2026-12-16）
- [x] 首次掃描的 puremagic 成本：實測 6000 個小檔佔 CPU 15%（每檔 0.42 ms），換成 python-magic 最多省這些卻要另裝 libmagic，決定不做（2026-12-16；來源：DEVLOG 2026-10-04）

### 掃描與索引的修正

- [x] SQLite 上只差大小寫的資料夾被當成同一個（`docs` 與 `Docs`，只影響區分大小寫的系統）：白名單會看到名單外的檔案、Executor 搬移會改錯索引；改用 `store/paths.py` 的 `under`（2026-12-16；來源：DEVLOG 2026-12-16）
- [x] 資料夾搬走、裡面的檔案同時被刪且待人工確認時，之後的掃描或核准會失敗：待刪列改為跟著資料夾更新路徑，已卡住的資料庫在下次掃描自動恢復（2026-12-16；來源：DEVLOG 2026-12-16）
- [x] 確認 Executor 是否已支援 POSIX 超長路徑：不支援，決定維持（2026-12-16），改為提出 Plan 時就拒絕並說明原因（來源：DEVLOG 2026-10-21）
- [x] Windows 上 CSV 被誤判成舊版 Excel（2026-12-23 修正：副檔名先查 Python 內建對照表，沒有才用系統登記）：`extractors/plugins/mime.py` 的 `mimetypes.guess_type` 會讀登錄檔，裝了 Excel 的電腦把 `.csv` 判成 `application/vnd.ms-excel`，office extractor 因此記 `NotOleFileError`，類型搜尋也不準（來源：DEVLOG 2026-12-23）
- [x] 12/23 Docker 中斷測試的三個偏差：PG 心跳被掃描交易鎖住、容器重啟後 worker 連續重啟、PID 命名空間與 PID 重用（來源：DEVLOG 2026-12-23）
- [x] 掃描中斷後 target 不再被鎖住：行程已結束就立即放行，其他情況等心跳停止 2 分鐘（migration 0018）（來源：DEVLOG 2026-12-23）

### 安全與權限的修正

- [x] 永久移除資料夾：核准與執行時都要與提出時的內容相同；刪不掉時保留隔離紀錄（來源：DEVLOG 2026-12-23）
- [x] masked 的錯誤訊息不再帶出真實檔名；變更紀錄與錯誤訊息不再透露白名單外的路徑（來源：DEVLOG 2026-12-23）
- [x] 移除前檢查隔離區仍在 target 根目錄內（來源：DEVLOG 2026-12-23）
- [x] 清除隔離區資料夾前先比對內容，與移入時不同就拒絕（來源：DEVLOG 2026-12-23）
- [x] 沒執行過任何步驟的 Plan 不能還原；格式錯誤的分頁 cursor 改回錯誤訊息（來源：DEVLOG 2026-12-23）
- [x] 移除量超過門檻的 `REMOVE <數量>` 改由 `plan_admin.approve` 本身檢查，不再只靠 CLI（來源：DEVLOG 2026-12-24）
- [x] masked 的 key 不能再用改名樣板或新資料夾名稱猜出真實檔名：猜中與猜錯的回應相同，問題改在核准前告訴使用者（來源：DEVLOG 2026-12-24）

### 測試與工具

- [x] cp950 主控台下 PowerShell 腳本測試失敗，已由 PR HoDZadkiel/FileAtlas#15 修正並合併（來源：DEVLOG 2026-10-23）
- [x] 在 PostgreSQL 16 實跑測試：295 項通過、0 失敗；有資料的資料庫升級與降級 migration 0017 正常（2026-12-16；來源：DEVLOG 2026-12-16）
- [x] 一鍵試玩環境 `src/scripts/playground.py`（來源：DEVLOG 2026-12-12）
- [x] Windows 瀏覽器 E2E 16 項全部通過（來源：DEVLOG 2026-12-23）
- [x] 確認 ruff 版本：專案沒有鎖定 ruff，也沒有 ruff 設定，`uvx ruff` 會用當時最新版的預設規則，所以報告隨版本改變；0.17.7 對 `fileatlas`、`scripts`、`migrations` 報 56 項，都是寫法類，沒有錯誤類規則（2026-12-16；來源：DEVLOG 2026-10-24）
- [x] 2026-12-23 的兩項修正（CSV 類型判斷 `8e9ed2e`、設定 App 封鎖提示 `44488ff`）在 Linux 補跑測試：WSL2、SQLite＋PostgreSQL 16，1014 項通過、0 失敗（來源：DEVLOG 2026-12-23）

### 文件與專案結構

- [x] README 重寫，詳細用法移到 `docs/usage.md`（來源：DEVLOG 2026-10-28）
- [x] 測試與腳本移到 `src/` 底下（來源：DEVLOG 2026-12-12）
- [x] `examples/` 目錄不存在卻列在文件中：改為 `src/examples/`（範例資料產生器的輸出位置），文件已說明（來源：DEVLOG 2026-10-21）
- [x] 全面更新過時文件與架構圖（來源：DEVLOG 2026-12-23）

## 待決定與未來

### 待使用者決定

- [ ] 交接文件中的使用者分類與使用頻率是推測，待確認（來源：DEVLOG 2026-10-24）
- [ ] 容量 treemap 屬新功能，決定列入哪個里程碑（來源：DEVLOG 2026-10-24）

### 暫緩

- [ ] M6b：LLM 摘要與標籤（暫緩）（來源：architecture.md §8）
- [ ] M6c：Embedding 語意搜尋（暫緩）（來源：architecture.md §8）

### 長期 Roadmap（未排里程碑）

- [ ] 內嵌 PG 啟動器（pixeltable-pgserver）
- [ ] 事件驅動掃描（watchdog）
- [ ] 程式碼簽章與 Apple 公證
