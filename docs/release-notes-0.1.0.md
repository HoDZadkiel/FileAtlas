# FileAtlas 0.1.0

第一個發行版本。FileAtlas 定時掃描你指定的資料夾，把目錄結構與檔案特徵存進索引，讓 AI agent 只透過查詢索引了解檔案，不直接接觸檔案系統。

## 使用前請先看：這是試用版

> [!WARNING]
> 0.1.0 還在試用階段，可能有尚未發現的問題。
>
> - **先用小資料夾試用**：選一個檔案不多、內容不重要的資料夾。
> - **不要指定整顆磁碟或大範圍的資料夾**：例如整個 `C:\`、`D:\`、使用者資料夾、系統資料夾或整個 NAS 共享。
> - **先備份**：重要的檔案要另外保留一份備份，不要只依賴 FileAtlas 的還原功能。
> - **維持預設權限**：預設只能查詢與提出建議，不會更動檔案。試用期間不要開啟永久移除。
>
> 本軟體依 Apache License 2.0 按「現狀」提供，不附任何保證。在法律允許的範圍內，作者不對使用本軟體造成的檔案遺失、損壞或其他損失負責。

## 主要功能

- **掃描與變更歷史**：唯讀掃描，依排程找出新增、修改、搬移與刪除的檔案。
- **搜尋**：檔名、類型、標籤與重複檔。也可以開啟 txt、md、PDF、Office 的內文搜尋；內文只留在索引裡，不會傳給 agent。
- **變更要經過你**：agent 只能提出計畫（Plan）。電腦上會跳出確認視窗，列出會動到的檔案，你按「同意執行」才會執行，執行後可以還原。
- **移除可以復原**：移除的檔案會搬進同一個資料夾的 `.fileatlasdelete`。永久刪除預設關閉。
- **權限**：每把 API key 可以限定能看的資料夾、能不能改名或移除，也可以只顯示假名，不透露真實檔名。
- **不透露位置**：agent 只知道資料夾的名稱，不知道它在電腦上的實際位置。
- **設定視窗**：加入資料夾、立即掃描、建立 API key、開關服務、查看 agent 紀錄，不用自己編輯設定檔。
- **連線**：agent 以 MCP 網址連線；確認後也可以開放給同一個區域網路的其他電腦。另有 REST 與唯讀網頁；在「服務」頁或右下角圖示的右鍵選單按「開啟網頁」會自動登入。
- **語言**：安裝程式、設定視窗與網頁有繁體中文、簡體中文、英文和日文。命令列與本說明只有繁體中文。
- **`fileatlas` 指令**：安裝時可加入使用者的 PATH（預設勾選），重新開啟終端機後直接執行。

## 下載哪一個檔案

| 檔案 | 適合 |
|------|------|
| `fileatlas-0.1.0-windows-x64-setup.exe` | Windows 一般使用。安裝給目前的使用者，不需要系統管理員 |
| `fileatlas-0.1.0-windows-x64.zip` | Windows，不想安裝。程式、設定與資料都放在同一個資料夾 |
| `fileatlas-0.1.0-linux-x64.tar.gz` | Linux，解壓後即可執行，不需要 Docker 或 Python |
| `SHA256SUMS.txt` | 選用。上面三個檔案的 SHA-256 檢查碼，用來確認下載的檔案完整、沒有被改過 |

要核對時，在下載的資料夾開啟 PowerShell 執行下面的指令，結果要和 `SHA256SUMS.txt` 裡同一個檔名的那一行相同（不分大小寫）：

```powershell
(Get-FileHash .\fileatlas-0.1.0-windows-x64-setup.exe).Hash
```

Linux 可以執行 `sha256sum --ignore-missing -c SHA256SUMS.txt`，顯示 `OK` 就是相符。

- Windows：需要 64 位元，已在 Windows 11 測試。
- Linux：需要 x64 與 glibc 2.28 以上（Debian 10、Ubuntu 20.04、RHEL 8 之後），不支援 Alpine 與 ARM。
- macOS：這一版沒有提供下載檔，請依 [README](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.0/README.md) 從原始碼執行。

## 安裝

### Windows 安裝版

Windows 的兩個檔案都沒有程式碼簽章，會跳出警告。

1. 執行 `fileatlas-0.1.0-windows-x64-setup.exe`。出現「Windows 已保護您的電腦」時，選「其他資訊 → 仍要執行」；出現「開啟檔案 - 安全性警告」時，按「執行」。閱讀並同意使用前須知，再選安裝位置（一般用預設即可）。
2. 安裝完成後會開啟「FileAtlas 設定」。之後可以從開始功能表開啟。
3. 照下面「第一次設定」的步驟做。

### Windows 免安裝版

1. 把 zip 裡 `fileatlas` 資料夾的內容放到只有你能修改的位置，例如 `%LOCALAPPDATA%\Programs\FileAtlas-portable`。不要放在 `C:\` 或 `D:\` 底下新建的資料夾：Windows 預設讓這台電腦的其他帳號修改那裡的檔案。
2. 在 PowerShell 解除封鎖。只在警告畫面選「仍要執行」不夠，設定視窗會無法開啟：

   ```powershell
   Get-ChildItem "$env:LOCALAPPDATA\Programs\FileAtlas-portable" -Recurse | Unblock-File
   ```

3. 建立索引資料庫，再開啟設定視窗：

   ```powershell
   cd "$env:LOCALAPPDATA\Programs\FileAtlas-portable"
   .\fileatlas.exe db migrate
   .\fileatlasw.exe app
   ```

4. 照下面「第一次設定」的步驟做。

### 第一次設定（Windows）

左側的「使用教學」也有同樣的步驟，並會顯示目前做到哪裡。

1. **資料夾**：按「加入資料夾」。先選檔案不多、不重要的資料夾，不要選整顆磁碟。
2. **服務**：開啟「常駐」，登入電腦後會自動執行；只想暫時使用時開啟「臨時」。
3. **資料夾**：按「立即掃描」建立索引，之後常駐服務會依排程更新。
4. **API key**：每個 agent 建立一把。第一次建議選 `observe`，只能查詢與提出建議。key 只會顯示一次。
5. **連接 agent**：建立 key 的畫面會列出 Claude Code、Codex、Claude Desktop 等的設定，位置與 key 都已填好，直接複製即可。

### Linux

1. 解壓到固定的位置：

   ```bash
   mkdir -p ~/apps && tar -xzf fileatlas-0.1.0-linux-x64.tar.gz -C ~/apps
   cd ~/apps/fileatlas
   ```

2. 在這個資料夾建立 `fileatlas.yaml`，加入要掃描的資料夾（見下方）。有桌面環境時，也可以先執行 `./fileatlas db migrate`，再用 `./fileatlas app` 在瀏覽器設定。
3. 建立索引、掃描一次，再建立 API key。明文只顯示這一次，請立即保存：

   ```bash
   ./fileatlas db migrate
   ./fileatlas scan docs
   ./fileatlas apikey create --name my-agent --targets docs --display masked
   ```

   `--display masked` 只讓 agent 看到假名；要顯示真實檔名時改成 `clear`。

4. 啟動服務：`./fileatlas service install`（systemd 使用者服務），agent 才能連線，也會依排程掃描。登出後仍要執行時，再執行一次 `loginctl enable-linger`。
5. Linux 沒有確認視窗。agent 提出計畫後，在終端機執行 `./fileatlas plan watch` 逐份決定。

#### 設定要掃描的資料夾（Linux）

檔案裡已經有 `targets` 時，改那一段，不要重複加一段。`docs` 是自訂的名稱，路徑用 `/`。

```yaml
targets:
  - name: docs
    root: "/home/me/fileatlas-trial"   # 先用小資料夾試用，不要填 / 或整個家目錄
    cron: "0 3 * * *"        # 每天 03:00 掃描；背景服務執行時才有作用
