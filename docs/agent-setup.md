# 給 AI agent 的 FileAtlas 部署步驟

這份文件給 AI agent 執行：替使用者安裝 FileAtlas、設定第一個掃描資料夾，並把自己接上 FileAtlas。使用者只需要回答步驟 1 的問題，最後重新開啟 agent；其餘由你完成。

FileAtlas 會把使用者指定的資料夾建成索引。agent 只查詢索引，不直接碰檔案；要改動檔案時提出計畫，由使用者核准。

## 必須遵守

- **一次問完再動手**：先完成步驟 1，得到回答前不要安裝或建立任何東西。
- **免責說明由使用者決定**：把步驟 1 的說明全文交給使用者，等對方在對話中明確同意。不要摘要、不要代為同意；「幫我安裝」不算同意說明。安靜模式不會再顯示說明，所以沒有得到同意就不能執行安裝程式。
- **資料夾由使用者指定**：不要自己挑選，也不要為了找資料夾去瀏覽磁碟。不接受整顆磁碟、使用者資料夾、系統資料夾或整個 NAS 共享；使用者堅持時也不要代為設定，請對方改選較小的資料夾。
- **不要讓 API key 出現在對話裡**：使用者同意後，用步驟 5 的指令建立並寫入，key 不會顯示。不要自己執行 `apikey create`（會顯示 key），不要讀取含有 key 的設定檔，也不要請使用者把 key 貼到對話。
- **維持最低權限**：不要修改 `max_mode`、`max_remove`、`allow_permanent_remove`、`auto_approve_organize`、`ask_before_run`、`lan_access`，也不要核准計畫，或替自己的 key 提高權限、增加資料夾。使用者想放寬時，請對方自己在設定視窗修改。
- **不要覆蓋既有的東西**：已經有設定檔、服務或 FileAtlas 時，停下來說明現況並詢問。
- **失敗就停下來**：回報執行的指令與錯誤訊息，不要換別的方法繞過，不要用系統管理員權限重試。

## 1. 檢查環境並詢問使用者

先做唯讀檢查：

| 檢查 | Windows（PowerShell） | Linux／macOS |
|------|------|------|
| 是否已安裝 | `Test-Path "$env:LOCALAPPDATA\Programs\FileAtlas\fileatlas.exe"`；`Get-Command fileatlas -ErrorAction SilentlyContinue` | `command -v fileatlas` |
| 是否已有設定檔 | `Test-Path "$env:LOCALAPPDATA\fileatlas\fileatlas.yaml"` | Linux `ls ~/.config/fileatlas/fileatlas.yaml`；macOS `ls ~/Library/Application\ Support/fileatlas/fileatlas.yaml` |
| 埠 8765 是否有人使用 | `Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue` | `curl -s http://127.0.0.1:8765/healthz` |
| 是否有 uv、git（只有方式 B 需要） | `Get-Command uv, git -ErrorAction SilentlyContinue` | `command -v uv git` |

再取得[使用前須知與免責說明](../deploy/inno/disclaimer.txt)的全文（[English](../deploy/inno/lang/disclaimer.en.txt)、[日本語](../deploy/inno/lang/disclaimer.ja.txt)、[简体中文](../deploy/inno/lang/disclaimer.zh-Hans.txt)），用使用者的語言原文顯示；讀不到就停下來。接著一次問完下面的問題，等待回答：

> 1. 你是否了解並同意以上的使用前須知與免責說明？
> 2. 要讓 FileAtlas 掃描哪一個資料夾？請給完整路徑，並取一個簡短的英文名稱。
> 3. 要不要在登入電腦時自動啟動 FileAtlas？不要的話，每次使用前要自己啟動。
> 4. 是否同意我建立一把 API key，並直接寫進我的 MCP 設定？這把 key 只能查詢與提出建議，而且只限第 2 題的資料夾；我看不到內容，但它會存在我的設定檔裡。不同意的話，由你自己在設定視窗建立。
>    連線後我也會把 FileAtlas 的 skill 加到我的 skills 資料夾，讓我之後優先用 FileAtlas 查詢檔案；不需要的話請告訴我。
> 5. 安裝方式：<依環境說明，見下方>，可以嗎？

第 5 題依環境填入：

