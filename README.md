# FileAtlas

> 目錄測繪與索引系統：定時掃描指定資料夾，把目錄結構與檔案特徵存入資料庫，讓 AI agent 只透過查詢索引理解與管理檔案

## 專案性質

| 項目 | 內容 |
|------|------|
| 類型 | `software`（純軟體） |
| 技術棧 | Python 3.12+ / FastAPI / FastMCP / SQLite（預設）+ PostgreSQL 16（進階）(SQLAlchemy 2 + Alembic) / APScheduler；預設部署方式依用途而定（NAS、Linux：Docker compose；Windows：免安裝 exe；macOS：原生），任何用途都能不靠 Docker 原生執行 |
| 支援平台 | Windows、Linux（全部元件皆可原生執行，不依賴 Docker）；macOS 規劃於 M14；NAS（任何品牌，經 SMB）規劃於 M11 |
| 建立日期 | 2026-10-04 |
| 版控 | git，託管於 GitHub |
| 授權 | [Apache-2.0](LICENSE) |

## 資料夾結構

```
FileAtlas/
├── README.md
├── CLAUDE.md
├── LICENSE
├── src/         # 程式碼本體（套件 src/fileatlas/）
├── tests/       # 測試
├── config/      # 設定檔範例（不放機密）
├── migrations/  # Alembic migration
├── deploy/      # Dockerfile、docker compose（選用）
├── docs/        # 設計文件、API 說明
│   └── images/  # 文件用圖
├── scripts/     # 開發輔助腳本（build / release / 資料處理）
└── examples/    # 可執行的使用範例
```

## 快速開始

目前（M8）功能：掃描與增量／全量索引、特徵擷取、搬移偵測、REST / MCP 查詢、規則標籤與全文搜尋（M6a）、變更計畫（observe 匯出腳本；organize / full 經核准由 Executor 執行，可 undo）、Executor 安全強化（M7）、隔離區、常駐 worker 排程、Prometheus metrics、唯讀網頁介面（M8）。LLM 摘要與標籤（M6b）、embedding 語意搜尋（M6c）暫緩（不使用 Elasticsearch，規劃見 `docs/architecture.md` §9）。

**開發環境**：用 `uv` 管理相依。若專案放在 Nextcloud / OneDrive 等同步目錄內，**虛擬環境必須放在外面**：

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\fileatlas"   # Linux: export UV_PROJECT_ENVIRONMENT=~/.venvs/fileatlas
uv sync --python 3.12          # 要用 PostgreSQL 再加 --extra pg
uv run pytest                  # PG 測試需設定 FILEATLAS_TEST_PG_URL，否則略過
```

**測試用假資料**：`uv run python scripts/make_sample_tree.py` 會在 `examples/sample-tree/`（已列入 `.gitignore`）產生假的照片、影音、PDF / Office、重複檔、敏感檔與特殊檔名，可直接當 target 的 root 掃描。同一個 `--seed` 產生的內容完全相同；`--force` 重新產生（只會刪除本腳本產生過的目錄）。

**使用**：

```powershell
copy config\fileatlas.example.yaml <使用者設定目錄>\fileatlas.yaml   # 或以 -c / FILEATLAS_CONFIG 指定
uv run fileatlas db migrate          # 建立 / 升級資料庫（預設為使用者資料目錄下的 SQLite）
uv run fileatlas targets sync        # 把 YAML 的掃描目標同步進資料庫
uv run fileatlas scan <target>       # 立即掃描
uv run fileatlas runs list           # 掃描紀錄
uv run fileatlas runs show <id>      # 錯誤與待核准刪除
uv run fileatlas runs approve <id>   # 核准被安全閥擋下的刪除（只影響索引，不動檔案）
uv run fileatlas runs reject <id>    # 丟棄被安全閥擋下的刪除，索引維持原狀
uv run fileatlas history prune [<target>] [--dry-run]   # 清除超過 history_days 的變更歷史（worker 每天也會自動執行）
```

PostgreSQL：設定 `FILEATLAS_DATABASE_URL=postgresql+psycopg://user:pass@host/db`（機密只放環境變數）。

**API key 與服務**：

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

**標籤與全文搜尋**：在 target 設定 `tag_rules`（依副檔名、mime 或路徑產生標籤）與 `content_index: true`（擷取 txt／md／PDF／docx／xlsx／pptx 的內文）後，agent 可用 `search_files` 的 `tag`、`text` 參數搜尋。內文只存在索引中，任何 API／MCP 都不會回傳內文；masked 模式不能依內文搜尋，也只看得到依副檔名或 mime 產生的標籤。改了 `tag_rules` 想立即套用，執行 `fileatlas index rebuild`。

**變更計畫（agent 提出、由你決定）**：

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

