# FileAtlas 0.1.0 驗收步驟單

> 本檔用 project-plan 的格式撰寫；網頁由 `build_plan.py` 產生，和安裝程式一起放在 `C:\Users\Public\FileAtlas-test`。
> 結果寫回 `todo.md`「Agent 連線驗收」「安裝程式驗收」與 `DEVLOG.md`，不要在這裡打勾。

目標：確認 Claude 可以連線，以及 Windows 安裝程式能正常安裝、升級與移除。

需要的東西都在 `C:\Users\Public\FileAtlas-test`：
- `setup.exe`：要驗收的安裝程式
- `run-smoke.cmd`：自動測試，不需要另外安裝 Python
- `run-claude-test.cmd`：以 Claude CLI 測試連線，需要已登入的 Claude CLI
- `驗收步驟單.html`：這份清單

注意：
- 第 2 到 4 階段都在臨時帳號進行。不要在平常的帳號執行 `run-smoke.cmd` 或 `setup.exe`，那裡有既有的 FileAtlas 資料
- 結果和「完成條件」不同時，拍下畫面，記下是哪一步，再繼續做不受影響的步驟
- 網頁是唯讀的，不能打勾；做到哪一步請自己記下，結果告訴 Claude

## 1. Claude 連線（平常的帳號，使用 Claude CLI）

- [ ] 確認 Claude CLI 已登入
  完成條件：顯示已登入的帳號；沒有登入時執行 claude auth login
  在 PowerShell 執行：
  claude auth status
- [ ] 雙擊 run-claude-test.cmd
  完成條件：最後顯示「== 全部通過」
  約需一兩分鐘，會用到一次對話的額度。MCP 設定只在這次執行有效，不會寫進 Claude 的設定；範例檔案與 key 結束後自動刪除，也不會動到已安裝的 FileAtlas
  失敗時拍下整個視窗

## 2. 建立臨時帳號

- [ ] 新增一個本機帳號，名稱 fatest
  完成條件：「其他使用者」裡看得到 fatest，帳戶類型是標準使用者
  設定 → 帳戶 → 其他使用者 → 新增帳戶 → 我沒有這位人員的登入資訊 → 新增沒有 Microsoft 帳戶的使用者
  不要使用名稱是 CodexSandbox 開頭的帳號
- [ ] 登入 fatest，打開步驟單
  完成條件：在 fatest 的瀏覽器裡看得到這份清單
  開始功能表 → 使用者圖示 → 切換到 fatest。第一次登入要等幾分鐘
  在檔案總管的網址列輸入 C:\Users\Public\FileAtlas-test，開啟「驗收步驟單.html」

## 3. 自動測試（fatest 帳號）

- [ ] 雙擊 run-smoke.cmd
  完成條件：最後顯示「== 全部通過」
  約需幾分鐘。會自動安裝、升級、模擬失敗、移除，最後清掉自己建立的東西，過程中不要關閉視窗
  失敗時拍下最後幾行；詳細紀錄在同一個資料夾的 smoke-install.log

## 4. 手動安裝與使用（fatest 帳號）

- [ ] 模擬「從網路下載」，再雙擊 setup.exe
  完成條件：出現「Windows 已保護您的電腦」，選「其他資訊 → 仍要執行」後可以開始安裝，沒有要求系統管理員密碼
  雙擊之前先在 PowerShell 執行：
  Set-Content C:\Users\Public\FileAtlas-test\setup.exe -Stream Zone.Identifier -Value '[ZoneTransfer]','ZoneId=3'
- [ ] 走完安裝精靈，勾選「登入時自動啟動 FileAtlas 服務」
  完成條件：文字都是繁體中文、沒有亂碼；自動啟動預設沒有勾選；完成頁說明下一步要開啟「FileAtlas 設定」，並完整顯示【試用版】警告、沒有被截斷
  第一頁要選「我已閱讀並同意」才能按下一步；安裝位置用預設值，並試著改成 %LOCALAPPDATA%\fileatlas，應該被擋下
- [ ] 在完成頁勾選「開啟『FileAtlas 設定』，加入要掃描的資料夾」
  完成條件：視窗正常開啟，先看到「資料夾」頁
