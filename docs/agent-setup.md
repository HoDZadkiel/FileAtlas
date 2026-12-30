# 給 AI agent 的 FileAtlas 部署步驟

這份文件給 AI agent 執行：替使用者安裝 FileAtlas、設定第一個掃描資料夾，並把自己接上 FileAtlas。使用者只需要回答問題，並親自完成標示「使用者」的步驟。

FileAtlas 會把使用者指定的資料夾建成索引。agent 只查詢索引，不直接碰檔案；要改動檔案時提出計畫，由使用者核准。

## 必須遵守

- **一次問完再動手**：先完成步驟 1，得到回答前不要安裝或建立任何東西。
- **免責說明由使用者決定**：把步驟 1 的說明原文交給使用者，等對方明確同意。不要代為同意，也不要用安靜模式（`/SILENT`、`/VERYSILENT`）跳過安裝程式的說明。
- **資料夾由使用者指定**：不要自己挑選，也不要為了找資料夾去瀏覽磁碟。不接受整顆磁碟、使用者資料夾、系統資料夾或整個 NAS 共享；使用者堅持時也不要代為設定，請對方改選較小的資料夾。
- **不要經手 API key**：由使用者在設定視窗建立並貼到 agent 的設定。不要請使用者把 key 貼到對話，也不要讀取含有 key 的設定檔。
- **維持最低權限**：不要修改 `max_mode`、`max_remove`、`allow_permanent_remove`、`auto_approve_organize`、`ask_before_run`、`lan_access`，也不要核准計畫。使用者想放寬時，請對方自己在設定視窗修改。
- **不要覆蓋既有的東西**：已經有設定檔、服務或 FileAtlas 時，停下來說明現況並詢問。
- **失敗就停下來**：回報執行的指令與錯誤訊息，不要換別的方法繞過，不要用系統管理員權限重試。

## 1. 檢查環境並詢問使用者

先做唯讀檢查：

| 檢查 | Windows（PowerShell） | Linux／macOS |
|------|------|------|
| 是否已安裝 | `Test-Path "$env:LOCALAPPDATA\Programs\FileAtlas\fileatlas.exe"`；`Get-Command fileatlas -ErrorAction SilentlyContinue` | `command -v fileatlas` |
| 是否已有設定檔 | `Test-Path "$env:LOCALAPPDATA\fileatlas\fileatlas.yaml"` | Linux `ls ~/.config/fileatlas/fileatlas.yaml`；macOS `ls ~/Library/Application\ Support/fileatlas/fileatlas.yaml` |
| 埠 8765 是否有人使用 | `Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue` | `curl -s http://127.0.0.1:8765/healthz` |
| 是否有 uv、git | `Get-Command uv, git -ErrorAction SilentlyContinue` | `command -v uv git` |

再把下面的內容一次交給使用者，等待回答：

> FileAtlas 0.1.1 仍在試用階段，可能有尚未發現的問題。請先用檔案不多、內容不重要的小資料夾試用，重要檔案另外備份。本軟體依 Apache License 2.0 按「現狀」提供，不附任何保證；在法律允許的範圍內，作者不對檔案遺失、損壞或其他損失負責。
>
> 1. 你是否了解並同意以上說明？
> 2. 要讓 FileAtlas 掃描哪一個資料夾？請給完整路徑，並取一個簡短的英文名稱。
> 3. 要不要在登入電腦時自動啟動 FileAtlas？不要的話，每次使用前要自己啟動。
> 4. 安裝方式：你有 `setup.exe`（只限 Windows）嗎？沒有的話，我會從原始碼安裝，需要 git 與 uv；還沒安裝的，我會先列出要執行的指令再問你。

使用者不同意說明時，停止部署。

## 2. 安裝

### 方式 A：Windows 安裝程式