**隔離區**（`remove` 只會搬進 `<root>/.fileatlas-quarantine/<plan_id>/`，到期也不會自動刪除）：

```powershell
uv run fileatlas quarantine list
uv run fileatlas quarantine restore <id>          # 搬回原路徑並重新掃描
uv run fileatlas quarantine purge --expired       # 真正刪除：FileAtlas 唯一會刪檔的動作，無法復原；須輸入項目數，刪除前比對 hash
```

**常駐服務**：

```powershell
uv run fileatlas serve                            # worker + REST + MCP，同一個埠：http://127.0.0.1:8765
                                                  #   REST: /   唯讀網頁: /ui   MCP: /mcp   健康檢查: /healthz   Prometheus: /metrics
uv run fileatlas serve --only worker              # 拆分部署：只跑排程 / 掃描 / Executor（metrics 在 :9108）
uv run fileatlas serve --only api,mcp             # 拆分部署：只跑 HTTP（可多個）
```

日誌寫到 stderr，預設是純文字；要交給 Loki、ELK 等收集時，在 YAML 設定 `log.format: json`（或環境變數 `FILEATLAS_LOG__FORMAT=json`），每行一筆 JSON，含 `ts`、`level`、`logger`、`msg`，以及 `target`、`run_id`、HTTP 的 `method`／`path`／`status` 等欄位。

**唯讀網頁**（給人看的瀏覽介面，隨 api 提供在 `/ui`）：

```powershell
uv run fileatlas user add alice                   # 互動輸入密碼；--targets a,b 限定 target，--display masked 只看假名
uv run fileatlas user list
uv run fileatlas user passwd alice                # 重設密碼（會登出所有 session）；另有 disable / enable / unlock
```

登入後可以瀏覽目錄、搜尋、看檔案詳情、重複檔、變更歷史、統計與掃描狀態、Plan；網頁只能看，不能提出或核准 Plan，也不提供檔案內容、預覽或下載。網頁帳號不能呼叫 REST／MCP，API key 也不能登入網頁。對外開放時請放在 HTTPS 反向代理後面，並設定 `web.secure_cookie: true`。

worker 依 YAML 中各 target 的 `cron` 排程增量掃描、`full_cron`（選用）排程全量掃描（重讀所有檔案內容，抓出 mtime 沒變的內容變更；手動執行用 `fileatlas scan <target> --full`），並處理 `trigger_scan` 排入的掃描與已核准的 Plan。agent 可用 `trigger_scan(full=true)` 請求全量，但只是排程：worker 依各 target 的 `full_policy`（`min_interval_hours`、`window`）決定立即執行、延後到允許時段，或改做增量。同一個資料庫只能有一個 worker：第二個 worker 啟動時會被拒絕（以資料庫中的租約判斷；前一個 worker 異常結束時，約 2 分鐘後才能接手）。

**部署 profile 與讀寫分離**（M10）：設定檔頂層的 `profile`（`nas`／`linux-docker`／`macos`／`windows-portable`）提供預設值；target 的 `exec_root` 讓 Executor 走另一個可寫掛載；回收桶、快照、`@eaDir`、`._*`、`Thumbs.db`、`~$*` 等預設排除（`builtin_exclude: false` 可關閉）；大小寫未設定時於掃描時實測。`fileatlas targets list` 會列出生效值與來源。SQLite 資料庫不能放在網路磁碟上（會拒絕啟動）。

**Docker（選用）**：見 `deploy/`（`Dockerfile`、`docker-compose.yml`、`fileatlas.docker.yaml`）。Docker 映像不另外發行，請用 `deploy/Dockerfile` 自行建置（amd64／arm64 主機皆可）。被管理目錄一律唯讀掛載給掃描使用；使用 organize / full 時，另外加上同一個資料夾的可寫掛載並在 target 設定 `exec_root`，Executor 只會經由它寫入（D33）。可用 `PUID`／`PGID` 指定容器以哪個主機使用者的身分執行。已在 Linux（Docker 29）實測：映像建置、compose 啟動、migrate、worker 從佇列接手 `trigger_scan`、REST / masked / metrics。在容器中匯出腳本時，用 `--root` 換成主機上的實際路徑，例如 `fileatlas plan export 1 --format sh --root /srv/nas/photos`（Windows 主機用 `--format ps1 --root D:\photos`）；不加 `--root` 的話，腳本使用容器內路徑（如 `/targets/photos`）。

## 開發約定

