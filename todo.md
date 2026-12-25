# FileAtlas 待辦

> 待辦的唯一正本。`FileAtlas_計畫.html` 由 project-plan skill 的 `build_plan.py` 從本檔產生，不要手改 HTML。
> 格式：`## 階段`、`- [ ]`／`- [x]` 為步驟，縮排行是備註，第一行寫「完成條件：」。新增待辦放「收件匣」，改完後重新產生網頁。
> M1～M16 的逐項紀錄在 `docs/todo-history.md`（已停用）；工作紀錄見 `DEVLOG.md`。

目標：發行 0.1.0，並用真實資料夾實際使用，再依使用經驗決定下一個功能。

不包含：
- NAS 與 macOS 的實機驗收：目前沒有環境，0.1.0 標示為「尚未實機驗證」
- 程式碼簽章與 Apple 公證

假設（待確認）：
- 0.1.0 發行 Windows 的免安裝版與安裝程式，以及 Linux x64 免安裝版（使用者 2026-12-24 決定）
- 發行位置是現有的私人 GitHub repo，只有有權限的帳號能下載

風險與應對：
- 安裝程式還沒有實際安裝過：發行前先在另一個 Windows 帳號完整測過
- 沒有簽章，Windows 會跳出警告：發行說明寫清楚解除封鎖的步驟

## 已完成的基礎

- [x] M1～M5：掃描、特徵擷取、查詢介面、Plan 與 Executor
  完成條件：功能實作並有測試
  來源：docs/todo-history.md
- [x] M6a～M10：全文搜尋、安全強化、唯讀網頁（Vue 3）、部署基礎
  完成條件：使用者檢查並合併
  來源：docs/todo-history.md
- [x] M12～M14：共享儲存、Windows 免安裝版、macOS 原生
  完成條件：程式完成、使用者檢查；NAS 與 macOS 實機驗收另列在「待評估」
  來源：docs/todo-history.md
- [x] M15a：agent 權限、目錄白名單、永久移除、行為紀錄
  完成條件：使用者以真實 agent 驗收通過
  來源：DEVLOG 2026-12-16、2026-12-23
- [x] M15b：本機設定 App（Windows、Linux）
  完成條件：使用者檢查通過
  來源：DEVLOG 2026-12-23
- [x] M16：Windows 安裝程式
  完成條件：程式與打包完成；實際安裝的驗收另列在後面
  來源：DEVLOG 2026-12-16
- [x] 免安裝版登出再登入後自動啟動
  完成條件：重新登入後服務自動執行、網頁可開啟
  來源：DEVLOG 2026-12-23

## 發行前修正

- [x] 堵住 masked key 猜出真實檔名的方法
  完成條件：猜中與猜錯的回應完全相同，問題改在核准前告訴使用者
  來源：DEVLOG 2026-12-24
- [x] 由核准的核心程式檢查 REMOVE 數量
  完成條件：沒有輸入正確的確認字串就不能核准，不只靠 CLI
  來源：DEVLOG 2026-12-24
- [x] 讓 Nextcloud 忽略 node_modules
  完成條件：用戶端的忽略清單含 node_modules
  來源：DEVLOG 2026-10-24；2026-12-24 查證 sync-exclude.lst 已有這一行
- [x] 修正同一份 Plan 沿用剛騰出的名稱時無法核准
  完成條件：先把 A 改名、再把 B 改成 A 的 Plan 可以核准、執行與還原，並有測試
  來源：新增；DEVLOG 2026-12-24
- [x] 驗收：完整測試在 Windows 與 Linux（PostgreSQL 16）全部通過
  完成條件：0 失敗，結果記入 DEVLOG，變更已推送到 main
  來源：新增

## Agent 連線驗收

- [x] 測試 Claude 連線（使用者 2026-12-24 決定改用 Claude CLI，不測 Claude Desktop）
  完成條件：以 fileatlas.exe mcp 連上，能查詢，且看不到白名單外的內容
  來源：docs/usage.md「Windows 免安裝版」；腳本 src/scripts/accept_claude_cli.py，步驟見 docs/installer-acceptance.md
- [x] 測試 Codex CLI 連線
  完成條件：以 fileatlas.exe mcp 連上，能查詢並提出一份 Plan
  來源：新增；使用者 2026-12-24 指定，本機已安裝 codex-cli 0.165.0
- [x] 測試 agy CLI 連線
  完成條件：以 fileatlas.exe mcp 連上，能查詢並提出一份 Plan
  來源：使用者 2026-12-24 指定；DEVLOG 2026-12-24
