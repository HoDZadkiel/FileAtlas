## 2026-10-04

### 修改內容（Changes）
- 以 project-init（software 類型）建立骨架：`README.md`、`CLAUDE.md`、`src/`、`tests/`、`docs/images/`、`scripts/`、`examples/`；不用 git、不放 LICENSE
- `README.md` / `CLAUDE.md`：填入專案背景、開發約定、禁止事項、M1~M5 待辦
- 新增 `docs/package-research.html`：各模組可引用套件調研與跨平台相容性對照

### 問題與解法（Problems & Solutions）
- scaffold.py 因資料夾內已有 `.claude/settings.local.json` 拒寫 → 先產生到 scratchpad 再複製進來，未動 `.claude/`
- 新需求：支援 Windows + Linux，macOS 列 roadmap → 調研結論：MIME 改用 puremagic、PDF 用 pypdf（避開 PyMuPDF AGPL）、APScheduler 用 3.x（4.0 仍 alpha）、Windows 雲端佔位檔以 `st_file_attributes` 偵測避免觸發下載

- 使用者決定：整個專案三平台原生可跑、不依賴 Docker；Windows 不抓 owner → 調研免 Docker DB：pgserver 上游已停更（2024-06），pixeltable-pgserver 仍維護但屬內部套件、附帶 PG 版本未查證；建議 SQLite 預設 + PostgreSQL 進階雙後端
- `docs/package-research.html` 新增第五節（免 Docker DB 方案），pywin32 改為不採用
- `README.md` / `CLAUDE.md` 補上支援平台（Windows、Linux 原生；macOS roadmap）

- 架構引導三輪定案（D1~D15）：單一程式可拆分、MCP stdio+HTTP、uv/pipx 安裝、目標在 YAML / key 在 DB、DB 採 SQLite+PG（B）、安全閥 30%、雲端檔只記 metadata、>256MiB 部分 hash、執行緒池 4、歷史 365 天、文字摘要預設關、key 綁 target+角色、stdio 也要 key
- 新增 `docs/architecture.md`（agent 用正式依據）、`docs/architecture.html`（人看，引用 `images/*.svg`）、`docs/architecture.drawio`（3 頁：系統架構手寫 XML；掃描 / 查詢流程由 Mermaid 轉換）、`docs/images/{architecture,scan-flow,query-flow}.svg`（含可編輯 XML）
- README / CLAUDE.md 加上新文件入口；CLAUDE.md 要求實作前必讀 architecture.md
- HTML 預覽面板以 data: 快照開檔，相對路徑圖片不顯示 → 不改成內嵌（會膨脹至 3MB+），用瀏覽器從磁碟開啟即正常

- 新需求：三種操作模式（observe / organize / full）與兩種顯示模式（clear / masked）→ 推翻「MVP 不寫入」原則；改為讀寫分離：Surveyor 只讀，新增唯一可寫的 Executor，所有變更都以 Plan 表達
- 定案 D16~D19：target 設上限、key 在上限內指定；remove 必核准、organize 依 target 設定；移除改為移入 `.fileatlas-quarantine/` 保留 30 天、只能由人 purge；masked 偽裝檔名與資料夾名、保留副檔名，假名用 HMAC(mask_secret, entry_id)
- 我補的預設：核准只能在 CLI、敏感檔不能成為 Plan 對象、不覆寫、不跨磁碟、遇錯即停、`plan undo`、masked 下改名只能用樣板、操作數上限 1000、角色 reader / operator 改成 op_mode / display_mode / can_trigger_scan
- 更新 `docs/architecture.md`（重寫）、`docs/architecture.html`、`docs/architecture.drawio`（第 1 頁加入 Masking / PlanService / Executor；新增第 4 頁變更計畫流程；查詢流程加入 Masking），重新匯出 `docs/images/*.svg`（新增 plan-flow.svg）
- `CLAUDE.md` 禁止事項改為讀寫分離版本；`README.md` 里程碑改為 M1~M6

