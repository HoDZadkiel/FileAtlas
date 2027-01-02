# FileAtlas 使用手冊

README 只放最短路徑；本檔收錄完整的指令與設定說明。設計依據見 [architecture.md](architecture.md)。

> [!WARNING]
> **目前是試用版，可能有尚未發現的問題。**
>
> - **先用小資料夾試用**：選一個檔案不多、內容不重要的資料夾。
> - **不要指定整顆磁碟或大範圍的資料夾**：例如整個 `C:/`、`D:/`、使用者資料夾、系統資料夾或整個 NAS 共享。
> - **先備份**：重要的檔案要另外保留一份備份，不要只依賴 FileAtlas 的還原功能。
> - **維持預設權限**：預設只能查詢與提出建議，不會更動檔案。試用期間不要開啟永久移除。
>
> 本軟體依 Apache License 2.0 按「現狀」提供，不附任何保證。在法律允許的範圍內，作者不對使用本軟體造成的檔案遺失、損壞或其他損失負責。

## 目錄

- [掃描與索引](#掃描與索引)
- [API key、REST 與 MCP](#api-keyrest-與-mcp)
- [標籤與全文搜尋](#標籤與全文搜尋)
- [變更計畫（Plan）](#變更計畫plan)
- [隔離區](#隔離區)
- [常駐服務](#常駐服務)
- [Windows 安裝版](#windows-安裝版)
- [Windows 免安裝版](#windows-免安裝版)
- [Linux 免安裝版](#linux-免安裝版)
- [macOS 版](#macos-版)
- [設定 App](#設定-app)
- [唯讀網頁](#唯讀網頁)
- [部署 profile 與讀寫分離](#部署-profile-與讀寫分離)
- [Docker](#docker)
- [開發](#開發)

## 掃描與索引

```powershell
copy config\fileatlas.example.yaml <使用者設定目錄>\fileatlas.yaml   # 或以 -c / FILEATLAS_CONFIG 指定
uv run fileatlas db migrate          # 建立 / 升級資料庫（預設為使用者資料目錄下的 SQLite）
uv run fileatlas targets sync        # 把 YAML 的掃描目標同步進資料庫
uv run fileatlas scan <target>       # 立即掃描（--full 重讀所有檔案內容）
uv run fileatlas runs list           # 掃描紀錄
uv run fileatlas runs show <id>      # 錯誤與待核准刪除
uv run fileatlas runs approve <id>   # 核准被安全閥擋下的刪除（只影響索引，不動檔案）
uv run fileatlas runs reject <id>    # 丟棄被安全閥擋下的刪除，索引維持原狀
uv run fileatlas history prune [<target>] [--dry-run]   # 清除超過 history_days 的變更歷史（worker 每天也會自動執行）
```

PostgreSQL：設定 `FILEATLAS_DATABASE_URL=postgresql+psycopg://user:pass@host/db`（機密只放環境變數）。

**測試用假資料**：`uv run python src/scripts/make_sample_tree.py` 會在 `src/examples/sample-tree/`（已列入 `.gitignore`）產生假的照片、影音、PDF / Office、重複檔、敏感檔與特殊檔名，可直接當 target 的 root 掃描。同一個 `--seed` 產生的內容完全相同；`--force` 重新產生（只會刪除本腳本產生過的目錄）。

**一鍵試玩環境**：`uv run python src/scripts/playground.py` 會在 `src/sandbox/playground/`（不入版控）建好假資料、設定檔、SQLite、兩把測試 API key（clear／full 與 masked／observe）、網頁帳號 `demo` 與 `mcp.json`，憑證寫在 `credentials.env`。加 `--serve` 直接啟動服務（網頁 http://127.0.0.1:8765/ui），`--reset` 整個重建。

## API key、REST 與 MCP

```powershell
uv run fileatlas apikey create --name claude-desktop --targets projects --display masked   # 明文只顯示一次
uv run fileatlas apikey connect codex --targets projects   # 建立最低權限的 key 並寫進 agent 的 MCP 設定，不顯示 key；也可用 claude-code（只限 Windows）
uv run fileatlas apikey list
uv run fileatlas apikey rotate claude-desktop    # 忘記或外洩時重新產生：設定不變，舊的 key 立即失效
uv run fileatlas apikey disable claude-desktop   # 暫時停用；enable 恢復，原本的 key 可繼續使用
uv run fileatlas apikey revoke claude-desktop    # 撤銷：無法恢復，名稱也不能再用
uv run fileatlas api                          # REST，預設 http://127.0.0.1:8765（Authorization: Bearer <key>）
uv run fileatlas mcp --transport http         # MCP over HTTP，預設 http://127.0.0.1:8766/mcp
```

**MCP 接入（網址，建議）**：連到執行中的 `fileatlas serve`（建議設為常駐；臨時模式閒置後會結束，結束後就連不上）。沒有有效的 key 時連不上（401）。多人共用電腦時請改用下面的 stdio：其他帳號的程式也能占用這個埠，冒充服務收到你的 key。`apikey connect` 在埠上有程式、但無法確認是你的 FileAtlas 時會停止，不建立 key；服務剛啟動或正忙時請稍後再試。設定 App 的「使用教學」會產生各 agent 的設定，以 Claude Code 為例：

```powershell
claude mcp add --transport http fileatlas http://127.0.0.1:8765/mcp -s user --header "Authorization: Bearer PASTE_KEY_HERE"
```

指令照原樣執行，不要把 key 寫進去。執行後完全結束 Claude Code，用文字編輯器打開使用者資料夾裡的 `.claude.json`，把 `PASTE_KEY_HERE` 換成 key 並存檔，再重新開啟。寫在指令裡的 key 會留在終端機的歷史紀錄；在 Linux、macOS 上，指令執行時這台電腦的其他帳號也看得到。已經這樣做過、又有其他人使用這台電腦時，用 `apikey rotate` 換一把。

Codex 在 `~/.codex/config.toml` 加上：

```toml
[mcp_servers.fileatlas]
url = "http://127.0.0.1:8765/mcp"
http_headers = { Authorization = "Bearer <key>" }
```

**MCP 接入（stdio）**：Claude Desktop 不能連到本機網址，要用這個方式；其他 agent 也可以用。服務（常駐或臨時）執行中才能查詢；關閉服務後 agent 會收到「服務已關閉」，重新開啟就能繼續，不用重新啟動 agent。從原始碼安裝時，先切換到原始碼資料夾再執行 `uv tool install --python 3.12 ".[app]"`（FileAtlas 沒有發行到 PyPI：只寫名稱會去那裡找，可能裝到別人的同名套件），之後 `fileatlas` 會在 PATH 上：

```json
{
  "mcpServers": {
    "fileatlas": {
      "command": "fileatlas",
      "args": ["mcp", "--transport", "stdio"],
      "env": {
        "FILEATLAS_API_KEY": "fa_...",
        "FILEATLAS_CONFIG": "C:/path/to/fileatlas.yaml"
      }
    }
  }
}
```

開發中直接從原始碼跑，可改成 `"command": "uv"`、`"args": ["run", "--project", "<專案路徑>", "fileatlas", "mcp"]`，並在 env 加上 `UV_PROJECT_ENVIRONMENT`。

stdio MCP 隨 agent 啟動與結束，不會因閒置自行結束。升級 FileAtlas 會結束執行中的 MCP；之後 agent 顯示連線中斷（例如 `Transport closed`）時，重新啟動 agent。

**權限（D38）**：`--mode` 是預設組合，`--rename`／`--remove` 可分別覆寫。

| 權限 | 允許的操作 |
|------|-----------|
| `--rename` | mkdir、move、rename |
| `--remove safe` | remove 移入安全移除目錄（`.fileatlasdelete`，可還原） |
| `--remove permanent` | 另外可提出永久移除（見[永久移除](#永久移除)） |

`observe` = 全關（只能提建議，由你匯出腳本自行執行）、`organize` = `--rename`、`full` = `--rename --remove safe`。每項權限都不能超過 target 的上限（`max_mode`，或分別設定 `max_rename`、`max_remove`），以較嚴的一方為準。資料夾上限預設是 observe：key 設成 full 但 agent 說只能查詢時，要放寬的是資料夾的權限，不用重建 key。

**目錄白名單（D39）**：`--scope` 限定 key 只能看到 target 內的某些目錄（含其底下全部）。白名單外的項目對這把 key 完全不存在：樹狀結構、搜尋、重複檔、變更歷史與統計都只算白名單內，查詢白名單外的 id 或路徑一律回 not_found；Plan 的來源或目的地在白名單外整份拒絕。`--scope` 不接受空值或整個 target；要整個 target 就不要加這個選項，修改時用 `--clear-scope`。

```powershell
uv run fileatlas apikey create --name sorter --targets projects --mode organize --scope "inbox,photos/2026"
uv run fileatlas apikey edit sorter --remove safe              # 只改指定的項目，其他保留
uv run fileatlas apikey edit sorter --scope "projects:inbox"   # 以新的白名單取代整份；--clear-scope 恢復整個 target
```

**避免 agent 繞過 FileAtlas（D46）**：REST 與 MCP 不會回傳資料夾的實際位置，錯誤訊息裡的位置也會換成 `<資料夾>`；網頁與設定 App 照常顯示。這只減少線索：能執行指令或讀寫檔案的 agent，仍可能從設定檔、索引資料庫或搜尋磁碟找到檔案。要擋住，讓 agent 用另一個帳號、在那個帳號自己的登入工作階段執行（Windows）：

1. 在「設定」→「帳戶」→「其他使用者」新增一個標準帳號，例如 `agent`。不要設成系統管理員。
2. 每個資料夾執行 `icacls "<資料夾位置>" /deny "agent:(OI)(CI)F" /T /C /L` 與 `icacls "<資料夾位置>\*" /deny "agent:F" /T /C /L`，顯示的失敗數量要是 0；移入檔案或變更權限後再執行一次。要恢復時執行 `icacls "<資料夾位置>" /remove:d agent /T /C /L`。
3. 用「切換使用者」登入這個帳號，在那裡安裝並執行 agent。不要在自己的桌面用 `runas`：同一個桌面上的程式可以操作你的視窗。
4. FileAtlas 服務設為常駐，agent 用網址連線。做法見上面的「MCP 接入（網址，建議）」
5. 在那個帳號執行 `Get-ChildItem "<資料夾位置>"`，應該顯示拒絕存取；再各挑一個子資料夾與檔案確認，也要拒絕。

安裝版的設定檔與索引在你的 `%LOCALAPPDATA%\fileatlas`，其他標準帳號預設讀不到；免安裝版或把資料庫放在別處時，那個資料夾也要做第 2 步。有些 agent 的沙箱會自行加上讀取權限（例如 Codex 的 `CodexSandboxUsers`），可用 `icacls "$env:LOCALAPPDATA\fileatlas"` 查看。Linux、macOS 的做法相同：另開帳號，並以檔案權限不讓它讀寫。

**agent 行為紀錄（D40）**：每次 REST／MCP 呼叫（包括驗證失敗，不記 key 明文）、CLI 的人工操作、Executor 的每一步都寫入 `audit_log`；Executor 的紀錄連到提出 Plan 的 key；在第一步之前就被擋下的 Plan 記為 `plan.blocked`。「API key」欄是使用的 key 名稱，網頁帳號與本機操作另列在「操作者」欄。使用已停用或撤銷的 key 時記下是哪一把；認不出來的 key 在 CLI 顯示為 `-`，在 App 顯示為「無法辨識」。masked key 提出的 Plan，紀錄中不含真實路徑。沒有通過驗證的呼叫，同一種每小時合併成一筆，`attempts` 是至少的次數。紀錄保留 `audit_days` 天（預設 365，0 = 永久），由 worker 每天清除。

```powershell
uv run fileatlas audit list --key sorter --since 2026-12-01            # 新的在前；--params 一併顯示參數
uv run fileatlas audit list --interface executor --status error        # Executor 失敗的步驟
```

`audit list` 在終端機顯示時依寬度折行，接續的行以「│」開頭；導向檔案或管線時一筆一行、以定位字元分欄。用 `less` 之類的工具看時，設定環境變數 `COLUMNS` 就會照指定的寬度折行。

MCP 只提供兩個工具，避免沒用到時佔用 agent 的上下文：

- `fileatlas_query`：查詢。`action` 為 `list_targets`、`get_tree`、`search_files`、`get_file_info`、`find_duplicates`、`get_changes`、`get_stats`、`get_scan_status`、`get_plan`、`list_plans`
- `fileatlas_request`：提出變更計畫（`propose_plan`）或要求掃描（`trigger_scan`）

參數放在 `params`；不帶參數呼叫 `fileatlas_query`（`action="help"`）會列出所有動作與用法。所有查詢與請求都以動作名稱寫入 `audit_log`。

### 資料時間與過期警告

查詢結果的開頭是 `index`：`as_of` 是資料的時間。錯過這個資料夾預定的掃描、最近一次掃描失敗、從沒掃描過，或有檔案還沒讀內容時，會多一段 `warning`，agent 會先告訴你資料是什麼時候的再回答；找不到檔案時也會附上，避免把「還沒掃到」說成「沒有這個檔案」。是否過期依各資料夾自己的排程判斷：每週掃描的資料夾放三天不會警告。沒有警告只代表掃描照預定進行，掃描之後才改的檔案仍然查不到。網頁與計畫確認視窗會顯示同樣的提醒。查詢不會自動開始掃描。

### 三種掃描

| `trigger_scan` 的 `mode` | 做什麼 | 適合 |
|---|---|---|
| `list`（預設） | 只更新檔案清單：名稱、大小、時間、搬移與刪除，不讀內容 | 想知道現在有哪些檔案 |
| `incremental` | 更新清單，並讀新增與變更的檔案 | 找重複檔、搜尋內文之前 |
| `full` | 重讀所有檔案，依 `full_policy` 決定何時執行 | 檢查內容有沒有悄悄改變或損壞 |

agent 依需求選擇，key 要有觸發掃描的權限。以前沒有寫 `mode` 時是增量掃描，現在改成只列清單；`full=true` 的寫法照舊可用。

## 標籤與全文搜尋

在 target 設定 `tag_rules`（依副檔名、mime 或路徑產生標籤）與 `content_index: true`（擷取 txt／md／PDF／docx／xlsx／pptx 的內文）後，agent 可用 `search_files` 的 `tag`、`text` 參數搜尋。內文只存在索引中，任何 API／MCP 都不會回傳內文；masked 模式不能依內文搜尋，也只看得到依副檔名或 mime 產生的標籤。agent 可以靠反覆搜尋推測內文，所以每把 key 限 10 分鐘 30 次、一天 300 次內文搜尋；`content_index` 預設關閉，也可以在設定 App 的資料夾選項切換；關閉時依內文搜尋會回錯誤，關閉後立即生效。內容不能讓 agent 推知時，請不要開啟。改了 `tag_rules` 想立即套用，執行 `fileatlas index rebuild`。

## 變更計畫（Plan）

agent 提出、由你決定：

```powershell
uv run fileatlas plan list --status suggested      # observe 模式的建議
uv run fileatlas plan show <id>                    # 以真實路徑檢視，並與目前索引比對
uv run fileatlas plan export <id> --format ps1     # 匯出腳本，檢查後自行執行（Linux / macOS 用 --format sh；--root 可替換根目錄；多人共用的資料夾在 Windows 上請用 ps1）
uv run fileatlas plan watch                        # 在終端機等待計畫，逐份顯示後輸入 y／n（Ctrl+C 離開）
uv run fileatlas plan approve <id>                 # organize / full 模式：核准後由 worker 的 Executor 執行（移除量大時要輸入 REMOVE <數量>）
uv run fileatlas plan approve <id> --skip 2 --skip 5   # 只執行一部分：不做 #2 與 #5，需要它們的步驟也會一起取消
uv run fileatlas plan execute <id>                 # 不等 worker，立即執行已核准的 Plan；沒有全部完成時結束碼為 1
uv run fileatlas plan undo <id> [--op <序號>]      # 逆序還原（mkdir 建立的資料夾會保留）；--op 只還原單一步；有步驟沒還原成功時結束碼為 1。已個別還原或清除的項目會略過，不影響其他步驟
uv run fileatlas plan recover [<id>]               # 執行中斷而卡住的 Plan：判斷中斷那一步是否完成、解除鎖定並重新掃描
uv run fileatlas plan reject <id> --reason "..."
uv run fileatlas oplog [--target t] [--plan id]    # 依時間列出 Executor 執行過的每一步（含失敗與已還原）
```

核准畫面：紅色是永久刪除（無法復原），黃底是移入隔離區（可以還原），輸入處正上方列出受影響的檔案（最大的 10 個，資料夾會展開）。索引已與提出時不同的 Plan 會直接拒絕，不會先問。不想要顏色時設環境變數 `NO_COLOR=1`；輸出到檔案時自動不上色。標題、理由與檔名中的控制字元與看不見的字元會顯示成 `<U+001B>` 這樣的代碼。

**確認視窗**（Windows／macOS，D54）：服務執行中時，agent 提出需要核准的計畫後幾秒內會跳出視窗，列出會動到的檔案、數量與大小。按「同意執行」就會執行，不用輸入指令；按「拒絕」則不執行並關閉視窗（還有別份計畫時換下一份）。只想執行一部分時，取消勾選不要的項目再按「同意執行」（D64）：數量會跟著更新；需要已取消項目的步驟（例如要搬進沒有建立的資料夾）會一起取消，並寫明原因；agent 查詢結果時也會知道哪些沒有做。有檔案在計畫提出後變動時，可以只取消那幾項，不必整份拒絕。API key 設成顯示假名時，名稱有衝突或會取代檔案的步驟不能單獨取消，因為 agent 會從哪幾步沒有執行推測出真實名稱；不想執行時請拒絕整份計畫。視窗大小固定，Windows 上沒有標題列，拖曳最上面那一列可以移動。還沒決定時按 Alt+F4 關閉，計畫會保留，下次啟動服務或有新的計畫時會再列出，也可以用上面的指令處理。執行完成後視窗會自動關閉；失敗時會留著，讓你看到原因。用鍵盤按「同意執行」時要先勾選「我看過了」，避免正在打字時誤按 Enter。含永久刪除的計畫只能用指令核准，所以另外有「關閉」按鈕，關閉不等於拒絕；Linux 與 Docker 沒有這個視窗。在聊天中回覆 agent「核准」沒有作用。

**在終端機逐份核准**：Linux 主機、Docker 或用 SSH 連線時，開著 `fileatlas plan watch`（Docker 用 `docker exec -it <容器> fileatlas plan watch`）。AI 提出計畫後會顯示說明、檔案清單、數量與大小，輸入 `y` 執行、`n` 拒絕，完成後顯示結果與還原指令。直接按 Enter 不算回答；含永久刪除時還要輸入 `DELETE <數量>`。按 Ctrl+C 離開，還沒決定的計畫會維持待核准，下次再開會重新列出。

**不想逐份核准**（D55）：在設定 App 的「設定」關閉「執行計畫前先問我」，或在 `fileatlas.yaml` 加上 `ask_before_run: false`（Linux、Docker 等沒有桌面的主機用這個；服務會自動套用，不用重新啟動）。之後資料夾與 API key 權限內的計畫，提出後就直接執行，包含移入隔離區；每份計畫仍有紀錄，可以用 `plan undo` 還原。永久刪除、使用假名的 AI 建立資料夾、搬移或改名，以及移除含有未索引檔案的資料夾，仍要你核准。之後重新開啟詢問，或停用、撤銷提出計畫的 key，還沒執行的計畫會改成等你核准。關閉前請先確認每個資料夾與 key 的權限都是你要的範圍。

masked 的 key 提出的新資料夾名稱與改名，撞名或不合法時不會告訴 agent（否則能用來猜出真實檔名），而是在 `plan show`／`plan approve` 顯示給你看並擋下；請 `plan reject` 後讓 agent 換個名稱。這類 Plan 即使開了 `auto_approve_organize` 也要人工核准，只有搬移的 Plan 不受影響。

安全機制：Executor 動檔案前會重算 hash，與提出 Plan 時不同就不執行；目的地已有檔案時預設不覆寫，只有操作帶 `replace` 且舊檔符合 target 的 `replaceable` 規則（或內容完全相同且 `replace_identical: true`，執行前會逐位元組比對）才會取代，舊檔一樣先移入隔離區、可 undo；每份 Plan 的移除量有上限（`max_remove_per_plan`）；核准、還原、purge 等人工操作都寫入 `audit_log`。

### 永久移除

預設關閉。agent 的 remove 帶 `permanent: true` 時會真正刪除、**無法復原也不能 undo**（整份都是永久移除的 Plan 執行 `plan undo` 會被拒絕，狀態不變；混合的 Plan 只還原其他步驟）。三個條件都成立才可提出與執行：

1. key 的權限是 `--remove permanent`；
2. target 設定 `max_remove: permanent` 與 `allow_permanent_remove: true`；
3. 每份含永久移除的 Plan 都由你在 CLI 核准：`plan approve` 會列出要刪除的檔案並要求輸入 `DELETE <檔案數>`；同一份 Plan 的一般移除也超過門檻時，要一起輸入，例如 `DELETE 1 REMOVE 25`。即使加 `--yes` 或開了 `auto_approve_organize` 也一樣。

```yaml
targets:
  - name: projects
    max_mode: full
    max_remove: permanent
    allow_permanent_remove: true
```

Executor 刪除前會逐一比對 hash，所以還沒有 hash 的檔案（尚未擷取或擷取失敗）不能永久移除，請等擷取完成或改用一般 remove；刪除資料夾時，底下每個檔案都必須在索引中且內容沒變。提出 Plan 後新增、修改或刪除了底下的檔案（即使已經重新掃描），或出現連結、敏感檔，都會讓那一步停止，不會刪除，需要重新提出 Plan；升級前提出、尚未執行的資料夾永久移除也要重新提出。核准後若把 target 的永久移除關掉，Plan 不會執行。執行中斷時，已移入 `.fileatlasdelete` 但還沒刪除的項目會留在那裡，`plan recover` 會說明，確認後用 `quarantine purge` 刪除。檔案被鎖住或唯讀而刪不掉時，那一步標為失敗，項目同樣留在 `.fileatlasdelete`，可用 `quarantine restore` 還原，或排除原因後 `quarantine purge`；資料夾可能已刪除一部分。`observe` 模式匯出的腳本只做安全移除。

## 隔離區

一般的 `remove` 只會搬進 `<root>/<quarantine_dir>/<plan_id>/<原相對路徑>`（`quarantine_dir` 預設 `.fileatlasdelete`，必須在同一個共享內），到期也不會自動刪除。升級前移入舊目錄 `.fileatlas-quarantine` 的項目留在原處，照樣可以還原與 purge；兩個目錄都不會被掃描。隔離區對其他能存取共享的人是看得到的，見 [nas-mount.md](nas-mount.md#隔離區看得到嗎)：

```powershell
uv run fileatlas quarantine list
uv run fileatlas quarantine restore <id>          # 搬回原路徑並重新掃描
uv run fileatlas quarantine purge --expired       # 真正刪除，無法復原；須輸入項目數，檔案刪除前比對 hash
```

還原時內容和移入時不同會被拒絕，請自行搬回。0.1.3 以前移入、超過 8 GiB（或 20,000 個檔案），或多了 `desktop.ini` 這類檔案的項目無法完整比對：請先檢查內容，再加 `--accept-unverified`。`plan undo` 相同；搬移或改名後改過的檔案、超過 256 MiB（`partial_hash_threshold_mib`）的檔案、含有這種大檔的資料夾，以及升級前執行的搬移與改名，也要這樣確認。已經手動刪除的項目，執行 purge 會把紀錄標為已清除。資料夾停用時仍可還原，重新啟用並掃描後才會回到索引；已從設定檔移除的資料夾要先加回設定，才能還原或清除它的項目。Linux、macOS 的隔離資料夾只有執行 FileAtlas 的帳號能進入；既有的隔離資料夾屬於別的帳號時，移除與取代會失敗。匯出的 PowerShell 腳本新建的隔離資料夾，只有執行的人、SYSTEM 與系統管理員能存取（網路磁碟除外）。隔離資料夾屬於別的帳號，或在 Linux、macOS 上其他帳號進得去時，腳本會停止。

真正刪除檔案的只有 `quarantine purge` 與[永久移除](#永久移除)。purge 前會比對內容，與移入隔離區時不同就拒絕：檔案重算 hash；資料夾比對底下所有項目的路徑、大小與修改時間（不重算 hash，並略過 `Thumbs.db`、`.DS_Store` 這類系統自動產生的檔案）。資料夾被拒絕時，請先把要保留的檔案移走，再手動刪除。舊版移入的資料夾沒有紀錄可以比對，確認畫面會註明，執行前請先看過。

**Prometheus**：`/metrics` 要帶 API key（`Authorization: Bearer …`，不限 target 與目錄的 key）才會列出各 target 的統計；沒帶 key 只有整體數字。

**反向代理與公開網域**：以自己的網域連線時，把網域加進設定檔的 `web.allowed_hosts`，否則沒帶有效 key 的請求（例如監控 `/healthz`）會回 403。IP、`localhost` 與這台電腦的名稱（含 `.local`）不用設定；其他名稱（例如 `nas.lan`、Docker 的服務名稱）也要列出。自行改過 `fileatlas.docker.yaml` 時，要自己加上 `web` 與 `worker`。

**登入失敗的封鎖**：同一個來源位址登入失敗 5 次後，每 3 分鐘才能再試一次（`web.lockout_minutes` ÷ `web.max_failed_logins`），不論試的是哪個帳號；重新啟動服務會清除。同一個帳號 15 分鐘內失敗 20 次就暫停 15 分鐘，可用 `fileatlas user unlock` 解除。曾經登入成功的瀏覽器另外計算，不受別人影響。反向代理不在同一台電腦（包括 Docker 容器）時，把代理的位址設在環境變數 `FORWARDED_ALLOW_IPS`（compose 寫在 `deploy/.env`），並讓代理送出 `X-Forwarded-For`，否則所有訪客共用同一個次數。代理在同一台電腦時也建議設成 `127.0.0.1`，否則所有訪客合計失敗 10 次後就要等待。服務重新啟動後，網頁要重新登入。

## 常駐服務

```powershell
uv run fileatlas serve                            # worker + REST + MCP，同一個埠：http://127.0.0.1:8765
                                                  #   REST: /   唯讀網頁: /ui   MCP: /mcp   健康檢查: /healthz   Prometheus: /metrics
uv run fileatlas serve --only worker              # 拆分部署：只跑排程 / 掃描 / Executor（metrics 在 :9108）
uv run fileatlas serve --only api,mcp             # 拆分部署：只跑 HTTP（可多個）
uv run fileatlas serve --run-mode ephemeral       # 臨時模式：閒置後自行結束
```

**常駐／臨時模式（D37）**：預設常駐（`run_mode: resident`）。臨時模式（`--run-mode ephemeral` 或設定 `run_mode: ephemeral`）在 `ephemeral_idle_minutes`（預設 5）分鐘內沒有通過驗證的 REST／MCP 呼叫時自行結束；有排隊中或執行中的掃描、已核准或執行中的 Plan 時不結束，處理完才重新計時。臨時模式不跑 `cron` 排程，只處理 agent 觸發的掃描與已核准的 Plan。啟動與閒置結束都寫入 `audit_log`。

日誌寫到 stderr，預設是純文字；要交給 Loki、ELK 等收集時，在 YAML 設定 `log.format: json`（或環境變數 `FILEATLAS_LOG__FORMAT=json`），每行一筆 JSON，含 `ts`、`level`、`logger`、`msg`，以及 `target`、`run_id`、HTTP 的 `method`／`path`／`status` 等欄位。

worker 依 YAML 中各 target 的 `cron` 排程增量掃描、`full_cron`（選用）排程全量掃描（重讀所有檔案內容，抓出 mtime 沒變的內容變更；手動執行用 `fileatlas scan <target> --full`）。星期請寫 `mon`～`sun`，例如每週日 04:00 是 `0 4 * * sun`；數字的意思和一般 crontab 不同，`0` 是星期一。worker 也處理 `trigger_scan` 排入的掃描與已核准的 Plan。agent 可用 `trigger_scan(mode="full")` 請求全量，但只是排程：worker 依各 target 的 `full_policy`（`min_interval_hours`、`window`）決定立即執行、延後到允許時段，或改做增量。同一個資料庫只能有一個 worker：第二個 worker 啟動時會被拒絕（以資料庫中的租約判斷；前一個 worker 異常結束時，同一台電腦上、或重新啟動的同一個容器裡的下一個 worker 會直接接手；在別台電腦或重建的容器裡則約 2 分鐘後才能接手，前一個 worker 已超過 1 分鐘沒有續約時，新的 worker 會等到那時自動接手，不會結束）。掃描途中行程被中斷時，那筆掃描以同樣的規則標為 `failed`，target 可以重新掃描；不會自動重跑，等下一次排程或手動觸發。

**錯過排程與白天的掃描（D63）**：預定時間電腦關機或在睡眠時，常駐服務會在開機或睡醒 10 分鐘後補掃一次，只更新檔案清單，不讀內容。只列清單時留下的檔案，之後在背景分批讀取：

- 電腦閒置時全速讀；有人在用時不讀，但等超過 24 小時就會慢慢讀。Windows 是 5 分鐘沒有操作、而且沒有在播放影片或開會時算閒置；螢幕一直被某個程式保持開啟時，30 分鐘沒有操作就慢慢讀（每秒 5 MiB）。Linux 桌面依系統的閒置設定（systemd-logind）。用電池時都不算閒置
- macOS、沒有桌面的主機，以及 Windows 切換到別的使用者或遠端桌面中斷時無法判斷，一律慢慢讀（每秒最多 5 MiB）。agent 觸發的增量掃描也用同樣的速度
- 夜間的排程掃描、設定 App 的「立即掃描」與 `fileatlas scan` 維持原本的速度；要限制它們，用 `read_limit_mib_s`
- 臨時模式不補掃也不補讀；要讀內容，請 agent 用 `mode="incremental"` 觸發，或執行 `fileatlas scan`
- 常駐服務以較低的優先順序執行。Linux（`Nice=10`）升級後要重新執行 `fileatlas service install` 才會套用

**登入時自動啟動（`fileatlas service`）**：以目前使用者身分執行，不需要系統管理員。

```powershell
fileatlas service install            # 建立並立即啟動；--port 改埠、--no-start 只建立不啟動；重複執行會覆蓋
fileatlas service status             # 狀態；沒有安裝時結束代碼為 3
fileatlas service uninstall          # 停止並移除
```

- Windows：建立工作排程器的工作「FileAtlas」，登入時啟動、不限執行時間、改用電池也不停止、失敗時每分鐘重試（最多 3 次）。執行的是無視窗版（免安裝版的 `fileatlasw.exe`，或 `pythonw.exe -P -m fileatlas`），所以不會跳出主控台視窗；日誌寫到資料目錄的 `logs/fileatlas.log`（超過 10 MB 時，內容移到 `.log.1` 再重新開始，執行中也一樣；最多約 20 MB）。這台電腦的其他帳號已經用掉「FileAtlas」這個名稱時，會改用「FileAtlas (代號)」
- Windows 另外建立工作「FileAtlas Icon」：登入時在右下角（系統匣）放圖示，按一下打開設定視窗，按右鍵可以選「開啟網頁」；看不到時可能收在「^」裡。從圖示選「結束」只關閉設定 App，服務照常執行，下次登入會再出現。需要 `app` extra（安裝版與免安裝版已內建）
- Linux：建立 systemd 使用者服務 `~/.config/systemd/user/fileatlas.service`（`Restart=on-failure`）；日誌用 `journalctl --user -u fileatlas.service`。要在登出後繼續執行，請執行一次 `loginctl enable-linger`。
- macOS：建立 LaunchAgent `~/Library/LaunchAgents/com.github.hodzadkiel.fileatlas.plist`，登入時啟動，異常結束時重啟（至少間隔 10 秒）；日誌寫到資料目錄的 `logs/fileatlas.log`，大小限制與 Windows 相同。`--no-start` 只寫入檔案，下次登入才載入。launchd 不讀 `~/.zshrc` 等 shell 設定檔，機密要用 `launchctl setenv FILEATLAS_DATABASE_URL …` 設定（重新開機後要再設一次）；掃描受保護的資料夾要先授權，見 [macOS 版](#macos-版)。
- Windows 會檢查程式所在的資料夾與上層資料夾：這台電腦的其他帳號可以修改時，`service install` 與設定 App 的「服務」頁會顯示警告（不會擋下），因為對方換掉程式後，就會在你登入時以你的身分執行。處理方式見[免安裝版的位置](#windows-免安裝版)
- 設定檔以絕對路徑寫進排程（`--config` 或 `FILEATLAS_CONFIG` 指定的，否則為預設位置），改了設定檔位置要重新 install。機密（例如 `FILEATLAS_DATABASE_URL`）要設成**使用者層級**的環境變數，常駐的行程才讀得到。

## Windows 安裝版

執行 `fileatlas-<版本>-windows-x64-setup.exe`，只安裝給目前的使用者，不需要系統管理員（沒有程式碼簽章，SmartScreen 出現時選「其他資訊 → 仍要執行」）。

| 安裝時建立 | 位置 | 移除時 |
|------|------|------|
| 程式檔 | 預設 `%LOCALAPPDATA%\Programs\FileAtlas`，第一次安裝可選其他位置 | 刪除 |
| 「FileAtlas 設定」「FileAtlas 命令列」捷徑 | 使用者的開始功能表；勾選時桌面也有「FileAtlas 設定」 | 刪除 |
| 使用者 PATH 裡的安裝資料夾（第一次安裝預設勾選；升級時要自己勾選） | `HKCU\Environment` | 只去掉這一項 |
| 「應用程式與功能」的項目 | `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall` | 刪除 |
| 排程工作「FileAtlas」（安裝時選擇「登入 Windows 時啟動」，或之後在設定 App 啟用常駐） | 工作排程器 | 停止並刪除 |
| 排程工作「FileAtlas Icon」（和上一項一起建立） | 工作排程器 | 刪除 |
| 系統匣圖示的顯示設定（Windows 自己記的） | `HKCU\Control Panel\NotifyIconSettings` | 刪除 |
| 設定檔、索引資料庫、`mask_secret`、日誌 | `%LOCALAPPDATA%\fileatlas` | **詢問，預設保留** |

- **安裝位置**：不能選設定與資料庫的資料夾、免安裝版的資料夾、已有其他檔案的資料夾、沒有寫入權限的位置（例如 `C:\Program Files`）、屬於其他帳號的資料夾或網路磁碟。選在使用者資料夾以外時，安裝程式會收緊那個資料夾（以及這次一起建立的上層資料夾）的權限：只有你與系統管理員可以修改，其他帳號只能讀取；升級時還沒收緊的也會補上。原本就存在的上層資料夾不會更動：可以被其他帳號改名或換掉時不能安裝在底下；已經裝在那裡的可以升級，但會顯示警告（讀不到權限的上層資料夾也會警告）。沒有權限功能的磁碟（例如 exFAT）不能安裝。位置經過連結時要改選實際位置。升級時會顯示原位置但不能修改；要換位置，先移除（選擇保留資料）再重新安裝
- **第一次設定**：開啟「FileAtlas 設定」，在「資料夾」加入要掃描的位置並按「立即掃描」，在「服務」啟動服務，再到「API key」建立 key。其他設定在 `%LOCALAPPDATA%\fileatlas\fileatlas.yaml`（完整範例是安裝資料夾的 `fileatlas.example.yaml`），也可以從「資料夾」頁開啟
- **命令列**：安裝時保留「讓終端機可以直接執行 fileatlas 指令」的勾選，重新開啟終端機後就能執行 `fileatlas scan <target>`。沒有勾選時，從開始功能表開啟「FileAtlas 命令列」，或寫完整路徑，例如 `& "$env:LOCALAPPDATA\Programs\FileAtlas\fileatlas.exe" scan <target>`。Claude Desktop 的 MCP 設定與下面免安裝版相同，`command` 要寫完整路徑
- **語言**：安裝時可選繁體中文、簡體中文、英文或日文。第一次安裝時，設定 App 使用同一種語言，之後可在「設定」頁更改
- **直接升級**：設定 App 的「設定」→「版本與更新」→「檢查更新」，有新版時按「下載並升級」。下載後先比對檢查碼，再裝到原本的位置並重新開啟設定視窗。「臨時」服務要自己再開啟。只有按下按鈕時才會連線到 GitHub，不會自動檢查
- **用安裝檔升級**：直接執行新版的安裝程式，會自動找到原本的位置，並顯示目前與這次的版本；不能換回舊版。這台電腦還有其他份 FileAtlas（例如免安裝版）時會列出來，不會更動它們；從未執行過的免安裝版找不到
- **升級過程**：會先結束執行中的 FileAtlas（包含 MCP 連線），中途取消或失敗時還原舊版，設定與資料保留，資料庫自動升級，服務原本在執行就會再啟動
- **移除**：「設定 → 應用程式 → 已安裝的應用程式 → FileAtlas」。安靜移除 `unins000.exe /VERYSILENT` 會保留資料，加上 `/DELETEDATA` 才刪除
- **移除時不處理**：Claude Desktop 等程式的 MCP 設定、放在其他位置的資料庫（`database_url`）、被掃描資料夾裡的 `.fileatlasdelete`。曾把服務開放給其他電腦並允許防火牆時，以系統管理員執行 `netsh advfirewall firewall delete rule name=all program="%LOCALAPPDATA%\Programs\FileAtlas\fileatlasw.exe"`（命令提示字元；`fileatlas.exe` 也允許過的話再執行一次）
- **建置安裝程式**：需要 Inno Setup 6：`uv run python src/scripts/build_exe.py --out <輸出資料夾> --installer`

## Windows 免安裝版

取得 `fileatlas-<版本>-windows-x64.zip`，把裡面 `fileatlas` 資料夾的內容放到只有你能修改的位置，建議 `%LOCALAPPDATA%\Programs\FileAtlas-portable`（以下都以它為例）。

不要直接放在 `C:\`、`D:\` 底下新建的資料夾（例如 `C:\Apps`）：Windows 預設讓這台電腦的所有帳號修改那裡的檔案，其他人可以換掉程式，或讀取索引與 `mask_secret`。一定要放在那裡時，在 PowerShell 收緊整個上層資料夾的權限（裡面有其他人要用的東西時不要這樣做）：

```powershell
icacls C:\Apps /inheritance:r /grant:r "${env:USERDOMAIN}\${env:USERNAME}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"
```

資料夾內容：

| 檔案 | 用途 |
|------|------|
| `fileatlas.exe` | 主控台版：所有 CLI 指令，以及給 Claude Desktop 的 `mcp` |
| `fileatlasw.exe` | 無視窗版：給 `service install` 建立的排程，以及安裝版開始功能表的「FileAtlas 設定」使用 |
| `portable` | 有這個檔案就是攜帶模式：設定檔為同資料夾的 `fileatlas.yaml`，DB、`mask_secret`、日誌放在 `data\`（D34）。刪掉它則改用使用者設定與資料目錄 |
| `fileatlas.example.yaml` | 設定範例 |
| `LICENSE`、`THIRD-PARTY-LICENSES.txt` | FileAtlas 與第三方軟體的授權 |
| `_internal\` | 程式庫，不要更動 |

**取得 zip**：從 [GitHub Releases](https://github.com/HoDZadkiel/FileAtlas/releases) 下載。要自行建置時，在 Windows 上執行 `uv run python src/scripts/build_exe.py --out <輸出資料夾>`（macOS 打包版相同，在 Mac 上執行）。打包要用 `src/scripts/build_exe.py` 的 `PYTHON` 指定的 Python 以上，較舊時會中止：先 `uv self update`，再 `uv python install <版本>`；完成後會檢查打包檔沒有這台電腦的路徑與帳號名稱。

**解除封鎖**：執行檔沒有程式碼簽章，Windows 會標記為「從網際網路下載」。在 PowerShell 執行一次：

```powershell
Get-ChildItem "$env:LOCALAPPDATA\Programs\FileAtlas-portable" -Recurse | Unblock-File
```

只在 SmartScreen 畫面選「其他資訊 → 仍要執行」不夠：命令列可以用，但其他檔案仍帶著標記，設定視窗（`fileatlas app`）無法開啟，會提示要執行的指令。公司電腦若有應用程式控制原則（AppLocker、WDAC）擋下，需要由管理者放行。

**第一次設定**：

```powershell
cd "$env:LOCALAPPDATA\Programs\FileAtlas-portable"
copy fileatlas.example.yaml fileatlas.yaml     # 編輯 targets
.\fileatlas.exe db migrate
.\fileatlas.exe scan <target>
.\fileatlas.exe apikey create --name claude-desktop --targets <target> --display masked
.\fileatlas.exe service install               # 登入時自動啟動 serve：http://127.0.0.1:8765
```

**Claude Desktop（MCP，stdio）**：

```json
{
  "mcpServers": {
    "fileatlas": {
      "command": "C:\\Users\\<你>\\AppData\\Local\\Programs\\FileAtlas-portable\\fileatlas.exe",
      "args": ["mcp"],
      "env": { "FILEATLAS_API_KEY": "fa_..." }
    }
  }
}
```

在 Claude Desktop 開啟「設定」→「開發人員」→「編輯設定」，用文字編輯器打開 `claude_desktop_config.json`。檔案是空的就貼上整段；已經有 `mcpServers` 時，只加入 `fileatlas` 那一段。存檔後完全結束 Claude Desktop（包含系統匣圖示），再重新開啟。

**Claude Code**（存進 Claude Code 的使用者設定，所有專案都能用）：

```powershell
claude mcp add fileatlas -e "FILEATLAS_API_KEY=PASTE_KEY_HERE" -s user -- "$env:LOCALAPPDATA/Programs/FileAtlas-portable/fileatlas.exe" mcp
```

照原樣執行，再完全結束 Claude Code，把使用者資料夾裡 `.claude.json` 的 `PASTE_KEY_HERE` 換成 key 並存檔（key 不要寫在指令裡，會留在歷史紀錄）。重新開啟 Claude Code，輸入 `/mcp` 確認 `fileatlas` 已連線。以 `claude -p` 非互動執行時，要用的工具得先允許，例如 `--allowedTools "mcp__fileatlas__fileatlas_query"`（只允許查詢）。不再使用時執行 `claude mcp remove fileatlas -s user`。

以上路徑是免安裝版的例子；用安裝程式安裝時，從設定 App 的「使用教學」複製已填好實際路徑的設定。

**Codex CLI**：在 `~/.codex/config.toml` 加上（路徑用 `/`）。API key 從環境變數帶入，不寫進設定檔：

```toml
[mcp_servers.fileatlas]
command = "C:/Users/<你>/AppData/Local/Programs/FileAtlas-portable/fileatlas.exe"
args = ["mcp"]
env_vars = ["FILEATLAS_API_KEY"]
# default_tools_approval_mode = "approve"   # 用 codex exec 時需要，見下方
```

啟動 Codex 前，先在同一個終端機把環境變數 `FILEATLAS_API_KEY` 設成 `apikey create` 顯示的明文。用輸入的方式，key 才不會留在歷史紀錄：PowerShell 執行 `$env:FILEATLAS_API_KEY = Read-Host`，Linux、macOS 的 bash 執行 `read -rs FILEATLAS_API_KEY; export FILEATLAS_API_KEY`，再貼上 key 按 Enter。

以 `codex exec` 非互動執行時沒有人能回答確認，不加最後一行，agent 會看不到任何 FileAtlas 工具。加上後呼叫工具不再逐次詢問；FileAtlas 的變更仍要你在確認視窗或 CLI 核准，或自行匯出執行，不受影響。

**agy CLI**：

```powershell
agy mcp add --env "FILEATLAS_API_KEY=PASTE_KEY_HERE" fileatlas "$env:LOCALAPPDATA/Programs/FileAtlas-portable/fileatlas.exe" mcp
```

照原樣執行，再把使用者資料夾裡 `.gemini/config/mcp_config.json` 的 `PASTE_KEY_HERE` 換成 key 並存檔。

agy 以 `-p` 非互動執行時會自動拒絕 MCP 工具；要用的工具得先允許，例如在 `--settings` 的 JSON 檔寫 `{"permissions":{"allow":["mcp(fileatlas/fileatlas_query)"]}}`。

攜帶模式下不需要 `FILEATLAS_CONFIG`：設定檔就在 exe 旁邊。

**升級**：設定 App 可以檢查更新並開啟下載頁，但不會自動更換免安裝版。先 `.\fileatlas.exe service uninstall`（或結束常駐行程），並從右下角圖示選「結束 FileAtlas 設定」，用新版覆蓋 `fileatlas.exe`、`fileatlasw.exe` 與 `_internal\`（`fileatlas.yaml` 與 `data\` 保留），執行 `.\fileatlas.exe db migrate`，再 `service install`。

**移除**：先執行 `.\fileatlas.exe service uninstall` 再刪除資料夾；直接刪資料夾會留下指向不存在程式的排程工作。

**限制**：以 entry point 安裝的第三方 extractor plugin 在免安裝版中不會載入（只有內建 extractor）。

## Linux 免安裝版

不用 Docker、也不想裝 Python 時使用。需要 x64、glibc 2.28 以上（Debian 10、Ubuntu 20.04、RHEL 8 之後；`ldd --version` 可查），不支援 Alpine 與 ARM。

取得 `fileatlas-<版本>-linux-x64.tar.gz`，解壓到固定的位置，例如 `~/apps`。內容與 Windows 版相同，但只有一個執行檔 `fileatlas`；有 `portable` 標記，設定與 `data/` 都在這個資料夾。

```bash
mkdir -p ~/apps && tar -xzf fileatlas-<版本>-linux-x64.tar.gz -C ~/apps
cd ~/apps/fileatlas
cp fileatlas.example.yaml fileatlas.yaml       # 編輯 targets
./fileatlas db migrate
./fileatlas scan <target>
./fileatlas apikey create --name my-agent --targets <target> --display masked
./fileatlas service install                    # systemd 使用者服務：http://127.0.0.1:8765
loginctl enable-linger                         # 選用：登出後仍繼續執行
```

- **接上 agent**：與 Windows 相同，`command` 改為 `fileatlas` 的完整路徑
- **設定 App**：`./fileatlas app` 會用預設瀏覽器開啟；沒有桌面環境時，依終端機顯示的網址在本機開啟
- **升級**：`./fileatlas service uninstall`，用新版覆蓋 `fileatlas` 與 `_internal/`（保留 `fileatlas.yaml` 與 `data/`），執行 `./fileatlas db migrate`，再 `service install`
- **移除**：先 `./fileatlas service uninstall`，再刪除資料夾
- **自行建置**：需要 Docker，Windows 上在 WSL 執行：`bash src/scripts/build_linux.sh <輸出資料夾>`

## macOS 版

macOS 一律原生執行（D32：Docker 看不到 iCloud 佔位檔等 macOS metadata）。兩種裝法：

- 從原始碼安裝（Intel 與 Apple Silicon 都可以）：切換到原始碼資料夾，執行 `uv tool install --python 3.12 ".[app]"`，之後用 `fileatlas service install` 常駐。
- 打包版（只有 Apple Silicon）：取得 `fileatlas-<版本>-macos-arm64.tar.gz`，解壓到例如 `~/Apps/fileatlas`。內容與 Windows 版相同，但只有一個執行檔 `fileatlas`（launchd 本來就沒有視窗，不需要無視窗版）；有 `portable` 標記，設定與 `data/` 都在這個資料夾。

**放行未簽章的程式**：執行檔沒有程式碼簽章與 Apple 公證（D36），Gatekeeper 會擋下並顯示「無法打開」。解壓後在終端機執行一次：

```bash
xattr -dr com.apple.quarantine ~/Apps/fileatlas
```

或第一次被擋下後到「系統設定 → 隱私權與安全性」，在下方按「強制打開」（`_internal/` 裡的每個程式庫可能都要按一次，所以建議用 `xattr`）。

**第一次設定**：

```bash
cd ~/Apps/fileatlas
cp fileatlas.example.yaml fileatlas.yaml       # 編輯 targets
./fileatlas db migrate
./fileatlas scan <target>
./fileatlas apikey create --name claude-desktop --targets <target> --display masked
./fileatlas service install                    # 登入時自動啟動 serve：http://127.0.0.1:8765
```

Claude Desktop、Claude Code 的設定與 Windows 相同，程式路徑改為 `/Users/<你>/Apps/fileatlas/fileatlas`。

**檔案存取權限（TCC）**：macOS 會擋下程式讀取「桌面」「文件」「下載項目」、iCloud Drive、外接與網路磁碟，即使檔案權限允許。被擋下時掃描不會中止，那些目錄會記成 `permission` 錯誤（`fileatlas runs show <id>` 看得到）。

| 執行方式 | 要授權的對象 |
|----------|--------------|
| 在終端機執行（`./fileatlas scan`） | 終端機 App（Terminal、iTerm 等） |
| `service install` 後由 launchd 執行 | `fileatlas` 執行檔本身（打包版）；`uv tool install` 則是它使用的 Python 執行檔（`fileatlas service install` 印出的「指令」第一段） |

到「系統設定 → 隱私權與安全性 → 完整磁碟取用權限」按「＋」加入上表的對象（在檔案選擇視窗按 ⌘⇧G 可輸入路徑），然後重新啟動服務（`service uninstall` 再 `install`）。只需要部分資料夾時，也可以改在「檔案與資料夾」授權，但 launchd 啟動的程式通常不會跳出詢問視窗，所以建議用完整磁碟取用權限。

未簽章程式的授權綁定在執行檔的雜湊上：**升級打包版或 Python 之後要重新授權**（先在清單中移除舊的再加入）。

**iCloud Drive**：只存在雲端的檔案（`SF_DATALESS`）只記 metadata、標為佔位檔，不讀內容、不觸發下載（D7）。APFS 預設不分大小寫，掃描時會實測並記錄（D34）。

**升級**：`./fileatlas service uninstall`，用新版覆蓋 `fileatlas` 與 `_internal/`（保留 `fileatlas.yaml` 與 `data/`），再 `xattr -dr com.apple.quarantine`、`./fileatlas db migrate`、重新授權、`service install`。

> 以上 macOS 的部分只在 GitHub 的 macOS 機器上自動測試過（建置、冒煙測試、launchd 啟動）；TCC 授權與 iCloud 佔位檔尚未在實機驗證。

## 設定 App

在這台電腦上用視窗管理掃描資料夾、服務、API key 與 agent 紀錄（D43），不必記 CLI 參數：

```powershell
uv run fileatlas app                  # Windows／macOS：開設定視窗，並在系統匣（選單列）放圖示
uv run fileatlas app --browser        # 改用預設瀏覽器開啟（Linux 一律如此）
```

- **資料夾**（D45）：加入、修改、停用要掃描的資料夾，設定排程、AI 的權限上限、是否用假名，以及搬移改名的自動核准（開啟時會再確認一次）。寫入的就是設定檔 `fileatlas.yaml`：只改到動過的值，註解與其他設定保留，改之前的內容存成 `fileatlas.yaml.bak`
  - **進階設定**（預設收合，D53）：不要掃描的項目、只掃描哪些檔案、層數、另外的敏感檔；定期全量掃描；內文搜尋、文字摘要、SHA-256；變更歷史與移除檔案的保留天數；自動標籤；可以被取代的檔案、移除數量與大量刪除的限制；網路磁碟與相容性。開啟文字摘要、減少敏感檔、縮短保留天數或放寬保護時會再確認一次
  - **立即掃描**：做一次增量掃描，由服務執行；服務沒有執行時先排隊，啟動後才開始。要立即做全量掃描，仍用 CLI 的 `scan --full`
  - 名稱與位置建立後不能改（索引以它們辨識檔案）：要換位置，加入新的、停用舊的。停用後不再掃描、AI 查不到，已核准但還沒執行的 Plan 也不會執行；索引保留，可以重新啟用。資料夾改指向別處時會停止掃描與執行 Plan；確認是自己改的，就停用再啟用該資料夾
  - 不接受系統資料夾、FileAtlas 自己的資料夾、和其他資料夾重疊的位置；整顆磁碟、使用者資料夾、網路位置要再確認一次
  - 設定檔有錯誤、是唯讀，或 `targets` 由環境變數提供時，只能看、不能改
  - 設定檔有不認得的欄位（例如把 `database_url` 寫成 `database`）時，會列出欄位名稱；這些欄位會略過並使用預設值。執行 CLI 指令時也會提示
- **服務**：常駐＝登入時自動啟動並一直執行（同 `fileatlas service install`；Windows 用工作排程器，不是 Windows 服務，重新開機後要登入才會啟動；App 負責啟用、停用與看狀態）；臨時＝由 App 啟動 `serve --run-mode ephemeral`，閒置 `ephemeral_idle_minutes` 分鐘後自行結束。兩者只能擇一；埠上已有其他 FileAtlas 在執行時不能開啟常駐。兩個開關都關閉時，以網址連線或由 agent 自己啟動（stdio）的 MCP 都不能查詢。關閉「臨時」時服務會正常結束（跑完目前的步驟、釋放 worker 租約），可以馬上再啟動；啟動失敗會顯示原因。結束 App 不會停止服務：常駐照常執行，臨時閒置後自己結束。啟動、結束與在 App 以外的變化會自動更新在畫面上。臨時服務也把日誌寫進 `logs/fileatlas.log`。埠被無法確認的程式占用時會顯示警告並拒絕修改設定，可以直接換埠。「連線資訊」可以直接複製 MCP 端點；開放區域網路時，另外列出其他電腦要用的網址
- **API key**：建立（明文只顯示一次）、修改 rename／remove／顯示、重新產生（設定不變，舊的立即失效）、停用與啟用、撤銷（無法恢復）；資料夾上限比 key 嚴格時，清單會列出實際權限；你核准過的 Plan 不受停用或撤銷影響（自動核准、還沒執行的會改成等你核准）；目錄白名單以樹狀勾選（讀索引，未掃描的資料夾不會出現）。key 可存取哪些 target、可否觸發掃描在建立後不能改，要改請撤銷後重建
- **永久移除的確認**：把 key 設成永久移除時會再問一次，按「確定允許永久刪除」才會儲存，避免誤選；CLI 的 `--remove permanent` 是明確輸入的，不另外詢問
- **agent 紀錄**：預設只列出 agent 的呼叫（REST 與 MCP），來源改成「全部」可看到網頁、CLI 等；依時間、key、動作、結果、來源篩選，匯出 CSV（視窗會先問存檔位置；UTF-8 含 BOM，Excel 可直接開；以 `=`、`+`、`-`、`@` 開頭的內容前面會加 `'`，避免被 Excel 當成公式）
- **設定**：切換介面語言（繁體中文、簡體中文、英文、日文；沒選過時依作業系統），修改服務使用的埠（設定檔的 `port`，預設 8765）。新的埠被其他程式使用時不會儲存；儲存後常駐或臨時服務會自動重新啟動。以網址連線的 agent 要改用新的網址，stdio（`fileatlas mcp`）不受影響。指令的 `--port` 優先於設定檔
  - **登入時自動啟動**：和「服務」頁的「常駐」是同一個開關；Windows 登入後右下角也會有圖示
  - **服務與紀錄**（D53）：臨時服務閒置時間、agent 紀錄保留天數、網頁登入（登出、鎖定、HTTPS）、日誌與效能。儲存後服務會重新啟動；縮短保留天數會再確認一次
  - **從其他電腦連線**（D48）：預設只有這台電腦能連線。打開開關並確認後，同一個區域網路的電腦可以用 MCP 網址與 API key 連線，其他功能（REST、網頁、`/metrics`）仍只限這台電腦；步驟見下面「從區域網路的其他電腦連線」
- **使用教學**：第一次設定的五個步驟與目前進度，以及 Claude Desktop、Claude Code、Codex、agy、opencode 的連線設定；程式位置會自動填好，可直接複製。也說明如何用另一個 Windows 帳號擋住 agent 直接存取資料夾。剛建立 key 的畫面也有同一份設定，並已帶入 key。連線方式預設用網址，也可以改成由 agent 啟動（stdio）；Claude Desktop 只能用後者。Claude Code 與 Codex 另有一份選用的 skill，加入後 agent 遇到檔案問題時會先想到 FileAtlas
- **關於**：FileAtlas 的簡介、目前版本、作者與授權，並可開啟 GitHub 專案頁。回報問題時請附上這裡的版本
- **不能在 App 做的事**：核准 Plan（在另外跳出的確認視窗或 CLI）、purge、立即全量掃描、看檔案內容；永久移除（`max_remove: permanent`、`allow_permanent_remove`）與畫面上沒有的設定只能改設定檔
- **改設定檔後不用重新啟動服務**：執行中的 worker 在下一次檢查（預設 10 秒）與每次執行 Plan 前套用新的 `targets`，在 App 改或自己編輯都一樣；檔案有錯誤時沿用先前的設定並記在日誌。資料庫、網頁登入、日誌等其他設定仍要重新啟動。掃描進行中，權限上限、顯示模式與停用也會在下次檢查時生效；排除與敏感檔規則立即對查詢生效，索引則從下一次掃描開始套用
- 安全：App 自己的管理頁只聽 `127.0.0.1` 的隨機埠，網址帶一次性 token，第一次開啟後就失效；用瀏覽器開啟時只有那一個分頁能用，要換分頁請重新執行 `fileatlas app`。Linux 開啟瀏覽器時，會在家目錄暫時建立只有你能讀的 `fileatlas-*` 資料夾，一分鐘後刪除；agent 的 REST／MCP 與網頁 `/ui` 都不能呼叫它。在 App 做的每個變更都記在 agent 紀錄（來源「設定 App」）
- 視窗與系統匣需要 `app` extra：`uv sync --extra app`（免安裝版已內建）。沒有安裝時自動改用瀏覽器。Windows 的視窗用系統內建的 WebView2；關閉視窗只是隱藏，要結束請在系統匣圖示選「結束 FileAtlas 設定」。Windows 上已經開著時再開一次，會叫出原本的視窗

## 從區域網路的其他電腦連線

連線沒有加密，同一個網路裡的人可能攔截到 API key 與檔案清單：只在家裡或辦公室等信任的網路使用，不要在公共 Wi-Fi 開放，也不要在路由器把這個埠轉送到網際網路。

1. 在執行 FileAtlas 的電腦開啟設定 App 的「設定」→ 打開「從其他電腦連線」的開關，確認後服務會重新啟動。沒有設定 App 時，在設定檔加上 `lan_access: true` 再重新啟動服務
2. Windows 詢問是否允許網路存取時，只勾選「私人網路」。沒有出現或按了取消時，到「Windows 安全性 → 防火牆與網路保護 → 允許應用程式通過防火牆」允許 `fileatlasw.exe`（臨時服務是 `fileatlas.exe`）
3. 在「使用教學」的「agent 在哪台電腦」選區域網路的網址，把產生的設定貼到另一台電腦。建議替那台電腦另外建立一把 API key，不用時可以單獨停用
4. 這台電腦的位址改變時（例如路由器重新分配），網址也要更新；可以在路由器設定固定位址

不再需要時，在同一個地方關閉開關。`serve --host` 是另一種用法：不限制來源與路徑，請自行用防火牆與 TLS 保護。

## 唯讀網頁

給人看的瀏覽介面，隨 api 提供在 `/ui`。

「瀏覽」頁右上角可以切換成**容量圖**：方塊越大代表越占空間，檔案依副檔名分成圖片、影片與音訊、文件、壓縮檔與安裝檔、程式碼與資料、其他，各用一種顏色；點資料夾會往下一層，下方清單有相同的數字。容量是最近一次掃描的檔案大小加總，不含排除的項目，可能和磁碟實際用量不同。

最簡單的開法：在右下角的 FileAtlas 圖示按右鍵選「開啟網頁」，或在設定 App 的「服務」頁按「開啟網頁」，瀏覽器會自動登入，不用建立帳號。在網頁登出後，也用同樣的方式再登入；`local` 沒有密碼，不能從登入頁登入。連結只能用一次、一分鐘內有效；登入的是內建帳號 `local`，不想使用時執行 `fileatlas user disable local`。

要直接輸入網址，或讓不同的人看到不同範圍時，先建立帳號：

```powershell
uv run fileatlas user add alice                   # 互動輸入密碼；--targets a,b 限定 target，--display masked 只看假名
uv run fileatlas user list
uv run fileatlas user passwd alice                # 重設密碼（會登出所有 session）；另有 disable / enable / unlock
```

登入後可以瀏覽目錄、搜尋、看檔案詳情、重複檔、變更歷史、統計與掃描狀態、Plan；網頁只能看，不能提出或核准 Plan，也不提供檔案內容、預覽或下載。網頁帳號不能呼叫 REST／MCP，API key 也不能登入網頁。對外開放時請放在 HTTPS 反向代理後面，並設定 `web.secure_cookie: true`。

## 部署 profile 與讀寫分離

設定檔頂層的 `profile`（`nas`／`linux-docker`／`macos`／`windows-portable`）提供預設值；target 的 `exec_root` 讓 Executor 走另一個可寫掛載；回收桶、快照、`@eaDir`、`._*`、`Thumbs.db`、`~$*`，以及開發工具產生的 `.git`、`node_modules`、`.venv`、`__pycache__` 等預設排除（`builtin_exclude: false` 可關閉；升級後第一次掃描會從索引移除它們，數量超過刪除比例時用 `runs approve` 放行，磁碟上的檔案不受影響）；大小寫未設定時於掃描時實測。`fileatlas targets list` 會列出生效值與來源。SQLite 資料庫不能放在網路磁碟上（會拒絕啟動）。

管理 NAS 共享時的掛載方式（唯讀／可寫兩個帳號、`soft` 等掛載參數、隔離區可見性、`min_idle_minutes`）與實機驗收清單，見 [nas-mount.md](nas-mount.md)。

## Docker

見 `deploy/`（`Dockerfile`、`docker-compose.yml`、`fileatlas.docker.yaml`）。Docker 映像不另外發行，請用 `deploy/Dockerfile` 自行建置（amd64／arm64 主機皆可）。被管理目錄一律唯讀掛載給掃描使用；使用 organize / full 時，另外加上同一個資料夾的可寫掛載並在 target 設定 `exec_root`，Executor 只會經由它寫入（D33）。可用 `PUID`／`PGID` 指定容器以哪個主機使用者的身分執行。已在 Linux（Docker 29）實測：映像建置、compose 啟動、migrate、worker 從佇列接手 `trigger_scan`、REST / masked / metrics。

在容器中匯出腳本時，用 `--root` 換成主機上的實際路徑，例如 `fileatlas plan export 1 --format sh --root /srv/nas/photos`（Windows 主機用 `--format ps1 --root D:\photos`）；不加 `--root` 的話，腳本使用容器內路徑（如 `/targets/photos`）。

## 開發

用 `uv` 管理相依。專案放在 Nextcloud / OneDrive 等同步目錄內時，**虛擬環境必須放在外面**：

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\fileatlas"   # Linux: export UV_PROJECT_ENVIRONMENT=~/.venvs/fileatlas
uv sync --python 3.12          # 要用 PostgreSQL 再加 --extra pg
uv run pytest                  # PG 測試需設定 FILEATLAS_TEST_PG_URL，否則略過
```

**CI**（`.github/workflows/ci.yml`）：GitHub Actions 目前停用，push 不會跑任何檢查；推送前請在本機跑 pytest，改了前端還要跑下面的 lint、型別檢查、測試與建置。恢復後（`gh workflow enable`）每次 push 會在 Windows、Linux、macOS（Python 3.12、3.13）跑全部測試，Linux 另外連 PostgreSQL 16 跑一次；另有前端 `web` job（lint、型別檢查、Vitest、建置後比對產物）與瀏覽器 `e2e` job（Playwright＋Chromium）。

**發行**：在 Windows 執行，Linux 版經 WSL 的 Docker 建置；需要 `gh`（已登入）、`uv` 與 Inno Setup 6。版本號在 `src/fileatlas/__init__.py`，發行說明是 `docs/release-notes-<版本>.md`，兩者都要先 commit 並 push。

```powershell
python src/scripts/release.py <資料夾>            # 打包、冒煙測試、產生 SHA256SUMS.txt，不上傳
python src/scripts/release.py <資料夾> --upload   # 驗收後執行：上傳同一份檔案，建立草稿 Release
```

資料夾裡已有的打包檔會沿用，不重新打包。驗收後又改了程式時會拒絕上傳，要換新資料夾重做。草稿只有 repo 協作者看得到；在 GitHub 按 Publish release 後才會建立 `v<版本>` 標籤並正式發行。

**網頁前端**（M9，D31）：原始碼在 `src/web/`（Vue 3＋Vite＋TypeScript），建置產物 commit 在 `src/fileatlas/ui/static/`，所以安裝、執行、wheel、Docker 都不需要 Node；只有修改前端時才需要 Node 22 LTS：

```bash
cd src/web
npm ci                 # node_modules 不進 git；專案在 Nextcloud 時請在用戶端「忽略的檔案」加入 node_modules
npm run dev            # 開 http://localhost:5173/ui/，/ui/api 轉給本機的 `fileatlas serve`（預設 127.0.0.1:8765）
npm run lint && npm run typecheck && npm test
npm run build          # 輸出到 src/fileatlas/ui/static/；原始碼與產物放在同一個 commit
```

介面設計依據：[ui-guidelines.md](ui-guidelines.md)（改畫面前先讀）。瀏覽器 E2E：`uv run playwright install chromium` 後 `uv run pytest -m e2e src/tests/e2e`（沒有瀏覽器時自動略過）。