- [x] 把三者的設定步驟寫進 docs/usage.md
  完成條件：照文件從頭設定一次可以連上
  來源：新增
- [ ] 移除測試用的設定、key 與資料夾
  完成條件：Claude Desktop 的設定檔已還原，測試 key 已撤銷
  來源：新增

## 安裝程式驗收

- [x] 重新打包免安裝版與安裝程式
  完成條件：兩個檔案都含「發行前修正」，冒煙測試通過
  來源：DEVLOG 2026-12-24；目前的打包檔是 014c52b（「下載」的 fileatlas-0.1.0-release）
- [ ] 在另一個 Windows 帳號執行 smoke_installer.py（步驟見 docs/installer-acceptance.md；014c52b 已通過，安裝流程修改後要重跑）
  完成條件：安裝、升級、移除、保留資料與刪除資料的檢查全部通過
  來源：DEVLOG 2026-12-23；目前帳號有既有的假名密鑰，測試會拒絕執行
- [ ] 在該帳號手動走一次安裝精靈與設定 App
  完成條件：安裝、開啟設定 App、啟用常駐、移除都正常，問題已記錄
  來源：DEVLOG 2026-12-16
- [ ] 驗收：使用者檢查 M16
  完成條件：使用者確認安裝程式可以發行
  來源：DEVLOG 2026-12-16

## 發行 0.1.0

- [x] 建置並測試 Linux x64 免安裝版
  完成條件：固定的建置腳本；Plan、PostgreSQL、設定 App 與常駐在打包版上都通過
  來源：使用者 2026-12-24 決定；DEVLOG 2026-12-24
- [x] 決定發行方式
  完成條件：選定「恢復 GitHub Actions 自動建置」或「本機打包後手動上傳」
  來源：使用者 2026-12-24 決定用本機腳本 src/scripts/release.py；免費方案的 Actions 額度不夠
- [x] 撰寫發行說明（docs/release-notes-0.1.0.md，使用者 2026-12-24 確認）
  完成條件：含安裝與解除封鎖步驟，並註明 NAS、macOS 尚未實機驗證
  來源：新增；DEVLOG 2026-12-24
- [ ] 執行 release.py --upload 建立草稿，確認後在 GitHub 按 Publish
  完成條件：Release 上有 zip、setup.exe 與 Linux 的 tar.gz，內容與驗收過的版本相同
  來源：architecture.md §12.5
- [ ] 驗收：從 GitHub 下載後重新安裝一次
  完成條件：依發行說明操作就能裝好並完成一次掃描
  來源：新增

## 實際使用並決定下一個功能

- [ ] 選一個真實資料夾並設定 target 與 key
  完成條件：第一次掃描完成，agent 能查詢
  來源：新增
- [ ] 實際使用一到兩週並記下問題
  完成條件：至少完成一份真正執行過的 Plan，問題都寫進「收件匣」
  來源：新增
- [ ] 修正使用中遇到的問題
  完成條件：影響使用的問題都已修正或移到「待評估」
  來源：新增；依前一步的結果細化
- [ ] 決定下一個里程碑
  完成條件：從容量 treemap、M6b、M6c、NAS 驗收中選定一項，並寫入 architecture.md
  來源：DEVLOG 2026-10-24；建議先做容量 treemap，範圍小而且唯讀

## 待評估

- [ ] M12：NAS 實機驗收（Windows、Linux）
  完成條件：docs/nas-mount.md §7 的項目全部符合預期
  來源：architecture.md §12.4；需要 NAS 共享
- [ ] M14：macOS 實機驗收
  完成條件：放行、授權、iCloud、自動啟動與掛載 NAS 都符合 docs/usage.md
  來源：docs/usage.md「macOS 版」；需要 Mac
- [ ] M15b：設定 App 在 macOS 的視窗、選單列圖示與匯出
  完成條件：三項都能正常操作
  來源：docs/usage.md「設定 App」；需要 Mac
- [ ] 同時含永久刪除與大量安全移除的 Plan，只要求輸入 DELETE 數量是否足夠
  完成條件：使用者決定維持或改成兩個都要輸入
  來源：DEVLOG 2026-12-15
- [ ] 刪除 WSL 裡的 M15a 測試資料夾
  完成條件：使用者同意後刪除 ~/fa-m15a、~/fa-src、~/fa-steps 與 ~/.venvs/fa-m15a
  來源：DEVLOG 2026-12-16
- [ ] 正式主色（圖示已於 2026-12-25 定案，和目前的 indigo 不同色系）
  完成條件：定案並寫入 docs/ui-guidelines.md §5.1
  來源：DEVLOG 2026-10-24