- M1 實作（使用者同意新增 `config/`、`migrations/`、`deploy/`；`deploy/` 尚未建立，M5 才用）：
  - `pyproject.toml`（hatchling、`fileatlas` 指令、`pg` extra、dev group）；venv 於 `~/.venvs/fileatlas`
  - `src/fileatlas/config.py`、`config/fileatlas.example.yaml`
  - `src/fileatlas/store/{models,db,targets}.py`、`migrations/`（env、`0001_initial_core_schema`）
  - `src/fileatlas/platform/{fs,names}.py`、`src/fileatlas/surveyor/{rules,reconcile,safety,runner,runs}.py`、`src/fileatlas/cli.py`
  - 測試：`tests/unit`（27）、`tests/integration/test_scan.py`（20，SQLite；PG 版需 `FILEATLAS_TEST_PG_URL`）
- 設計調整並寫回 architecture.md：新增 `scan_pending_deletions` 表；Posix walker 改為路徑式（fd-based 列為優化）；互斥改為 run 狀態 + 24h 逾時；M1 兩後端共用一份 SQLAlchemy 實作；空根目錄一律 failed；資料夾 mtime 變動不記歷史
- `CLAUDE.md`：修正過時描述（資料庫、D1~D19、目錄清單）
- 問題：`load_settings` 合併 model_config 時重複參數 → 改用 dict 合併；PowerShell `-replace '\\'` 被工具誤判為刪除系統路徑 → 改用 `.Replace()`

- M2 實作：
  - 依賴：xxhash、puremagic、charset-normalizer、pillow、pypdf、olefile；設定新增 extract_workers / extract_batch 與 target 的 hash_sha256、partial_hash_*、text_snippet*
  - migration `0002`：`features` 表、`entries.extract_sig`
  - `src/fileatlas/extractors/`：base（介面、白名單欄位）、reader（BoundedReader）、pipeline（單檔執行）、registry（內建 + entry point、簽章）、plugins（mime / hashing / text / image / pdf / office）
  - `platform/fs.py`：`open_readonly`（Windows CreateFileW + FILE_SHARE_DELETE；Linux O_NOATIME / O_NOFOLLOW）
  - `surveyor/moves.py`：移動配對純邏輯；`runner.py`：執行緒池擷取、敏感檔清除特徵、雲端檔不讀、移動併入舊 entry；`runs.py` approve 改依前綴刪除
  - 測試：unit 新增 test_extractors（20）、test_moves（9）；integration 新增 test_extract_and_moves（13）；共 89 通過
- 問題與解法：
  - moves 資料夾投票把沒有 hash 的檔案算進分母 → 整個資料夾搬移認不出（unit test 抓到）→ 改為不計入
  - inode 單獨不足以判定搬移（ext4 會重用 inode）→ 要求 hash 相同或 size+mtime 相同
  - 效能：每次開檔重建 ctypes 綁定（2.2ms/檔）→ functools.cache；每新增一筆就 flush → 改每目錄一次；新檔省略 features DELETE。5000 檔：首次 ~10s（puremagic 0.3ms/檔為主，受 GIL 限制）、無變動重掃 0.57s、搬移 50 檔 0.9s
  - 省略 DELETE 引入「開檔失敗後殘留舊 features → 下次撞主鍵」風險 → 開檔失敗時一併清除並加回歸測試
  - 突變檢查：關閉移動偵測後 4 個相關測試皆失敗，確認測試有效
  - Windows `write_text` 會把 \n 轉成 \r\n → 測試改用 write_bytes
- 已驗證 M1 的 DB（0001）可升級到 0002 並補擷取；資料夾改名經 CLI 實測沿用原 id

- M3 實作：
  - 依賴：fastapi、uvicorn、fastmcp 3.4.7（`>=3,<4`）
  - migration `0003`：`api_keys`、`audit_log`
  - `src/fileatlas/services/`：errors、auth（key 發行 / 驗證、生效模式 min/max）、masking（HMAC 假名、特徵白名單、mask_secret 自動產生）、shaping（cursor、token 預估、時間格式）、atlas（AtlasService：8 查詢 + trigger_scan、統一 audit）、factory
  - `src/fileatlas/api/app.py`（REST）、`src/fileatlas/mcp/server.py`（FastMCP，stdio 讀 env、HTTP 讀 Bearer）
  - CLI：`apikey create/list/revoke`、`api`、`mcp --transport stdio|http`
  - 測試：test_service（17）、test_interfaces（7）、test_services_unit（8）；共 121 通過