- **Windows**：從 [GitHub Releases](https://github.com/HoDZadkiel/FileAtlas/releases) 下載 `fileatlas-0.1.5-windows-x64-setup.exe`（約 68 MB），核對檢查碼後安裝到預設位置。使用者已經有安裝檔時，改用那個檔案。
- **Linux／macOS**：從原始碼安裝，需要 git 與 uv；還沒安裝的，列出要執行的指令。

使用者不同意第 1 題時，停止部署。回答不明確時再問一次，不要自行解讀成同意。

## 2. 安裝

### 方式 A：Windows 安裝程式

1. 建立一個新的空資料夾，從 Releases 下載安裝檔與 `SHA256SUMS.txt`。只使用這個來源，或使用者自己提供的檔案。
2. 用 `Get-FileHash` 核對安裝檔的 SHA-256，和 `SHA256SUMS.txt` 不同就停下來。安裝檔沒有程式碼簽章；被 Windows 或防毒軟體擋下時也停下來，請使用者決定，不要修改安全設定。
3. 使用者已經同意步驟 1 的說明，才執行：

```powershell
$p = Start-Process "<安裝檔的完整路徑>" -ArgumentList '/SILENT','/SUPPRESSMSGBOXES','/NORESTART','/LANG=zh_tw','/TASKS="addpath,noautostart"' -Wait -PassThru
$p.ExitCode
```

`/LANG` 依使用者的語言填 `zh_tw`、`zh_cn`、`en` 或 `ja`。使用者不想把 `fileatlas` 加入 PATH 時，去掉 `addpath,`。

完成條件：結束代碼是 `0`，而且下面的程式存在。之後各步驟的 `fileatlas` 都換成：

```powershell
& "$env:LOCALAPPDATA\Programs\FileAtlas\fileatlas.exe"
```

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

確認使用者指定的資料夾存在。設定檔的位置見步驟 1 的表格：

- **方式 A**：安裝程式剛建立了設定檔。只把其中的 `targets: []` 那一行換成下面的內容，註解保留。
- **方式 B**：建立新的設定檔，內容只寫下面這些。
- 不是這次安裝建立的設定檔，或裡面已經有資料夾時，不要修改，停下來詢問。

其餘設定維持預設值：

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

## 5. 建立 API key 並連線

使用者在步驟 1 同意第 4 題，而且你是下面其中一種 agent 時，執行對應的指令：

```bash
fileatlas apikey connect claude-code --targets <名稱>   # Claude Code，只限 Windows
fileatlas apikey connect codex --targets <名稱>         # Codex
```

它會建立只能查詢與提出建議的 key，直接寫進你的 MCP 設定，不顯示內容。已經有 `fileatlas` 的設定時會拒絕：停下來詢問使用者，不要自己移除舊的設定。埠被無法確認的程式占用時也會停止，不建立 key：把訊息告訴使用者，不要自己結束那個程式。

**由使用者自己建立**：使用者不同意、使用其他 agent，或上面的指令不能用時，請對方：

1. 開啟設定視窗（方式 A 從開始功能表開啟「FileAtlas 設定」；其他環境執行 `fileatlas app`，它會持續執行到視窗結束）。
2. 在「API key」頁建立一把 key：範圍選剛才的資料夾，權限維持 `observe（只能提建議）`。
3. 依建立後的畫面，把連線設定貼到自己的終端機或設定檔。key 只顯示一次，不要貼到對話裡。
4. 重新開啟 agent。

沒有桌面環境時，請使用者在自己的終端機執行 `fileatlas apikey create --name <agent 名稱> --targets <名稱>`，再依 [使用手冊](usage.md#api-keyrest-與-mcp) 設定連線。

## 6. 加入 skill

使用者沒有拒絕時，把 FileAtlas 的 skill 加到你自己的 skills 資料夾。它說明何時該用 FileAtlas，以及找不到資料夾時要先問使用者。

| | 位置 |
|------|------|
| 來源（方式 A） | `$env:LOCALAPPDATA/Programs/FileAtlas/_internal/fileatlas/locales/<語言>/skill.md` |
| 來源（方式 B） | `<存放原始碼的資料夾>/src/fileatlas/locales/<語言>/skill.md` |
| Claude Code | `~/.claude/skills/fileatlas/SKILL.md` |
| Codex | `~/.codex/skills/fileatlas/SKILL.md` |

`<語言>` 依使用者的語言填 `zh-Hant`、`zh-Hans`、`en` 或 `ja`。例如在 Windows 的 Claude Code：

```powershell
$dir = "$HOME/.claude/skills/fileatlas"
if (Test-Path "$dir/SKILL.md") { "已經有 FileAtlas 的 skill，沒有修改" } else {
  New-Item -ItemType Directory -Force $dir | Out-Null
  Copy-Item "$env:LOCALAPPDATA/Programs/FileAtlas/_internal/fileatlas/locales/zh-Hant/skill.md" "$dir/SKILL.md"
}
```

- 照原檔複製，不要改寫內容，也不要改其他 skill 或 agent 的全域指示（例如 `CLAUDE.md`、`AGENTS.md`）。
- 已經有 `SKILL.md` 時不要覆蓋，詢問使用者。
- 其他 agent 有 skills 資料夾時，用同樣方式加入；不確定位置就略過並告訴使用者。

完成後請使用者重新開啟 agent，再請你「列出 <名稱> 資料夾的檔案」。

## 7. 確認連線

重新開啟後，使用者再次找你時：

1. 呼叫 MCP 工具 `fileatlas_query`，`action` 為 `list_targets`，確認看得到剛才的資料夾名稱。
2. 用 `action="search_files"`、`params={"target": "<名稱>", "limit": 5}` 查詢幾個檔案。

一定要用 FileAtlas 的工具確認；直接列出資料夾不算連線成功。看不到工具時，請使用者確認服務正在執行，並在設定視窗的「使用教學」核對連線設定。

## 8. 回報

告訴使用者：

- 安裝方式、設定檔位置、掃描的資料夾與檔案數
- 服務是否會在登入時自動啟動；停用方式是設定視窗的「服務」頁，或 `fileatlas service uninstall`
- 建立的 API key 名稱與範圍。目前的權限是只能查詢與提出建議；要放寬時由使用者在設定視窗修改，計畫預設由使用者核准
- skill 加在哪裡；不需要時刪除 `fileatlas` 這個 skill 資料夾即可
- 沒有完成或沒有確認的項目
- 移除方式：方式 A 從「設定 → 應用程式」移除；方式 B 先執行 `fileatlas service uninstall`，再執行 `uv tool uninstall fileatlas`，設定與索引留在步驟 1 的資料夾