- 架構：Surveyor（唯讀掃描）→ Store（SQLite / PostgreSQL）→ Service layer → REST API / MCP server；agent 只碰索引，變更只能提交 Plan，由使用者自行執行（observe）或經核准後由 Executor 執行（organize / full）。詳見 `docs/architecture.md`
- Python 套件名 `fileatlas`，程式碼放 `src/fileatlas/`，設定範例放 `config/`，部署檔放 `deploy/`，migration 放 `migrations/`
- 路徑一律存相對於掃描目標根目錄的相對路徑；時間一律 UTC `timestamptz`
- 依里程碑推進，每完成一個里程碑先停下來讓使用者檢查
- CI（`.github/workflows/ci.yml`）：每次 push 都在 Windows、Linux（Python 3.12、3.13）跑全部測試，Linux 另外連 PostgreSQL 16 跑一次；另有前端 `web` job（lint、型別檢查、Vitest、建置後比對產物）與瀏覽器 `e2e` job（Playwright＋Chromium）；本機要跑 PG 測試請設定 `FILEATLAS_TEST_PG_URL`
- 網頁前端（M9，D31）：原始碼在 `src/web/`（Vue 3＋Vite＋TypeScript），建置產物 commit 在 `src/fileatlas/ui/static/`，所以**安裝、執行、wheel、Docker 都不需要 Node**；只有修改前端時才需要 Node 22 LTS：
  ```bash
  cd src/web
  npm ci                 # node_modules 不進 git；專案在 Nextcloud 時請在用戶端「忽略的檔案」加入 node_modules
  npm run dev            # 開 http://localhost:5173/ui/，/ui/api 轉給本機的 `fileatlas serve`（預設 127.0.0.1:8765）
  npm run lint && npm run typecheck && npm test
  npm run build          # 輸出到 src/fileatlas/ui/static/；原始碼與產物放在同一個 commit
  ```
  介面設計依據：`docs/ui-guidelines.md`（改畫面前先讀，結尾有檢查清單）
  瀏覽器 E2E：`uv run playwright install chromium` 後 `uv run pytest -m e2e tests/e2e`（沒有瀏覽器時自動略過）

## 現況與下一步

**目前階段**：M8 之後的補強完成；M10 完成；M9（網頁前端改用 Vue 3）完成，等待檢查；M11～M14 規劃中；M6b、M6c 暫緩（M6 規劃見 `docs/architecture.md` §9，M7／M8 見 §10，M9 見 §11，M10～M14 見 §12）

- [x] 架構設計定案（見 `docs/architecture.md`；DB 採 SQLite 預設 + PostgreSQL 進階）
- [x] M1：專案骨架、設定檔、DB schema、基本 metadata 掃描與增量判斷、安全閥
- [x] M2：Extractor plugin 架構與 MVP 特徵、變更歷史、移動偵測
- [x] M3：REST API 與 MCP server、Masking（masked 顯示）、分頁與結果摘要化、audit log
- [x] M4：Plan（observe）：propose_plan、核准流程、腳本匯出
- [x] M5：Executor（organize / full）、undo、隔離區；serve、metrics、部署檔（Windows、Linux 原生 + PostgreSQL 16、Docker compose 已實測）
- [x] M6a：標籤（規則產生）、內文擷取、全文搜尋（FTS5／pg_trgm）
- [x] M7：安全強化（目的地取代、中斷復原、移除門檻、hash 驗證、purge 加強、操作紀錄與人工稽核、單步 undo）
- [x] M8：唯讀網頁瀏覽介面（帳密登入，`fileatlas user add` 建帳號，`serve` 的 `/ui`）
- [x] M8 之後的補強：變更歷史保留（D10）、JSON 日誌、不覆寫的原子 rename、單一 worker 租約、搬移的檔案不重讀、PostgreSQL LISTEN/NOTIFY 立即喚醒、POSIX 超長路徑、舊版 Office（OLE）測試
- [x] M9：網頁前端改用 Vue 3 + Vite + TypeScript（功能不變、全新介面設計，安裝與執行不需要 Node）
- [x] M10：部署共通基礎（exec_root 讀寫分離、部署 profile、內建排除、大小寫實測、SQLite 不得放在網路磁碟、CI 加入 macOS）
- [ ] M11：NAS 管理（Docker＋SMB，任何品牌）——規劃中
- [ ] M12：共享儲存上的 Executor 安全——規劃中
- [ ] M13：Windows 免安裝 exe——規劃中
- [ ] M14：macOS 原生——規劃中
- [ ] M6b：LLM 摘要與標籤——暫緩
- [ ] M6c：Embedding 語意搜尋——暫緩

## 相關文件

- `docs/architecture.html` —— 架構與工作流程（給人看，含圖）
- `docs/architecture.md` —— 架構與工作流程（給 agent 讀，設計的正式依據）
- `docs/architecture.drawio` —— 架構圖原始檔（系統架構 / 掃描流程 / 查詢流程 / 變更計畫流程），匯出於 `docs/images/`
- `docs/package-research.html` —— 套件調研與跨平台選型
- `CLAUDE.md` —— 給 AI agent 的專案級指示
- 來源：無

## 授權

本專案以 [Apache License 2.0](LICENSE) 授權。