- 驗證：
  - masked 洩漏測試：呼叫所有 tool，確認回傳中不含任何真實檔名、資料夾名、標題、作者或根目錄路徑。突變（關閉特徵過濾）後立刻抓到 3 個外洩字串
  - 端對端：真實子行程的 MCP stdio（clear / masked）、MCP HTTP（有 key / 無 key）、REST（有 key / 無 key）都正常，audit_log 的 interface / caller / status 正確
- 問題與解法：
  - `invoke` 原本把所有 TypeError 當成參數錯誤，會掩蓋內部 bug → 改用 `inspect.signature().bind()` 只檢查呼叫參數
  - PG 的 boolean 不能 cast 成 bigint → 改 cast 成 Integer（PG 尚未實測）
  - 根目錄 mtime 一直是 0（顯示 1970）→ 掃描時以 os.stat 更新
  - 端對端腳本以 `uv run` 啟動伺服器，`terminate()` 只結束 uv，留下 fileatlas.exe 佔用檔案 → 確認是本次測試啟動的行程後手動結束；之後的腳本要結束整個行程樹

- M4 實作：
  - migration `0004`：`plans`、`plan_ops`
  - `services/plans.py`：PlanOpIn、名稱驗證（三平台合法）、樣板（白名單欄位）、PlanBuilder（模擬命名空間、上下層規則、前置條件）、propose / plan_view / own_plan
  - `services/plan_admin.py`：get / check_preconditions / approve / reject（僅 CLI）
  - `executor/export.py`：ps1（.NET API、UTF-8 BOM）與 sh（GNU / BSD stat）腳本
  - AtlasService 新增 propose_plan / get_plan / list_plans；MCP 與 REST 對應；CLI `plan list/show/approve/reject/export`
  - 測試：test_plans（29）、test_interfaces 新增 2；共 151 通過
- 我補上的規則（已寫回 architecture.md）：observe 用 suggested 狀態；路徑指執行前狀態；一個項目一個操作、上下層不可同時操作；只能看自己 key 的 Plan；腳本只比對大小與 mtime
- 驗證：
  - 在 Windows 實際執行匯出的 ps1：搬移、樣板改名、移入隔離區都正確；檔名 `it's $(calc) \`x\`.txt` 未被當成指令；來源被改動時於該步停止，後續操作未發生；執行後重新掃描，搬移被認出並沿用原 id
  - sh 版以 Git for Windows 的 sh 實際執行通過（MSYS 不等於真正的 Linux，Linux / macOS 仍未實測）
  - 端對端：真實 MCP stdio 提出 Plan → CLI list / show / export；observe Plan 拒絕核准
- 問題與解法：
  - 上下層衝突的錯誤沒有指出第幾個操作 → 改為記錄 seq 並在訊息中列出
  - 測試本身兩個錯誤（選錯檔案、預期訊息寫錯）已修正
  - `list_plans` 描述過短被「描述長度」測試擋下 → 補充用途說明

- M5 實作：
  - 依賴：apscheduler 3.11.3（`<4`）、prometheus-client
  - migration `0005`：`quarantine_items`；設定新增 target `quarantine_days`
  - `executor/fsops.py`（唯一寫入模組：不覆寫、不跨裝置、purge 僅限隔離區）、`executor/paths.py`（真實路徑、`is_within` 防 symlink / junction 逃脫）、`executor/runner.py`（Executor：條件更新取鎖、Validator 比對實況、逐步 commit、直接改寫索引、undo）、`executor/quarantine.py`（list / restore / purge）
  - `surveyor/runner.py`：可接手 queued run；Plan executing 時掃描記為 skipped；`delete_subtrees` 支援 quarantined
  - `worker.py`（cron 入佇列、tick 依序處理）、`metrics.py`（DB collector + 事件計數）、`web.py`（REST / `/mcp` / `/healthz` / `/metrics` 共用一埠）
  - CLI：`serve`、`plan execute/undo`、`quarantine list/restore/purge`
  - `deploy/`：Dockerfile（非 root、uv 安裝）、Dockerfile.dockerignore、docker-compose.yml（PG、worker 唯讀掛載、web 不掛載）、stack.yml（secrets）、fileatlas.docker.yaml
  - 測試：test_executor（13）、test_worker（8）；共 171 通過
