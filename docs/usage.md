# FileAtlas 使用手冊

README 只放最短路徑；本檔收錄完整的指令與設定說明。設計依據見 [architecture.md](architecture.md)。

## 目錄

- [掃描與索引](#掃描與索引)
- [API key、REST 與 MCP](#api-keyrest-與-mcp)
- [標籤與全文搜尋](#標籤與全文搜尋)
- [變更計畫（Plan）](#變更計畫plan)
- [隔離區](#隔離區)
- [常駐服務](#常駐服務)
- [Windows 免安裝版](#windows-免安裝版)
- [macOS 版](#macos-版)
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
uv run fileatlas apikey list
uv run fileatlas apikey revoke claude-desktop
uv run fileatlas api                          # REST，預設 http://127.0.0.1:8765（Authorization: Bearer <key>）
uv run fileatlas mcp --transport http         # MCP over HTTP，預設 http://127.0.0.1:8766/mcp
```

**MCP 接入（Claude Desktop / Claude Code，stdio）**：以 `uv tool install` 安裝後，`fileatlas` 會在 PATH 上：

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

MCP tools：`list_targets`、`get_tree`、`search_files`、`get_file_info`、`find_duplicates`、`get_changes`、`get_stats`、`get_scan_status`、`trigger_scan`、`propose_plan`、`get_plan`、`list_plans`。所有呼叫都會寫入 `audit_log`。

## 標籤與全文搜尋

在 target 設定 `tag_rules`（依副檔名、mime 或路徑產生標籤）與 `content_index: true`（擷取 txt／md／PDF／docx／xlsx／pptx 的內文）後，agent 可用 `search_files` 的 `tag`、`text` 參數搜尋。內文只存在索引中，任何 API／MCP 都不會回傳內文；masked 模式不能依內文搜尋，也只看得到依副檔名或 mime 產生的標籤。改了 `tag_rules` 想立即套用，執行 `fileatlas index rebuild`。

## 變更計畫（Plan）

agent 提出、由你決定：

```powershell
uv run fileatlas plan list --status suggested      # observe 模式的建議
uv run fileatlas plan show <id>                    # 以真實路徑檢視，並與目前索引比對
uv run fileatlas plan export <id> --format ps1     # 匯出腳本，檢查後自行執行（Linux / macOS 用 --format sh；--root 可替換根目錄）
uv run fileatlas plan approve <id>                 # organize / full 模式：核准後由 worker 的 Executor 執行（移除量大時要輸入 REMOVE <數量>）
uv run fileatlas plan execute <id>                 # 不等 worker，立即執行已核准的 Plan
uv run fileatlas plan undo <id> [--op <序號>]      # 逆序還原（mkdir 建立的資料夾會保留）；--op 只還原單一步
uv run fileatlas plan recover [<id>]               # 執行中斷而卡住的 Plan：判斷中斷那一步是否完成、解除鎖定並重新掃描
uv run fileatlas plan reject <id> --reason "..."
uv run fileatlas oplog [--target t] [--plan id]    # 依時間列出 Executor 執行過的每一步（含失敗與已還原）
```

安全機制：Executor 動檔案前會重算 hash，與提出 Plan 時不同就不執行；目的地已有檔案時預設不覆寫，只有操作帶 `replace` 且舊檔符合 target 的 `replaceable` 規則（或內容相同且 `replace_identical: true`）才會取代，舊檔一樣先移入隔離區、可 undo；每份 Plan 的移除量有上限（`max_remove_per_plan`）；核准、還原、purge 等人工操作都寫入 `audit_log`。

## 隔離區

`remove` 只會搬進 `<root>/<quarantine_dir>/<plan_id>/`（`quarantine_dir` 預設 `.fileatlas-quarantine`，必須在同一個共享內），到期也不會自動刪除。隔離區對其他能存取共享的人是看得到的，見 [nas-mount.md](nas-mount.md#隔離區看得到嗎)：

```powershell
uv run fileatlas quarantine list
uv run fileatlas quarantine restore <id>          # 搬回原路徑並重新掃描
uv run fileatlas quarantine purge --expired       # 真正刪除：FileAtlas 唯一會刪檔的動作，無法復原；須輸入項目數，刪除前比對 hash
```

## 常駐服務

```powershell
uv run fileatlas serve                            # worker + REST + MCP，同一個埠：http://127.0.0.1:8765
                                                  #   REST: /   唯讀網頁: /ui   MCP: /mcp   健康檢查: /healthz   Prometheus: /metrics
uv run fileatlas serve --only worker              # 拆分部署：只跑排程 / 掃描 / Executor（metrics 在 :9108）
uv run fileatlas serve --only api,mcp             # 拆分部署：只跑 HTTP（可多個）
```

日誌寫到 stderr，預設是純文字；要交給 Loki、ELK 等收集時，在 YAML 設定 `log.format: json`（或環境變數 `FILEATLAS_LOG__FORMAT=json`），每行一筆 JSON，含 `ts`、`level`、`logger`、`msg`，以及 `target`、`run_id`、HTTP 的 `method`／`path`／`status` 等欄位。

worker 依 YAML 中各 target 的 `cron` 排程增量掃描、`full_cron`（選用）排程全量掃描（重讀所有檔案內容，抓出 mtime 沒變的內容變更；手動執行用 `fileatlas scan <target> --full`），並處理 `trigger_scan` 排入的掃描與已核准的 Plan。agent 可用 `trigger_scan(full=true)` 請求全量，但只是排程：worker 依各 target 的 `full_policy`（`min_interval_hours`、`window`）決定立即執行、延後到允許時段，或改做增量。同一個資料庫只能有一個 worker：第二個 worker 啟動時會被拒絕（以資料庫中的租約判斷；前一個 worker 異常結束時，約 2 分鐘後才能接手）。

**登入時自動啟動（`fileatlas service`）**：以目前使用者身分執行，不需要系統管理員。

```powershell
fileatlas service install            # 建立並立即啟動；--port 改埠、--no-start 只建立不啟動；重複執行會覆蓋
fileatlas service status             # 狀態；沒有安裝時結束代碼為 3
fileatlas service uninstall          # 停止並移除
```

- Windows：建立工作排程器的工作「FileAtlas」，登入時啟動、不限執行時間、改用電池也不停止、失敗時每分鐘重試（最多 3 次）。執行的是無視窗版（免安裝版的 `fileatlasw.exe`，或 `pythonw.exe -m fileatlas`），所以不會跳出主控台視窗；日誌寫到資料目錄的 `logs/fileatlas.log`（超過 10 MB 時舊的改名為 `.log.1`）。
- Linux：建立 systemd 使用者服務 `~/.config/systemd/user/fileatlas.service`（`Restart=on-failure`）；日誌用 `journalctl --user -u fileatlas.service`。要在登出後繼續執行，請執行一次 `loginctl enable-linger`。
- macOS：建立 LaunchAgent `~/Library/LaunchAgents/com.github.hodzadkiel.fileatlas.plist`，登入時啟動，異常結束時重啟（至少間隔 10 秒）；日誌寫到資料目錄的 `logs/fileatlas.log`。`--no-start` 只寫入檔案，下次登入才載入。launchd 不讀 `~/.zshrc` 等 shell 設定檔，機密要用 `launchctl setenv FILEATLAS_DB__PASSWORD …` 設定（重新開機後要再設一次）；掃描受保護的資料夾要先授權，見 [macOS 版](#macos-版)。
- 設定檔以絕對路徑寫進排程（`--config` 或 `FILEATLAS_CONFIG` 指定的，否則為預設位置），改了設定檔位置要重新 install。機密（例如 `FILEATLAS_DATABASE_URL`）要設成**使用者層級**的環境變數，常駐的行程才讀得到。

## Windows 免安裝版

從 GitHub Releases 下載 `fileatlas-<版本>-windows-x64.zip`（私人 repo，需要有權限的帳號），解壓到任何資料夾，例如 `C:\Apps\fileatlas`。資料夾內容：

| 檔案 | 用途 |
|------|------|
| `fileatlas.exe` | 主控台版：所有 CLI 指令，以及給 Claude Desktop 的 `mcp` |
| `fileatlasw.exe` | 無視窗版：只給 `service install` 建立的排程使用 |
| `portable` | 有這個檔案就是攜帶模式：設定檔為同資料夾的 `fileatlas.yaml`，DB、`mask_secret`、日誌放在 `data\`（D34）。刪掉它則改用使用者設定與資料目錄 |
| `fileatlas.example.yaml` | 設定範例 |
| `_internal\` | 程式庫，不要更動 |

**解除封鎖**：執行檔沒有程式碼簽章，Windows 會標記為「從網際網路下載」。在 PowerShell 執行一次：

```powershell
Get-ChildItem C:\Apps\fileatlas -Recurse | Unblock-File
```

或在第一次執行時的 SmartScreen 畫面選「其他資訊 → 仍要執行」。公司電腦若有應用程式控制原則（AppLocker、WDAC）擋下，需要由管理者放行。

**第一次設定**：

```powershell
cd C:\Apps\fileatlas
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
      "command": "C:\\Apps\\fileatlas\\fileatlas.exe",
      "args": ["mcp"],
      "env": { "FILEATLAS_API_KEY": "fa_..." }
    }
  }
}
```

攜帶模式下不需要 `FILEATLAS_CONFIG`：設定檔就在 exe 旁邊。

**升級**：先 `.\fileatlas.exe service uninstall`（或結束常駐行程），用新版覆蓋 `fileatlas.exe`、`fileatlasw.exe` 與 `_internal\`（`fileatlas.yaml` 與 `data\` 保留），執行 `.\fileatlas.exe db migrate`，再 `service install`。

**限制**：以 entry point 安裝的第三方 extractor plugin 在免安裝版中不會載入（只有內建 extractor）。

## macOS 版

macOS 一律原生執行（D32：Docker 看不到 iCloud 佔位檔等 macOS metadata）。兩種裝法：

- `uv tool install`（Intel 與 Apple Silicon 都可以）：之後用 `fileatlas service install` 常駐。
- 打包版（只有 Apple Silicon）：從 GitHub Releases 下載 `fileatlas-<版本>-macos-arm64.tar.gz`，解壓到例如 `~/Apps/fileatlas`。內容與 Windows 版相同，但只有一個執行檔 `fileatlas`（launchd 本來就沒有視窗，不需要無視窗版）；有 `portable` 標記，設定與 `data/` 都在這個資料夾。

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

Claude Desktop 的設定與 Windows 相同，`command` 改為 `/Users/<你>/Apps/fileatlas/fileatlas`。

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

## 唯讀網頁

給人看的瀏覽介面，隨 api 提供在 `/ui`：

```powershell
uv run fileatlas user add alice                   # 互動輸入密碼；--targets a,b 限定 target，--display masked 只看假名
uv run fileatlas user list
uv run fileatlas user passwd alice                # 重設密碼（會登出所有 session）；另有 disable / enable / unlock
```

登入後可以瀏覽目錄、搜尋、看檔案詳情、重複檔、變更歷史、統計與掃描狀態、Plan；網頁只能看，不能提出或核准 Plan，也不提供檔案內容、預覽或下載。網頁帳號不能呼叫 REST／MCP，API key 也不能登入網頁。對外開放時請放在 HTTPS 反向代理後面，並設定 `web.secure_cookie: true`。

## 部署 profile 與讀寫分離

設定檔頂層的 `profile`（`nas`／`linux-docker`／`macos`／`windows-portable`）提供預設值；target 的 `exec_root` 讓 Executor 走另一個可寫掛載；回收桶、快照、`@eaDir`、`._*`、`Thumbs.db`、`~$*` 等預設排除（`builtin_exclude: false` 可關閉）；大小寫未設定時於掃描時實測。`fileatlas targets list` 會列出生效值與來源。SQLite 資料庫不能放在網路磁碟上（會拒絕啟動）。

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

**CI**（`.github/workflows/ci.yml`）：每次 push 都在 Windows、Linux、macOS（Python 3.12、3.13）跑全部測試，Linux 另外連 PostgreSQL 16 跑一次；另有前端 `web` job（lint、型別檢查、Vitest、建置後比對產物）與瀏覽器 `e2e` job（Playwright＋Chromium）。

**網頁前端**（M9，D31）：原始碼在 `src/web/`（Vue 3＋Vite＋TypeScript），建置產物 commit 在 `src/fileatlas/ui/static/`，所以安裝、執行、wheel、Docker 都不需要 Node；只有修改前端時才需要 Node 22 LTS：

```bash
cd src/web
npm ci                 # node_modules 不進 git；專案在 Nextcloud 時請在用戶端「忽略的檔案」加入 node_modules
npm run dev            # 開 http://localhost:5173/ui/，/ui/api 轉給本機的 `fileatlas serve`（預設 127.0.0.1:8765）
npm run lint && npm run typecheck && npm test
npm run build          # 輸出到 src/fileatlas/ui/static/；原始碼與產物放在同一個 commit
```

介面設計依據：[ui-guidelines.md](ui-guidelines.md)（改畫面前先讀）。瀏覽器 E2E：`uv run playwright install chromium` 後 `uv run pytest -m e2e src/tests/e2e`（沒有瀏覽器時自動略過）。