```

這樣設定時 agent 只能查詢與提出建議，FileAtlas 不會執行任何變更。其他設定見同一個資料夾裡的 `fileatlas.example.yaml`。

### 連接 agent

- **Windows**：直接從設定視窗複製。
- **Linux**：在 agent 的 MCP 設定填入網址 `http://127.0.0.1:8765/mcp`，並加上標頭 `Authorization: Bearer <key>`。
- Claude Desktop 不能連到本機網址，要由它啟動 `fileatlas mcp`。各 agent 的寫法見[使用手冊](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.0/docs/usage.md#api-keyrest-與-mcp)。

## agent 提出變更時

1. 資料夾和 API key 都要允許改名或移除，計畫才能由 FileAtlas 執行。預設只能提出建議，不會更動檔案。
2. Windows 會跳出確認視窗，列出檔案、數量與大小。按「同意執行」就執行，按「拒絕」就不執行並關閉。
3. 執行完成後會顯示還原方式。
4. 永久刪除不能在視窗同意，要在命令列核准並輸入確認字串。

「設定」頁可以關閉「執行計畫前先問我」，權限內的計畫就會直接執行。試用期間建議維持開啟。

## 已知限制

- **NAS**：可以掃描掛載到電腦的共享資料夾，但還沒有在實際的 NAS 上驗證，建議先用不重要的資料夾試用。
- **macOS**：程式支援從原始碼執行，但還沒有在實際的 Mac 上驗證。
- **公司電腦**：有應用程式控制原則（AppLocker、WDAC）時可能無法執行，需要管理者放行。
- **索引資料庫**：不能放在網路磁碟上。
- **敏感檔**：`.env`、`*.key` 等檔案只記錄存在，不讀取內容，也不能由 agent 提出變更；含有這類檔案的資料夾也不能整個搬移、改名或移除。
- **區域網路連線沒有加密**：只在家裡或辦公室等信任的網路開放。
- **不是防護牆**：能在同一台電腦執行指令的 agent，仍可能自己找到檔案。要擋住它，請用另一個 Windows 帳號執行，步驟在設定視窗的「使用教學」。
- **第三方擷取外掛**：下載版不會載入，只能使用內建的擷取功能。
- **使用教學的完成狀態**：還沒連接 agent 時，「連接 agent」也可能顯示已完成。請以「agent 紀錄」頁有沒有該 agent 的紀錄為準。下一版會修正。

## 授權

FileAtlas 採用 Apache License 2.0。使用到的第三方軟體與授權原文在安裝資料夾或解壓資料夾的 `THIRD-PARTY-LICENSES.txt`。

## 升級

- Windows 安裝版：開啟「FileAtlas 設定」的「設定」頁，按「檢查更新」，有新版時可以直接升級。也可以下載新的安裝檔執行，會裝到原本的位置。
- 免安裝版與 Linux：下載新版後覆蓋程式檔，步驟見[使用手冊](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.0/docs/usage.md)。
- 設定、索引和 API key 都會保留。不能換回舊版。

## 移除

- **Windows 安裝版**：從「設定 → 應用程式 → 已安裝的應用程式」移除，會詢問是否一併刪除設定與索引，預設保留。
- **Windows 免安裝版與 Linux**：啟用過自動啟動的話，先執行 `.\fileatlas.exe service uninstall`（Linux 為 `./fileatlas service uninstall`），再刪除資料夾。

這些方式都不會處理被掃描資料夾裡的 `.fileatlasdelete`，也不會移除你在 agent 程式裡加入的連線設定。