- 設計調整（已寫回 architecture.md / html / drawio）：Executor 直接改寫索引取代局部 reconcile；undo 不刪 mkdir 的資料夾；serve 單一埠
- 驗證：
  - Windows junction 逃脫測試；突變（關閉 `_check_inside`）後檔案真的被搬出根目錄、測試失敗，確認防護有效
  - 執行後立刻重掃 → 0 新增 / 刪除 / 搬移，確認直接改寫的索引與實況一致
  - 真實 `serve` 行程：MCP HTTP trigger_scan → worker 掃描；propose_plan（auto_approve）→ worker 執行 → get_plan succeeded；/metrics 數字正確
- 問題與解法：
  - `is_within` 比對時 `\\?\` 前綴未去除 → 合法路徑被判為逃脫（防護方向正確：拒絕而非放行）→ 加 `_plain()`
  - 端對端腳本以 `stderr=PIPE` 啟動 serve 卻不讀，APScheduler 每秒 INFO 塞滿管道 → serve 卡住；改寫入檔案，並把 apscheduler log 調為 WARNING
  - Windows 的 `fileatlas.exe` 是啟動器，底下還有兩層 python；結束時一律用 `taskkill /T`（本次兩次清理皆確認 0 殘留）
  - `uv run` 在 serve 執行中會想重裝套件而失敗 → 改用 venv 的 python 直接執行
- 未完成：
  - Linux 實測：WSL 的 Ubuntu 缺 `python3.14-venv`（需 sudo apt），或需下載 uv 官方安裝腳本；兩者皆需使用者同意，已暫停並清除建到一半的 venv
  - Docker / Swarm 只做靜態檢查，未建置執行

### 待辦事項（TODO）
- 使用者檢查 M5；決定 Linux 測試環境的準備方式
- PostgreSQL、Linux、macOS、Docker 仍未實測
- 已完成：使用者檢查 M4
- organize / full 已核准的 Plan 要等 M5 Executor 執行
- 已完成：使用者檢查 M3
- `trigger_scan` 目前只排入佇列，M5 Scheduler 才會消化
- entry_tags 與依標籤搜尋延後
- 已完成：使用者檢查 M2
- 優化：被搬移的檔案仍會在當輪被重讀與 hash（配對在擷取之後）→ 可先以 inode 預配對略過擷取
- 優化：首次掃描受 puremagic 純 Python 成本限制，若大量檔案太慢可考慮 python-magic（需 libmagic）作為選用加速
- OLE 舊格式（doc / xls / ppt）擷取沒有樣本測試（olefile 無法產生測試檔）
- 已完成：使用者檢查 M1
- 本機沒有 Docker / PostgreSQL，PG 路徑尚未實測（測試已參數化，設定 `FILEATLAS_TEST_PG_URL` 即可跑）
- Linux 尚未實測（程式已分平台處理，需在 Linux 跑一次測試）
- 已知限制：兩個 worker 同時掃同一 target 有競態（目前部署只有一個 worker）；needs_recheck 複查目前只比 size / mtime，M2 加入 hash 後更準
- M2：Extractor plugin、hash、移動偵測
- architecture.md 中由我補上的預設（run 狀態 skipped、`runs reject`、YAML 移除目標只停用、`serve` 不自動 migrate、`platform/` 模組）待使用者確認
- 設計草案尚未存成 `docs/design.md`
- M1 需新增 `config/`、`deploy/`、`migrations/` 頂層目錄（需使用者同意）

## 2026-10-19

### 修改內容（Changes）
- 新增 `.gitignore`（排除快取、`.env`、本機 DB / 設定、`.claude/settings.local.json`、`DEVLOG.md`）
- 新增 `LICENSE`（Apache-2.0）；`pyproject.toml` 加 `license = "Apache-2.0"`
- `README.md`：版控改為 git + GitHub、補授權欄與授權段、資料夾結構補 `config/`、`migrations/`、`deploy/`、移除 DEVLOG 連結、Nextcloud 說明泛化
- `CLAUDE.md`：版控政策改為使用 git（私人 GitHub repo），禁止 force push
- `git init -b main` 並建立初始 commit

### 問題與解法（Problems & Solutions）
- safe-push 掃描回報 3 項 ❌，逐行檢查皆為誤報（`${VAR}` 佔位、`<密碼>` 範例、`$HOME\.venvs` 路徑）
- `gh api /licenses/...` 被 Git Bash 改寫成路徑 → 去掉開頭斜線

### 待辦事項（TODO）
- 已建立私人 repo https://github.com/HoDZadkiel/FileAtlas 並 push main（115f02f）

## 2026-10-20

### 修改內容（Changes）
- `git pull --ff-only`：本機 main 從 115f02f 更新到 62f5bb9（M6a、M7、M8、CI）
- 文件與程式碼比對後修正：
  - `docs/architecture.md`：更新日期；D10 標為尚未實作；D29 補 export 與 user；§3.1 CLI 清單補 api/mcp/execute/recover/oplog/index；Validator 補 hash 與 replace 例外；日誌改為純文字；§3.4／§6.2 移除不存在的 Repository 類別；§4 補 `scan_runs.mode`、`deferred`、`content_changed`、`heartbeat_at`、`plan_ops.replace_*`／`running`、`quarantine_items.hash`／`reason`；§5 補 interface `cli`/`web`、plans REST 端點、移除過時的 M5 說明；oplog 的 `--since` 改為 `--limit`；§7 改成實際目錄結構與概念部件對照
  - `docs/architecture.html`：同步上述修正
  - `docs/architecture.drawio`：儲存層與查詢流程的 Repository、adapter、JSON log 標籤改為實況；重新匯出 `docs/images/*.svg`
  - `README.md`：技術棧補 SQLite；「快速開始」現況由 M5 改為 M8；補 `runs reject`
  - `docs/package-research.html`：ES 改為不採用、pgvector／sqlite-vec 改為 M6c、`database_url` 鍵名、dev 相依移除 testcontainers

### 問題與解法（Problems & Solutions）
- draw.io CLI 新版頁碼從 1 起算（`-p 0` 會失敗）
- query-flow 節點的 `mermaidBaseValue` 屬性也含舊文字，需一併替換

### 待辦事項（TODO）
- D10 歷史保留期限（365 天）未實作，需決定要實作或從設計移除
- JSON 日誌未實作（文件已改為純文字）
- 架構圖「全文／向量索引（M6）」仍為虛線，全文索引其實已實作

## 2026-10-21

### 修改內容（Changes）
- 實作 D10 變更歷史保留：`TargetConfig.history_days`（預設 365，0 = 永久）
- 新增 `src/fileatlas/store/history.py`：`prune_history`（分批刪除、逐批 commit）、`count_prunable`
- `worker.py`：啟動後第一次 tick 與之後每 24 小時依各 target 清除過期歷史；新增 metric `fileatlas_history_pruned_total{target}`
- CLI 新增 `fileatlas history prune [target] [--dry-run]`，寫入 audit_log（`history.prune`）
- 新增 `tests/integration/test_history_retention.py`（SQLite + PG）
- 同步 `docs/architecture.md`／`.html`、`README.md`、`config/fileatlas.example.yaml`
- `DEVLOG.md` 改為納入版控：從 `.gitignore` 移除，`CLAUDE.md` 的版控規則同步修改；併入使用者本機既有的 2026-10-04～10-20 紀錄
- JSON 日誌：新增 `src/fileatlas/logs.py`（標準庫 `logging` + `JsonFormatter`，不加相依）；設定 `log.format`（text／json，預設 text）與 `log.level`（預設 INFO），可用 `FILEATLAS_LOG__FORMAT`／`FILEATLAS_LOG__LEVEL`
- `serve`／`api`／`mcp` 都套用日誌設定；JSON 模式下 uvicorn 與 FastMCP 的日誌改交給 root（同一格式、同一層級），access log 拆出 client／method／path／status，`extra`（target、run_id、plan_id、pruned）成為欄位
- `serve` 執行期訊息（targets 同步、DB 未就緒、worker metrics 埠）由 `typer.echo` 改為 logging，JSON 模式下 stderr 每行都是 JSON
- 新增 `tests/unit/test_logs.py`、`tests/integration/test_json_logs.py`（啟動真實 serve 行程，檢查每行都是 JSON）
- 同步 `docs/architecture.md`／`.html`（html 新增「橫切關注點」表）、`docs/package-research.html`（structlog 改為不採用）、`README.md`、`config/fileatlas.example.yaml`
- 不覆寫的原子 rename（`executor/fsops.py`）：Linux `renameat2(RENAME_NOREPLACE)`、macOS `renamex_np(RENAME_EXCL)`；不支援時檔案用 link + unlink，資料夾才退回先檢查再 rename；新增 `tests/unit/test_fsops.py`
- 單一 worker 租約：`worker_lease` 表（migration 0010）、`surveyor/lease.py`；啟動取得、每 30 秒續約、停止時釋放，心跳 2 分鐘內有別的 worker 就拒絕啟動；`serve` 把 SIGTERM 當成 Ctrl+C 處理以釋放租約
- 搬移預配對：增量掃描時 inode、大小、mtime、副檔名都相同的新檔案沿用既有 hash 與 features，不重讀（migration 0011 加 `ix_entries_target_inode`）；300 個 4 MiB 檔案搬移後重掃 2.9 秒 → 1.2 秒（本機快取），NAS 上省下全部讀取
- worker 立即喚醒：tick 改在獨立執行緒循環，自己排入掃描時喚醒；PG 上排入掃描或核准 Plan 時 `NOTIFY fileatlas_work`，worker 以獨立連線 LISTEN（`store/notify.py`）
- POSIX 超長路徑（> PATH_MAX）：`list_dir`、`open_readonly` 改為逐層 openat、以目錄 fd 操作；新增 `tests/integration/test_long_paths.py`
- 架構圖：全文／向量索引改為實線並標示 M6a 已實作、M6c 暫緩（drawio、SVG 內嵌 XML、文字與備援 PNG）；README 現況更新
- 舊版 Office（OLE）測試：`tests/doc_samples.py` 新增最小 CFB v3 產生器（Big5 SummaryInformation），測 doc／xls／ppt／無副檔名

### 問題與解法（Problems & Solutions）
- 不需 migration：保留天數以 YAML 為準（與移除門檻相同），worker 直接讀設定
- 本機 PG 測試需 `uv sync --extra pg`，否則缺 psycopg
- uvicorn 預設自帶純文字 handler、FastMCP 的 logger 不往上傳且自訂層級 → JSON 模式清掉其 handler、層級設 NOTSET、改為 propagate；uvicorn 傳 `log_config=None`
- uvicorn 的 access 紀錄附帶含 ANSI 色碼的 `color_message` → 排除
- Windows 把 stderr 導向檔案時用系統編碼（cp950 等）→ JSON 模式把 stderr 改成 UTF-8（以 PYTHONIOENCODING=cp950 驗證）
- 突變檢查：拿掉 serve 的 uvicorn 參數後整合測試立即抓到純文字行
- libmagic 選用加速：實測 3,000 個檔頭，單執行緒 1.94 ms vs puremagic 0.54 ms，4 執行緒都約 0.52 ms → 沒有加速又會讓不同部署的 MIME 不一致，不做，記入 `docs/package-research.html`
- `entry_history` 依月分割：保留天數依 target 各自設定，分區無法整個丟棄 → 不做，記入 `architecture.md`
- 預配對的檔案若被移動配對併入來源，features 直接留在舊列；併入別筆或沒併入（硬連結）時才從來源複製
- 長路徑的邊界情況：資料夾本身未超過上限、但子項完整路徑超過 → `DirEntry.stat()` 失敗，改為遇到時才開目錄 fd 重試
- 背景啟動的行程會忽略 SIGINT，驗證租約釋放改用 SIGTERM；uvicorn 結束時會再送出 SIGTERM，所以要先註冊自己的 handler
- 沒有 draw.io CLI（GitHub 下載被擋）→ 直接改 drawio 與 SVG 的對應節點，備援 PNG 用 Playwright + Chromium 重新渲染
- 容器把暫存目錄權限改回，導致本機 PostgreSQL 中途關閉（測試出現 190 個連線錯誤）→ 重啟後全部通過

### 待辦事項（TODO）
- 已完成：10-20 待辦的「D10 歷史保留期限」（PR HoDZadkiel/FileAtlas#10）
- 已完成：使用者檢查 D10 並合併（PR HoDZadkiel/FileAtlas#10）
- 已完成：10-20 待辦的「JSON 日誌未實作」
- 已完成：使用者檢查 JSON 日誌並合併（PR HoDZadkiel/FileAtlas#11）
- 使用者檢查本批補強（rename、worker 租約、預配對、LISTEN/NOTIFY、長路徑、文件與 OLE 測試）
- Executor 仍不支援 POSIX 超長路徑（操作會以錯誤停止）
- `_apply_move` 每筆搬移約 6 ms（多個 SQL 語句），大量搬移時是主要成本，可再批次化
- 本機 pull 前先把未追蹤的 `DEVLOG.md` 移開，否則 git 會拒絕覆寫

### 修改內容（Changes）— 本機同步
- 本機 `main` 從 `115f02f` fast-forward 到 `origin/main` `0a516d6`（落後 40 個 commit）
- 原本未 commit 的修改與未追蹤檔案存在 `git stash`：`local-before-sync-2026-10-21`

### 問題與解法（Problems & Solutions）
- 先逐行比對本機獨有的內容，確認都是 GitHub 版已改寫的舊寫法，才 stash 並更新

### 待辦事項（TODO）
- 確認不需要後執行 `git stash drop` 清掉備份
- 本機尚未建立 FileAtlas 的 venv，更新後沒有跑測試

### 修改內容（Changes）— 程式碼與文件一致性檢查
- `docs/architecture.md`、`docs/architecture.html`：修正與程式不符的描述——D6（根目錄不存在／為空是 `failed`，不是 `suspicious`）、D8（部分 hash 的大檔不算 SHA-256）、D11（摘要預設 200 字元、`text_snippet_chars` 最多 2000）、D22（內文上限是 65,536 字元而非 64 KiB）、D26／§10.1（中斷復原在每次 tick 處理心跳逾 10 分鐘的 Plan，不只啟動時）、§3.2 ResponseShaper（cursor 種類、token 估算公式）、§6.2（無權限 target 回 404，不是 403）
- `src/fileatlas/store/models.py`：註解補上 `content_changed` 錯誤類型與 `web` interface

### 問題與解法（Problems & Solutions）
- 逐項比對 CLI 指令、MCP tools、REST 端點、metrics、設定預設值、schema 欄位、常數（租約、心跳、埠號），其餘皆一致

### 待辦事項（TODO）
- `examples/` 目錄不存在（README、CLAUDE.md、architecture §7 都列出；只有 `make_sample_tree.py` 會產生 `examples/sample-tree/`）
- drawio 圖未檢查（這次修正不涉及圖的內容）
- 本機仍無 FileAtlas venv，這次只改文件與註解，未跑測試（models.py 已做語法檢查）

## 2026-10-23

### 修改內容（Changes）
- `tests/integration/test_plans.py`：新增 `_run_ps1`，以主控台輸出字碼頁（`GetConsoleOutputCP`，沒有主控台時用 OEM 字碼頁）解碼 PowerShell 輸出；兩個執行 ps1 的測試改用它

### 問題與解法（Problems & Solutions）
- `test_powershell_script_stops_when_source_changed` 在繁中 Windows（cp950）失敗：輸出被導向時 PowerShell 5.1 以 cp950 編碼，測試卻以 UTF-8 解碼，「已變更」變亂碼；腳本行為本身正確
- 修在測試端而非腳本：互動執行時主控台以 Unicode API 輸出，中文本來就正常；在腳本設定 `[Console]::OutputEncoding` 會在腳本結束後仍改掉使用者主控台的字碼頁

### 待辦事項（TODO）
- 無