請**使用者**自己執行 `setup.exe` 並閱讀說明；不要勾選「登入時自動啟動」，步驟 4 再處理。只使用對方提供的檔案，或 [GitHub Releases](https://github.com/HoDZadkiel/FileAtlas/releases) 上的檔案；下載前先告訴使用者檔名與來源。

安裝後，下面各步驟的 `fileatlas` 都換成：

```powershell
& "$env:LOCALAPPDATA\Programs\FileAtlas\fileatlas.exe"
```

安裝程式已經建立設定檔與資料庫：步驟 3 請**使用者**在「FileAtlas 設定」的「資料夾」加入資料夾，不用建立設定檔。

### 方式 B：從原始碼安裝

沒有 uv 或 git 時，先取得使用者同意再安裝。uv 的官方安裝方式見 <https://docs.astral.sh/uv/getting-started/installation/>。

```bash
git clone https://github.com/HoDZadkiel/FileAtlas.git <存放原始碼的資料夾>
cd "<存放原始碼的資料夾>"
uv tool install --python 3.12 ".[app]"
fileatlas --help
```

- 安裝來源一定要寫成 `".[app]"`，並先確認目前資料夾有 FileAtlas 的 `pyproject.toml`。FileAtlas 沒有發行到 PyPI：寫成 `fileatlas` 或 `fileatlas[app]` 會去 PyPI 找，可能裝到別人的同名套件。
- 使用者已經有原始碼時，直接用那個資料夾，不用 clone。
- repo 是公開的，clone 不需要登入；失敗時先檢查網路，不要向對方要密碼或 token。
- 找不到 `fileatlas` 時，用 `uv tool dir --bin` 查出它的資料夾並使用完整路徑。要把這個資料夾加入 PATH（`uv tool update-shell`）時，先問使用者。

## 3. 設定資料夾並掃描

確認使用者指定的資料夾存在。設定檔的位置見步驟 1 的表格；**檔案已經存在時不要覆蓋**，停下來詢問。內容只寫這些，其餘維持預設值（agent 只能查詢與提出建議）：

```yaml
targets:
  - name: <名稱>
    root: "<資料夾的完整路徑，Windows 也用 />"
```

存成 UTF-8。接著：

```bash
fileatlas db migrate
fileatlas scan <名稱>
```

完成條件：顯示 `[succeeded]`。把掃描到的檔案數與錯誤數告訴使用者；數量遠超過預期時停下來詢問。

## 4. 啟動服務

使用者在步驟 1 同意登入時自動啟動，才執行：

```bash
fileatlas service install
```

不要自動啟動時，請使用者在設定視窗的「服務」頁開啟「臨時」，或在另一個終端機執行 `fileatlas serve` 並保持開啟。沒有 systemd 的 Linux 只能用 `fileatlas serve`。

完成條件：`http://127.0.0.1:8765/healthz` 回傳 `"status":"ok"`。

## 5. 使用者：建立 API key 並連線

這一步由**使用者**完成。替對方開啟設定視窗（方式 A 可從開始功能表開啟「FileAtlas 設定」；Linux 會用瀏覽器開啟）：

```bash
fileatlas app
```

這個指令會持續執行到設定視窗結束，請在背景執行或請使用者自己開啟。然後把這些步驟交給使用者：

1. 在「API key」頁建立一把 key：範圍選剛才的資料夾，權限維持 `observe（只能提建議）`。
2. 建立後的畫面會顯示連線步驟。選擇你使用的 agent，依畫面把設定貼到自己的終端機或設定檔。key 只顯示一次，不要貼到對話裡。
3. 重新開啟 agent。

沒有桌面環境時，請使用者在自己的終端機執行 `fileatlas apikey create --name <agent 名稱> --targets <名稱>`，再依 [使用手冊](usage.md#api-keyrest-與-mcp) 設定連線。

## 6. 確認連線

重新開啟後，使用者再次找你時：

1. 呼叫 MCP 工具 `fileatlas_query`，`action` 為 `list_targets`，確認看得到剛才的資料夾名稱。
2. 用 `action="search_files"`、`params={"target": "<名稱>", "limit": 5}` 查詢幾個檔案。

看不到工具時，請使用者確認服務正在執行，並在設定視窗的「使用教學」核對連線設定。

## 7. 回報

告訴使用者：

- 安裝方式、設定檔位置、掃描的資料夾與檔案數
- 服務是否會在登入時自動啟動；停用方式是設定視窗的「服務」頁，或 `fileatlas service uninstall`
- 目前的權限是只能查詢與提出建議；要放寬時由使用者在設定視窗修改，計畫預設由使用者核准
- 沒有完成或沒有確認的項目
- 移除方式：方式 A 從「設定 → 應用程式」移除；方式 B 先執行 `fileatlas service uninstall`，再執行 `uv tool uninstall fileatlas`，設定與索引留在步驟 1 的資料夾