- [ ] 在「資料夾」「服務」「API key」三頁之間來回切換幾次
  完成條件：整個過程都沒有跳出黑色視窗；「服務」頁顯示埠 8765 有回應
- [ ] 在「資料夾」頁加入一個資料夾
  完成條件：按「瀏覽」會出現選擇資料夾的視窗；選好後按「加入」，清單上看得到，狀態是「尚未掃描」
  先在 PowerShell 建立範例檔案，再到 App 選「使用者資料夾\fa-data」：
  mkdir "$HOME\fa-data\報表"; Set-Content "$HOME\fa-data\報表\a.txt" "測試"
- [ ] 按「立即掃描」
  完成條件：不用重新啟動服務，約 10 秒後自動變成「成功」，並顯示 1 檔
- [ ] 試著加入整顆 C 磁碟
  完成條件：不能直接加入：和 fa-data 重疊而被拒絕
- [ ] 修改剛才的資料夾：選「可以整理」，勾選「搬移與改名自動核准」
  完成條件：按「儲存」後先出現「確定要自動核准搬移與改名？」；按「返回修改」再取消，設定沒有改變
- [ ] 停用，再重新啟用
  完成條件：停用時顯示「已停用」且沒有「立即掃描」按鈕；啟用後恢復
- [ ] 在「服務」頁停用常駐，再啟用
  完成條件：不按「重新整理」，畫面會自己變成「服務正在使用埠 8765」
- [ ] 在「設定」頁把埠改成 8790，儲存後再改回 8765
  完成條件：每次儲存都顯示服務已重新啟動；到「服務」頁，稍後會顯示服務正在使用新的埠
- [ ] 建立一把 API key，範圍只勾選「報表」
  完成條件：明文只在建立後顯示一次；關閉後清單看得到這把 key
- [ ] 關閉視窗，再從系統匣打開
  完成條件：關閉後系統匣仍有圖示；選「開啟設定」會回來，選「結束 FileAtlas 設定」圖示會消失
- [ ] 登出 fatest 再登入
  完成條件：不用手動啟動，瀏覽器就能打開 http://127.0.0.1:8765/ui 的登入頁
  要用「登出」，不能只切換使用者

## 5. 升級與移除（fatest 帳號）

- [ ] 再執行一次 setup.exe
  完成條件：第一頁是免責說明；安裝位置頁顯示目前的位置、不能修改，並說明如何換位置；準備安裝頁有「升級」說明；完成後 key 還在，8765 有回應
- [ ] 移除，詢問是否刪除資料時選「否」
  完成條件：開始功能表的捷徑和系統匣圖示都消失，http://127.0.0.1:8765/ui 打不開，資料還在
  設定 → 應用程式 → 已安裝的應用程式 → FileAtlas → 解除安裝
  在 PowerShell 檢查，結果應依序為 False、True：
  Test-Path "$env:LOCALAPPDATA\Programs\FileAtlas"
  Test-Path "$env:LOCALAPPDATA\fileatlas\fileatlas.db"
- [ ] 重新安裝，不勾自動啟動
  完成條件：開啟「FileAtlas 設定」，之前建立的 key 還在；「服務」頁顯示常駐沒有安裝
- [ ] 再移除一次，這次選「是」
  完成條件：下面兩行依序為 False、True，也就是資料已刪除，被掃描的檔案沒有受影響
  Test-Path "$env:LOCALAPPDATA\fileatlas"
  Test-Path "$HOME\fa-data\報表\a.txt"

## 6. 收尾（平常的帳號）

- [ ] 把結果告訴 Claude
  完成條件：每個沒通過的步驟都有編號與畫面；全部通過就說「驗收通過」
- [ ] 登出 fatest，並刪除這個帳號
  完成條件：「其他使用者」裡沒有 fatest
  設定 → 帳戶 → 其他使用者 → fatest → 移除，選「刪除帳戶和資料」。確認問題都記錄完再刪
- [ ] 刪除 C:\Users\Public\FileAtlas-test
  完成條件：資料夾已刪除；需要重測時先保留