- [ ] 確認交接文件中的使用者分類與使用頻率
  完成條件：使用者確認或更正推測的內容
  來源：DEVLOG 2026-10-24
- [ ] M6b：LLM 摘要與標籤
  完成條件：決定要不要做；要做時先定隱私範圍與費用上限
  來源：architecture.md §8；暫緩中
- [ ] M6c：語意搜尋
  完成條件：實際使用後決定全文搜尋夠不夠用
  來源：architecture.md §8；暫緩中
- [ ] 事件驅動掃描
  完成條件：決定要不要做；網路共享的變更通知不可靠
  來源：docs/todo-history.md
- [ ] 內嵌 PostgreSQL 啟動器
  完成條件：決定要不要做
  來源：docs/todo-history.md
- [ ] 程式碼簽章與 Apple 公證
  完成條件：決定要不要付費取得憑證
  來源：docs/todo-history.md；D32 目前決定不做

## 收件匣

- [ ] 完善 Windows 安裝流程
  完成條件：安裝前要同意免責說明、可以選安裝目錄且會擋下不安全的位置；冒煙測試通過，使用者確認畫面
  來源：使用者 2026-12-24；deploy/inno/
- [x] 完善 icon
  完成條件：執行檔、安裝程式、捷徑、系統匣與網頁使用同一個圖示，16px 也清楚；使用者提供圖檔後製作
  來源：使用者 2026-12-24；主色另見「待評估」
- [x] Windows 的本機設定與模式選擇內建於 App，不用自己維護 YAML
  完成條件：在 App 就能新增、修改、停用要掃描的資料夾，並設定排程、權限上限（observe／organize／full、改名、移除）、顯示模式與自動核准；不開 YAML 也能完成第一次設定
  來源：使用者 2026-12-24；architecture.md §15（D45、M17）；同日同意加入「立即掃描」
- [ ] 使用者檢查 M17 的「資料夾」頁與黑窗修正
  完成條件：用重新打包的版本，在 App 以「瀏覽」加入資料夾、立即掃描、修改與停用都正常；切到「服務」頁不再跳出黑窗；常駐執行中到「設定」頁換埠，服務會以新的埠重新啟動
  來源：DEVLOG 2026-12-24、2026-12-25；原生視窗的資料夾對話框與黑窗只在打包版能完整確認
- [x] 「服務」頁的目前模式會自動刷新
  完成條件：啟用常駐或啟動臨時服務後，服務一有回應畫面就更新；在畫面外啟動或結束時也會更新；文字不會讓人以為埠被占用
  來源：使用者 2026-12-24
- [x] 在設定 App 的「設定」頁修改服務使用的埠
  完成條件：新的埠被占用時不儲存；儲存後服務自動改用新的埠
  來源：使用者 2026-12-24；architecture.md §15.7
- [x] 啟用常駐失敗時顯示 Windows 的錯誤原因
  完成條件：`platform/service.py` 執行 powershell、schtasks 時以正確編碼讀取輸出；中文錯誤訊息能顯示，日誌沒有 UnicodeDecodeError
  來源：DEVLOG 2026-12-25；打包版固定用 UTF-8 模式，系統工具輸出的是 cp950
- [x] App 內加入基本使用教學，包含如何讓 agent 連線
  完成條件：第一次使用者照著 App 的說明，能完成加入資料夾、掃描、建立 key，並讓 Claude、Codex 等 agent 連上；連線設定可直接複製，路徑是實際的安裝位置
  來源：使用者 2026-12-24
- [x] 不讓 agent 知道實際資料夾的位置，降低繞過 FileAtlas 直接改檔案的機會
  完成條件：agent 的 REST／MCP 回傳（`list_targets` 的 `root`、掃描備註與錯誤訊息）不含實際位置，有測試；`docs/usage.md` 說明隱藏位置不等於防護，以及以另一個 Windows 帳號或 agent 沙箱擋住直接存取的做法
  來源：使用者 2026-12-25；architecture.md D46
- [ ] 以另一個 Windows 帳號實際走一次「避免 agent 繞過 FileAtlas」
  完成條件：照使用教學設定後，agent 能用網址連線查詢，但直接開資料夾、設定檔與索引都被拒絕
  來源：D46；步驟中的指令各自測過，完整流程要新增 Windows 帳號才能驗證

## 不做了

- M11 NAS 管理：2026-12-13 取消，NAS 由使用者自行掛載
- Docker Swarm：2026-10-19 決定不支援
