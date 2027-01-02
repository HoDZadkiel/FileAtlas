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
- 重跑 PR HoDZadkiel/FileAtlas#13 的 CI（先前被手動取消），5 個 job 全過後以 merge commit 合併（`1437379`）
- 本機 `main` 從 `7bd13dd` 以 `git reset --mixed` 移到 `origin/main`（`1437379`），未改動任何檔案

### 問題與解法（Problems & Solutions）
- 本機 main 指標落後 15 個 commit，但檔案已是最新（推測為 Nextcloud 從另一台機器同步檔案、`.git` 指標未跟上）→ 先確認本機沒有領先的 commit、未追蹤檔都已在 origin/main、被追蹤的檔案沒有差異，才移動指標
- reset 後 3 個 SVG 顯示 M，但經換行轉換後 hash 與索引一致（autocrlf 假性修改）→ `git add` 刷新 stat，沒有任何暫存變更
- 10-21 的 stash `local-before-sync-2026-10-21` 已不存在，`git stash drop` 待辦不需再做；venv `~/.venvs/fileatlas` 已存在

### 待辦事項（TODO）
- 已完成：分支 `claude/upbeat-wright-5szj5f` rebase 並開 PR（見下方）
- 這筆 DEVLOG 紀錄尚未 commit

### 修改內容（Changes）— M10 rebase 與 PR
- `claude/upbeat-wright-5szj5f` 的 4 個 commit（M9 規劃、D32～D36 路線圖、M10 實作、macOS 大小寫改名修正）rebase 到 main `1437379`，推到新分支 `claude/m10-deploy-groundwork`，開 PR HoDZadkiel/FileAtlas#14（原分支未動，未 force push）
- migration `0010_case_source.py` 與 main 的 `0010_worker_lease.py` 撞號 → 改為 `0012_case_source.py`（`down_revision = "0011"`）
- 衝突處理：README 目前階段／里程碑合併兩邊；architecture.md 的 D8／D10／D11 用 main、D9 用分支，D29 與 CLI 清單保留 `history prune`；architecture.svg 用 main 版再套分支的兩處文字；fsops.py 合併 import

### 問題與解法（Problems & Solutions）
- 在 Nextcloud 外的 git worktree（scratchpad）做 rebase，避免大量檔案改動同步到 Nextcloud、也不動工作目錄未 commit 的 DEVLOG
- 既有 venv 是 editable 安裝、指向 Nextcloud 的原始碼 → 另建 `~/.venvs/fileatlas-m10` 給 worktree 跑測試
- worktree 以 `-b` 建立時上游預設為 upbeat-wright → 推送時明確 `--set-upstream origin claude/m10-deploy-groundwork`
- 本機測試 351 通過、1 失敗：`test_powershell_script_stops_when_source_changed` 在 main 上同樣失敗，原因是本機 PowerShell 以 cp950 輸出、測試以 UTF-8 解碼（腳本行為正確），與 M10 無關
- safe-push 的 ❌ 是誤報：§12.8 程式碼簽章成本表的「OV 憑證」

### 待辦事項（TODO）
- 使用者檢查 M10（PR HoDZadkiel/FileAtlas#14），CI 結果待確認（含新加的 macOS）
- 合併後決定是否刪除舊分支 `claude/upbeat-wright-5szj5f`、移除 scratchpad 的 worktree 與 `~/.venvs/fileatlas-m10`
- 本機 PowerShell 測試的編碼問題（cp950 環境下失敗）可另外修正

## 2026-10-24

### 修改內容（Changes）
- PR HoDZadkiel/FileAtlas#14（M10 部署共通基礎）CI 7 個 job 全過，以 merge commit 合併（`b9e5e6b`）
- 本機 `main` 以 `git pull --ff-only` 更新到 `b9e5e6b`
- 建立 Claude Docs 文件「FileAtlas 網頁介面 UI/UX 設計交接」（https://claude.ai/artifact/WZAdYzrC8K4rSFnG1AQkiD）：產品與使用者、硬性限制、頁面地圖、逐頁規格、狀態詞彙、技術條件、參考資料與待確認問題；內容取自 M8 `src/fileatlas/ui/` 與 architecture.md §10.2、§11

### 問題與解法（Problems & Solutions）
- 合併前確認 PR 未改動 `DEVLOG.md`，本機未 commit 的 DEVLOG 不會擋住 fast-forward

### 待辦事項（TODO）
- 已完成：刪除分支 `claude/upbeat-wright-5szj5f`（僅遠端存在）與 `claude/m10-deploy-groundwork`（本機與遠端），移除 scratchpad 的 m10 worktree 與 `~/.venvs/fileatlas-m10`；刪除前以 range-diff 確認 upbeat-wright 的 4 個 commit 都已以 rebase 版本併入 main
- 本機資料庫需執行 migration 升到 `0012`
- 10-23 與本日的 DEVLOG 紀錄尚未 commit
- 交接文件中的使用者分類與使用頻率是推測，待確認；目前沒有任何 UI 設計稿

### 修改內容（Changes）— M9 網頁前端改用 Vue 3（D31）
- 依交接文件「FileAtlas 網頁介面 UI/UX 設計交接」與 architecture.md §11 實作 M9；功能與 M8 相同、`/ui/api/*` 不變
- 新增 `src/web/`：Vue 3.5＋vue-router 5（hash 模式，沿用 M8 網址）＋Vite 8＋TypeScript 5.9；ESLint（`vue/no-v-html`、禁止 innerHTML／eval／new Function）、vue-tsc、Vitest；`package-lock.json` 精確鎖定、`.nvmrc` = 22
- 介面重新設計：側邊欄（品牌、target 切換卡含檔案數／容量／最近掃描、選單、唯讀說明）＋頂列（頁名、masked 標示、唯讀、使用者、登出）；手機寬度為抽屜選單、表格轉卡片列；淺色／深色 token；骨架載入、空狀態、可重試的錯誤狀態
- 各頁：瀏覽（KPI＋占比長條）、檔案詳情（敏感檔／雲端佔位檔／待重新檢查標記、hash 部分標示、特徵分組）、搜尋（主搜尋列＋可展開條件、大小可選單位、masked 停用欄位與排序）、重複檔（總群組與可省空間、完整／部分比對標示）、變更歷史（期間、各類型統計）、統計與掃描（KPI、副檔名長條、最大檔案、掃描紀錄與錯誤）、Plan 列表與內容（依狀態列出可複製的 CLI 指令、remove 警示）
- 狀態詞彙集中在 `utils/labels.ts`，補上 M8 未翻譯的掃描狀態（排隊中、延後、可疑、略過…）與觸發來源
- `src/fileatlas/ui/app.py`：`/ui/assets` 以 StaticFiles 子類別提供，成功回應 `Cache-Control: public, max-age=31536000, immutable`；移除 `/ui/static` 與 M8 的 `app.js`／`app.css`；建置產物（`static/index.html`、`static/assets/*`）commit
- 測試：`test_web_ui.py` 改為檢查 assets、快取標頭、無 inline script、產物無外部網址；新增 Vitest 15 項；新增 `tests/e2e/test_ui_e2e.py`（Playwright，marker `e2e`，沒有瀏覽器時略過）4 項
- `pyproject.toml`：dev 群組加 `playwright`、marker `e2e`；`uv.lock` 更新（playwright、greenlet、pyee）
- CI：新增 `web` job（lint → typecheck → test → build → 比對產物）與 `e2e` job（安裝 Chromium 後跑 tests/e2e）
- `.gitignore` 加 `node_modules/`、`src/web/dist/`；新增 `.gitattributes`（產物 linguist-generated、LF）；`deploy/Dockerfile.dockerignore` 排除 `src/web` 與 `node_modules`
- 文件：README（開發約定、前端開發流程、現況）、CLAUDE.md（技術棧、禁止事項）、architecture.md（M9 已實作、§11.8 實作紀錄）、architecture.html 同步；drawio／SVG 已標示「M9 改 Vue 3」，結構未變不需重繪

### 問題與解法（Problems & Solutions）
- node_modules 不能進 Nextcloud → 依使用者決定在雲端工作區安裝依賴與建置，只把原始碼與產物寫回專案資料夾
- 本機（Linux VM）看到的 git 狀態有大量 CRLF 假性修改、且 VM 內無 GitHub 憑證 → 這次不在 VM 內 commit／push，交給使用者在 Windows 上建立分支與 PR
- 在掛載的子 app 裡用 middleware 判斷 `/assets/` 路徑失敗（內層 mount 會改寫共用的 scope.root_path）→ 改用 StaticFiles 子類別設定快取標頭
- Vite 的 dev server 若用 `base: './'`，API 會打到 `/api` 而非 `/ui/api` → dev 時 base 改為 `/ui/`，建置仍為相對路徑
- E2E 一開始在資料載入前就檢查 DOM（可能誤判 masked 沒有外洩）→ 等骨架畫面消失再檢查，並要求頁面上確實出現假名
- 未登入時探測 `/ui/api/me` 的 401 會被瀏覽器記為 console error → E2E 只排除這一筆
- 驗證：Python 全部測試通過（SQLite）；web lint／typecheck／Vitest 通過；E2E 4 項通過；以 Playwright 截圖檢查淺色／深色、1440／390 寬度、clear／masked／無 target 帳號

### 待辦事項（TODO）
- `.github/workflows/ci.yml` 是受保護檔案，遠端工具無法寫入：新的 `web`／`e2e` job 由使用者手動覆蓋（檔案已附在對話中）
- 使用者檢查 M9：在 Windows 建分支（例如 `claude/m9-vue-ui`）commit 並開 PR，確認 CI 的 `web` 與 `e2e` job（第一次執行）
- 手動驗收：Windows、Linux 以 `uv run fileatlas serve` 原生執行（不裝 Node）開 `/ui`
- Nextcloud 用戶端的「忽略的檔案」加入 `node_modules`（之後在本機改前端時才需要）
- 交接文件的待確認問題仍未決定：使用者分類與頻率、正式 logo 與主色、容量 treemap（屬新功能，列入之後的里程碑）
- PostgreSQL 版的 web 測試這次沒有在本機跑（CI 會跑）

### 修改內容（Changes）— 網頁介面設計準則
- 新增 `docs/ui-guidelines.md`：優先順序、硬性限制（對應 CLAUDE.md 禁止事項與 D30／D31）、版型、設計 token（色彩、7 種語意色調、字級、間距、圓角、陰影、斷點）、元件用法、狀態詞彙、文案與格式、masked、深色／響應式、無障礙、新增畫面檢查清單、準則的修改流程
- `CLAUDE.md` 禁止事項加入「修改網頁介面前必讀 `docs/ui-guidelines.md`」；README 前端開發段落、architecture.md §11.8 加上連結

### 問題與解法（Problems & Solutions）
- 寫準則時實測對比：色調文字 5.4～10.5:1、`--muted` 4.6:1 以上皆符合 AA；`--faint` 只有 2.6:1（淺）／3.8:1（深）→ 準則規定只用於圖示與可省略資訊，並列出目前違反的位置

### 待辦事項（TODO）
- 修正 `--faint` 承載文字的地方（重複檔修改時間、「已顯示全部」、target 卡相對時間與根目錄），或調深 `--faint`；改完要重新建置產物
- 正式 logo 與主色定案後回填 `docs/ui-guidelines.md` §5.1


### 修改內容（Changes）— 補齊新 UI 未顯示的欄位
- 盤點：`/ui/api` 的 11 個唯讀端點（WEB_TOOLS）都已接到 Vue 介面；寫入功能（提出／核准 Plan、觸發掃描、purge）依 D30 不在網頁範圍
- 補上後端已回傳、畫面未顯示的 4 個欄位：
  - `StatsView.vue`：新增「超過 N 天未修改的最大檔案」卡（`stats.stale.largest`）；掃描列表顯示 `notes`（masked 時後端不回傳）與「待確認刪除 N」（`pending_deletions`）；最新一筆 run 為 suspicious 時顯示 `fileatlas runs show／approve／reject` 的 CommandBox
  - `ChangesView.vue`：搬移紀錄顯示判定方式（`method`）
  - `utils/labels.ts`：新增 `MOVE_METHOD`；`docs/ui-guidelines.md` §7 同步
- 重新建置 `src/fileatlas/ui/static/`（index.html＋assets）

### 問題與解法（Problems & Solutions）
- `~/.venvs/fileatlas` 的 editable 安裝指向 worktree `claude/ps1-test-console-encoding`，不能直接測 main → 另建 `~/.venvs/fileatlas-main`（`UV_PROJECT_ENVIRONMENT`），並安裝 Playwright Chromium
- node_modules 不放 Nextcloud → 前端複製到 scratchpad 安裝、lint／typecheck／test／build，產物複製回專案，並以 diff 確認原始碼與產物一致
- 狀態標籤放進 flex column 會被撐滿整欄 → 改為一般區塊排列
- 驗證：Python 全部測試 356 通過、1 失敗（已知的 cp950 PowerShell 測試，與本次無關）；web lint／typecheck／Vitest 15 項通過；E2E 4 項通過；以 demo 資料（含 suspicious run、搬移、2019 年的舊檔）在 1440／390 × 淺色／深色截圖檢查，無水平捲動、無 page error

### 待辦事項（TODO）
- 已完成：E2E 補上 suspicious run 指令區塊與久未修改卡片（見下方）
- 這次的變更與 M9 的未 commit 內容一起，尚未 commit

### 修改內容（Changes）— E2E 補測
- `tests/e2e/test_ui_e2e.py`：fixture 加第二個 target `t2`（一個 mtime 為 2000-01-01 的檔案；第二次掃描刪除 8 / 10 項，觸發安全閥成為 suspicious run）；新增 `Session.use_target()`
- 新增 `test_suspicious_run_guides_to_cli_and_stale_files_are_listed`：沒有 suspicious run 的 target 不出現指令區塊；`t2` 的 show／approve／reject 指令指向同一筆 run、刪除數正確、只有允許的按鈕；久未修改卡片只列舊檔
- 新增 `test_masked_stale_and_suspicious_cards_use_pseudonyms`：masked 帳號在久未修改卡片只看到假名

### 問題與解法（Problems & Solutions）
- 為不影響既有測試（預設 target、`file?id=3`、Plan 來源路徑），suspicious 與舊檔資料放在獨立的 `t2`
- 驗證：E2E 6 項通過；`_cli` 在 cp950 環境的 UnicodeDecodeError 警告是既有問題

### 待辦事項（TODO）
- `uvx ruff`（0.17.2）對既有程式碼報 2 項：`_cli` 的 PLW1510、`_console` 的 RUF100，非本次新增，待確認專案鎖定的 ruff 版本是否也會報

## 2026-10-25

### 修改內容（Changes）
- 建立分支 `claude/m9-vue-ui`，commit `5c30eb1`（M9 Vue 介面＋補齊欄位＋E2E），推到 origin（新分支）

### 問題與解法（Problems & Solutions）
- safe-push 機密掃描的 ❌ 為誤報（文件中的「設計 token」、「改密碼」規則文字），逐行核對後確認無機密

### 待辦事項（TODO）
- 開 PR；`.github/workflows/ci.yml` 的 `web`／`e2e` job 仍待加入
- 本筆 DEVLOG 尚未 commit

## 2026-10-28

### 修改內容（Changes）
- `README.md`：依 project-init 的 readme-style 重寫成 GitHub 風格（badge、架構圖、特色、Mermaid 流程、精簡快速開始、Roadmap、文件表）
- 新增 `docs/usage.md`：承接原 README 的完整指令、MCP 接入、Plan／隔離區／排程／網頁帳號／Docker／profile／開發與 CI 說明（內容搬移，未刪減）

### 問題與解法（Problems & Solutions）
- 原 README 過長且混入 agent 用的開發約定 → 詳細用法移到 `docs/usage.md`，開發約定留在 `CLAUDE.md`

### 待辦事項（TODO）
- 無

## 2026-12-12

### 修改內容（Changes）
- 審核專案進度：分支 `claude/m9-vue-ui`，M9 已 commit（`5c30eb1`），README 重寫與 `docs/usage.md` 已在遠端 `0ef2e77`
- `.github/workflows/ci.yml`：依 `docs/architecture.md` §11.5 補上 `web` job（npm ci → lint → typecheck → Vitest → build → `git diff --exit-code` 比對 `src/fileatlas/ui/static`，含未追蹤檔）與 `e2e` job（Playwright＋Chromium；瀏覽器啟動失敗時測試會 skip，CI 把 skip 視為失敗）；更新檔頭說明
- `docs/usage.md`：CI 平台描述補上 macOS（M10 已加入矩陣）

### 問題與解法（Problems & Solutions）
- 文件（README／usage.md、architecture.md M9「已實作」）宣稱 CI 有 web／e2e job，實際 `ci.yml` 沒有 → 補上 job 而非改文件，與設計一致
- 核對 `docs/usage.md` 與舊 README：內容完整搬移；文件中的 CLI 指令、選項與 12 個 MCP tool 名稱皆與程式一致
- 驗證：Python 全部測試（含 E2E）358 通過、0 失敗（排除已知的 cp950 PowerShell 測試，由 `claude/ps1-test-console-encoding` 處理）；新 CI job 尚未在 GitHub 上實跑

### 待辦事項（TODO）
- push 後確認 `web`、`e2e` job 在 GitHub Actions 通過
- push 時遠端已有 `0ef2e77`（同內容的 README／usage.md），本機 commit 已 rebase 到其上

### 修改內容（Changes）— 待辦清單
- 新增 `todo.md`（給 agent）：從 DEVLOG 各筆待辦挑出仍未完成者，加上 architecture.md §8 的 M11～M14、M6b／M6c 與長期 Roadmap，依分類整理並標來源
- 新增 `scripts/todo_to_html.py`：只用標準庫，把 todo.md 轉成單檔 `todo.html`（給人看；進度條、分類計數、深色模式、CSP 不載入外部資源）；分類內出現無法辨識的行會報錯，不會默默略過
- 新增 `tests/unit/test_todo_to_html.py`（6 項）：進度只算勾選框、來源拆出、HTML／javascript: 連結注入被擋、無外部資源、未知語法報錯、實際 todo.md 可轉換
- 產生 `todo.html`

### 問題與解法（Problems & Solutions）
- push 時遠端已有 `0ef2e77`（README／usage.md 同內容）→ rebase 後只推 CI 與 DEVLOG（`e9afb57`），未 force push
- 驗證：新測試 6 項通過、ruff 通過；瀏覽器開 todo.html 確認排版

### 待辦事項（TODO）
- todo.md、todo.html、轉換工具與測試尚未 commit
- 改 todo.md 後要重跑 `uv run python scripts/todo_to_html.py`

### 修改內容（Changes）— CI 失敗修正
- `tests/unit/test_extractors.py`：「判斷不出內容」的兩個 MIME 測試改用固定位元組 `UNRECOGNISED = bytes(range(1, 65))`，不再用 `os.urandom(64)`；commit `042d2d8` 已推送

### 問題與解法（Problems & Solutions）
- PR #16 的 CI（`e9afb57`）只有 `test (ubuntu-latest, py3.12, SQLite)` 失敗；新加的 `web`、`e2e` job 第一次執行就通過
- 原因：隨機 64 位元組約 0.5% 會被 puremagic 低信心比中（開頭 `{` → `application/json` 信心 0.1），而 `mime.py` 在沒有副檔名時刻意接受低信心結果 → 測試不穩定，程式行為符合設計，所以只改測試
- 既有問題未處理：`uvx ruff` 對 `test_extractors.py` 報未使用的 `io`、`HashExtractor` 與 SIM117（原本就有，CI 不跑 ruff）

### 待辦事項（TODO）
- 確認 `042d2d8` 的 CI 全部通過
- todo 相關檔案與本筆 DEVLOG 仍未 commit

### 修改內容（Changes）— 依 project-init 整理專案結構
- `tests/` → `src/tests/`、`scripts/` → `src/scripts/`（git mv，保留歷史），對齊 project-init `software` 類型「測試與開發腳本在 src/」
- `pyproject.toml`：`testpaths = ["src/tests"]`、`pythonpath = ["src"]`（測試的 `from tests.…` 匯入不用改）
- 路徑修正：`test_config.py`、`test_todo_to_html.py` 的 `parents[3]`；`todo_to_html.py` 的 ROOT；`make_sample_tree.py` 預設輸出改為 `src/examples/sample-tree`
- `.github/workflows/ci.yml`：e2e 路徑改為 `src/tests/e2e`
- `.gitignore`：`src/examples/sample-tree/`、新增 `src/sandbox/`；`deploy/Dockerfile.dockerignore`：排除 `src/tests`、`src/scripts`、`src/examples`、`src/sandbox`（Dockerfile 會 `COPY src`）
- 新增 `src/sandbox/`（不入版控）、`.github/FUNDING.yml`（`ko_fi: hodzadkiel`）
- 文件：CLAUDE.md 資料夾樹改寫並註明 `config/`、`migrations/`、`deploy/` 為本專案額外頂層目錄；README、`docs/usage.md`、`docs/architecture.md`（§7、測試路徑、`bench_scan.py`）、`docs/ui-guidelines.md`、todo.md 的路徑同步；todo.md 勾選 `examples/` 與 CI 首次執行兩項，重新產生 todo.html

### 問題與解法（Problems & Solutions）
- `examples/`：使用者選擇不建空目錄，改在文件說明它是範例資料產生器的輸出位置（`src/examples/`）
- 驗證：`uv build --wheel` 的 wheel 不含 tests／scripts，含 migrations 與 ui/static；DEVLOG 舊條目中的舊路徑保持原樣（只追加）

### 待辦事項（TODO）
- Docker 映像未在本機實際建置驗證 `.dockerignore`（本機無 Docker）
- 結構整理尚未 commit

### 修改內容（Changes）— 試玩環境與 M15 設計
- 新增 `src/scripts/playground.py`：在 `src/sandbox/playground/`（不入版控）建立假資料、設定檔（target `sample`，max_mode full）、SQLite、兩把測試 API key（clear＋full＋可觸發掃描、masked＋observe）、網頁帳號 `demo`（隨機密碼）、`mcp.json`，憑證寫入 `credentials.env`；`--serve` 啟動服務、`--reset` 重建
- `docs/architecture.md`：新增 D37～D43（臨時模式、權限細分、目錄白名單、agent 紀錄、`.fileatlasdelete`、永久移除、本機設定 App）、里程碑 M15（M15a 核心／M15b App）與 §13；`architecture.html` 里程碑表與 M15 重點同步
- `CLAUDE.md`：決策範圍改為 D1~D43；remove 禁止事項註明 M15 將依 D42 放寬、實作前照舊
- README（Roadmap 加 M15、試玩環境）、`docs/usage.md`（試玩環境）、todo.md（M15a／M15b 與待確認事項），重新產生 todo.html

### 問題與解法（Problems & Solutions）
- 使用者決定：設定介面做成本機設定 App（`/ui` 維持唯讀）、永久移除允許但每份 Plan 人工核准、`.fileatlasdelete/<plan_id>/<原路徑>`、測試目錄做成一鍵試玩環境
- `fileatlas.cli` 沒有 `__main__`，`python -m fileatlas.cli` 會靜默不執行 → 改用 `-c "from fileatlas.cli import app; app()"`（同 E2E）
- 實測：playground 從零建立成功；以測試埠啟動 serve，無 key 回 401、clear key 看到 65 個檔案與重複檔、masked key 只看到假名；測試完已停止該行程
- drawio 圖描述目前實作，D41 尚未實作，暫不更新（M15 實作時同步）

### 待辦事項（TODO）
- 使用者確認 M15 設計（§13.4：里程碑順序、改名權限範圍、App 技術選型）後才實作；M9（PR #16）仍待合併
- 本批變更尚未 commit

## 2026-12-13

### 修改內容（Changes）
- 取消 M11（NAS 管理）：使用者決定改由使用者自行把 NAS 共享掛載到個人電腦，權限相對可控
- `docs/architecture.md`：D32 部署矩陣改為「NAS 共享＝使用者自行掛載」、不採用清單加入 Docker CIFS 直連；D33／D34／D35 移除 Docker CIFS 相關敘述；§8 M11 標為已取消、M12 改為「共享儲存的穩健性與 Executor 安全」並併入網路檔案系統穩健性、Samba 測試與掛載指南；§12.1、§12.3、§12.7、§13.4 同步；Roadmap 移除 Python SMB 用戶端與 NAS 原生套件
- `docs/architecture.html`、`README.md`、`CLAUDE.md`、`todo.md`（重產 `todo.html`）同步；`architecture.drawio` 只寫「本機 / NAS / 雲端同步」，不需改
- `nas` profile 程式保留，說明改為「掃描掛載到本機的 NAS 共享時使用」

### 問題與解法（Problems & Solutions）
- `uv run` 在專案內建立了 `.venv`（違反專案規則），已刪除；之後執行前要設定 `UV_PROJECT_ENVIRONMENT` 指向專案外

### 待辦事項（TODO）
- 變更 commit 在 `claude/cancel-m11-nas`（從 M9 分支開出）；PR #16 合併後再把這個分支的基底改成 main
- 上一項已完成：PR #16 已合併（`02b890f`），#17 基底已改為 main，`todo.md` 已勾選

### 修改內容（Changes）— PR #15 合併 main
- `src/tests/integration/test_plans.py`：新增 `_run_ps1`，以主控台輸出字碼頁（`GetConsoleOutputCP`，沒有主控台時用 OEM 字碼頁）解碼 PowerShell 輸出；兩個執行 ps1 的測試改用它（原為 2026-10-23 的 `db653c3`，合併 main 後路徑隨結構整理改到 `src/tests/`）

### 問題與解法（Problems & Solutions）
- 原因：輸出被導向時 PowerShell 5.1 以 cp950 編碼，測試卻以 UTF-8 解碼，「已變更」變亂碼；腳本行為正確，所以修在測試端（在腳本設定 `[Console]::OutputEncoding` 會在結束後改掉使用者主控台的字碼頁）
- 改用合併 main 而非 rebase：rebase 後要 force push，專案規定不 force push
- 合併時 DEVLOG 衝突：捨棄原 PR 的 2026-10-23 條目（接在檔尾會破壞時間順序），改寫成本條
- 本機驗證（cp950 主控台）：兩個 PowerShell 測試 SQLite 版通過，PG 版因無 `FILEATLAS_TEST_PG_URL` 跳過
- 操作失誤：在主工作目錄下 `git checkout` 因分支被 worktree 占用而失敗，後續 `git rebase origin/main` 改作用在本機 `claude/cancel-m11-nas`，只是快轉到 main（該分支已合併，無遺失）

### 修改內容（Changes）— 合併 PR #15、開 M12 分支
- PR #15 CI 9 個 job 全部通過後合併（`84d4b6d`）
- 從 main 開 `claude/m12-shared-storage`；`todo.md` 勾選 #15，重產 `todo.html`（尚未 commit，併入 M12 第一個 commit）

### 待辦事項（TODO）
- M12 分 A（掃描端網路檔案系統）／B（Executor 安全）／C（測試、Samba CI）／D（文件）四段；目錄列舉逾時與「容量檢查」的解讀待使用者確認後動工
### 修改內容（Changes）— M12 A 段：掃描端的網路檔案系統穩健性
- `platform/fs.py`：`classify_os_error` 新增 `network`（連線類 errno 與 WinError）；`list_dir(need_inode=)`（Windows 在 `inode_stable: false` 時不逐檔 lstat）；`list_dir_timeout`（daemon 執行緒＋`ListTimeout`）；`filesystem_type`；`disk_total_bytes`；macOS statfs 改為 `_darwin_statfs` 共用
- `extractors/reader.py`：`Throttle`（多執行緒共用的讀取速度上限），`BoundedReader`／`run_job` 多一個選用參數
- `surveyor/runner.py`：掃描前 `_check_mount`（容量為 0、掛載類型由網路變本機就中止）；記錄 `fs_type`／`fs_network`；網路檔案系統上用 `list_dir_timeout`，逾時中止；`_error` 累計連續網路錯誤，達門檻中止；`needs_recheck` 窗口加 `clock_skew_seconds`
- `config.py`：target 新增 `network_error_limit`、`list_timeout_seconds`、`clock_skew_seconds`、`read_limit_mib_s`；`config/fileatlas.example.yaml` 同步
- `store/models.py`＋`migrations/versions/0013_run_filesystem.py`：`scan_runs.fs_type`、`fs_network`
- 測試：新增 `src/tests/unit/test_network_errors.py`、`src/tests/integration/test_network_fs.py`；既有 4 個替換 `list_dir`／`run_job` 的測試替身改為接受額外參數
- 文件：`architecture.md` §8、§12.4 記錄已實作內容；`architecture.html` 里程碑表

### 問題與解法（Problems & Solutions）
- 與 D35 字面的差異：`network` 分類與連續中止不限網路檔案系統（這些 errno 只會來自網路）；`clock_skew_seconds` 也不限；逾時只在網路檔案系統上（避免本機每個目錄多開執行緒）
- 中途中止時已 commit 的批次會保留、不做刪除與移動配對；被搬移的檔案下一次可能記為刪除＋新增
- 單元與整合測試檔同名（`test_network_fs.py`）造成 pytest 匯入衝突 → 單元測試改名 `test_network_errors.py`
- 用 PowerShell `Replace` 改測試時一處因換行符號不符沒改到，跑全套才發現，改用 Edit
- 驗證：全套 unit＋integration 通過（PG 測試因無 `FILEATLAS_TEST_PG_URL` 跳過）；`uvx ruff` 新增 1 項 FURB188，與相鄰既有寫法一致，未改

### 待辦事項（TODO）
- M12 B（Executor 安全）、C（Samba CI、bench_scan）、D（文件）
### 修改內容（Changes）— M12 B 段：Executor 安全
- 開工前與使用者確認四項：閒置檢查在提出與執行都做；inode 兩邊都有值才比；隔離區可設定但限根目錄內；執行中斷線停下留待復原
- `config.py`：target 新增 `min_idle_minutes`（預設 0）、`quarantine_dir`（相對路徑驗證）、`idle_cutoff_ns()`；`config/fileatlas.example.yaml` 同步
- `services/plans.py`：`PlanBuilder._check_idle`，來源與被取代檔案以索引 mtime 檢查，資料夾看子樹最大 mtime
- `executor/runner.py`：`_check_idle`（執行時實測 stat）；`check_items` 逐項比對 root／exec_root；`_check_available` 併入 `check_mounts`（根目錄可存取、容量不為 0、網路→本機）；`_suspend`：network 錯誤時保留 running、清空心跳交給 recover
- `executor/paths.py`：`item_mismatch`；`executor/fsops.py`：`make_quarantine_root`（Windows 隱藏屬性）
- `executor/quarantine.py`：purge 邊界改取自項目移入時的路徑；`executor/export.py`、`surveyor/rules.py` 改用 `quarantine_dir`
- 測試：新增 `src/tests/integration/test_executor_m12.py`（16 個 SQLite 版）
- 文件：`architecture.md` §8、§12.4，`architecture.html` 里程碑表；`store/models.py` QuarantineItem docstring

### 問題與解法（Problems & Solutions）
- §12.4 列的 `renameat2(RENAME_NOREPLACE)` 其實 M7 已在 `fsops.py` 實作，文件補註
- 復原在掛載未恢復時會把來源與目的地都「不存在」誤判為需人工處理 → recover 前先做掛載存在檢查，未恢復就跳過
- 改過 `quarantine_dir` 後舊隔離項目無法 purge → 邊界改從 `quarantine_rel_path` 去掉 `/<plan_id>/<原路徑>` 推得
- 驗證：全套 unit＋integration 402 passed（PG 跳過）；把逐項比對與掛載檢查暫時拿掉時，恰好對應的 4 個測試失敗；`uvx ruff` 只剩既有 RUF100
- 第一次 `uv run` 找不到 venv：本分支要用 `UV_PROJECT_ENVIRONMENT=~/.venvs/fileatlas-main`（`~/.venvs/fileatlas` 指向舊 worktree）

### 待辦事項（TODO）
- M12 C（Samba 容器 CI：掃描斷線中止、Executor 斷線復原；`bench_scan.py`）、D（掛載指南，含隔離區可見性與 `min_idle_minutes` 建議值）
- 執行中斷線目前只處理 execute；undo 中途斷線仍當一般失敗（狀態 partially_done，可再 undo）

### 修改內容（Changes）— M12 C 段：Samba CI、bench_scan
- `.github/workflows/ci.yml`：新增 `samba` job（runner 上裝 smbd，同一共享掛成唯讀 `/mnt/fa-ro` 與可寫 `/mnt/fa-rw`，`soft,actimeo=0`；密碼於 job 內以 openssl 產生；skip 視為失敗；最後跑 bench_scan）
- `src/tests/integration/test_cifs.py`：5 個測試（記錄 cifs、掃描前共享消失／掃描中途斷線都中止且不記刪除、兩掛載逐項比對含 inode、執行中斷線等恢復才復原）；`pyproject.toml` 新增 marker `cifs`
- `src/scripts/bench_scan.py`：暫存 SQLite 上跑首次／無變更增量／全量掃描並印耗時；`--generate N` 只寫空資料夾
- `docs/architecture.md` §12.4 記錄實作方式

### 問題與解法（Problems & Solutions）
- 本機沒有 Docker／Samba → 測試以 `FILEATLAS_TEST_CIFS_*` 控制，只在 CI 執行；推送後驗證
- 規格寫「Samba 容器」，改為 runner 上直接裝 smbd：以 systemctl 控制斷線時間點較單純，不依賴外部映像
- 分支 upstream 被設為 `origin/main`，`git push` 會推進 main → 明確推到 `origin/claude/m12-shared-storage` 並改正 upstream
- 再次誤在專案內建立 `.venv`（`uv run` 沒帶 `UV_PROJECT_ENVIRONMENT`），已刪除
- 驗證：CI run 49072226591 全部 10 個 job 通過；samba job 5 passed（未 skip），掛載顯示 `serverino`；bench（3030 項、cifs on localhost）：首次 7.3 秒、增量 1.3 秒、全量 7.5 秒

### 待辦事項（TODO）
- M12 D：使用者自行掛載 NAS 的指南（Windows／macOS／Linux；唯讀＋可寫兩帳號搭配 `exec_root`、`soft` 等掛載參數、隔離區對其他人可見、`min_idle_minutes` 建議值、NAS 快照）與實機驗收檢查清單

### 修改內容（Changes）— M12 D 段：掛載指南與驗收清單
- 新增 `docs/nas-mount.md`：NAS 帳號（ro／rw）、Windows（cmdkey＋UNC）、Linux（fstab、credentials 檔、`soft`／`ro`／`serverino`／`actimeo`）、Docker、macOS（`mount_smbfs`）、設定檔範例、隔離區可見性、實機驗收檢查清單（掛載與掃描、斷線、Executor、效能）
- `src/fileatlas/cli.py`：`runs show` 顯示掃描時偵測到的檔案系統（例：`檔案系統：cifs（網路）`），驗收用；`src/tests/integration/test_network_fs.py` 新增對應測試
- 連結與狀態：`README.md` 文件表、`docs/usage.md`（部署與隔離區兩節）、`architecture.md` §8／§12.4、`architecture.html` 里程碑表、`todo.md`（M12 勾選，新增檢查合併、實機驗收、undo 斷線三項）、重產 `todo.html`

### 問題與解法（Problems & Solutions）
- Windows／macOS 同一使用者不能以兩組帳號連同一伺服器名稱（Windows 錯誤 1219）→ 指南改以主機名稱與 IP 分開兩個掛載
- 驗收需要確認 FileAtlas 看到的是共享而非本機資料夾，但 CLI 原本不顯示 `fs_type` → 加到 `runs show`
- 指南中各平台指令（cmdkey、mount_smbfs `rdonly`、fstab）未在實機上跑過，由使用者驗收時確認
- `cli.py` 的 ruff I001 是既有問題，未處理

### 待辦事項（TODO）
- 使用者檢查 M12、合併分支；依 `docs/nas-mount.md` §7 在 Windows、Linux 實機驗收
- 決定 undo 中途斷線是否比照 execute 停下待復原

### 修改內容（Changes）— M12 追加：undo 中途斷線比照 execute（使用者決定）
- `src/fileatlas/executor/runner.py`：undo 每一步動檔案前先標成 `running`（`executed_at` 已有值，以此與執行中斷區分）；遇 `network` 錯誤呼叫 `_suspend`（新增 `action` 參數：執行／還原）停下待復原；一般失敗把該步放回 `done`。新增 `_Context.recover_undo()`，`recover()` 依實況判斷還原了沒有：已回原位 → 補記索引並標 `undone`；仍在執行後位置 → 回 `done`；取代只還原一半 → 把舊檔從隔離區放回；其餘不一致 → 維持 `done` 並註明需要人工確認
- `src/fileatlas/store/models.py`：PlanOp.status 註解補上 undo 中的 `running`
- `src/tests/integration/test_executor_m12.py`：新增 4 個測試（斷線後可再 undo、伺服器已完成的還原被補記、取代還原一半、remove 還原已完成）；`_drop_share_on_move` 加 `moved` 參數模擬「伺服器做完、回應沒回來」
- `docs/architecture.md` §12.4、`docs/nas-mount.md` §7（新增一項驗收）、`todo.md` 同步更新

### 問題與解法（Problems & Solutions）
- 原本 undo 只在每步成功後才寫入，行程在 undo 中途當掉時 `recover()` 無從判斷；比照 execute 先標 `running` 一併補上這個 D26 漏洞
- 不新增 op 狀態值（避免前端 labels 與重建），以 `running`＋`executed_at` 區分執行與還原

### 待辦事項（TODO）
- 實機驗收時一併測 undo 中途斷線（nas-mount.md §7 B）

### 修改內容（Changes）— M13：Windows 免安裝 exe（分支 `claude/m13-windows-exe`，疊在 M12 分支上）
- A：`src/fileatlas/platform/service.py`、`cli.py` 新增 `fileatlas service install／uninstall／status`（Windows 工作排程器 XML：登入觸發、LeastPrivilege、不限時、失敗重試；Linux systemd --user）；`src/fileatlas/__main__.py`（`python -m fileatlas`，無主控台時日誌導到 `data_dir/logs/fileatlas.log`）；測試 `src/tests/unit/test_service_install.py`、`src/tests/integration/test_service_register.py`（marker `service`）
- B：`deploy/pyinstaller/fileatlas.spec`、`entry.py`（一次 Analysis 產生 `fileatlas.exe`＋無視窗 `fileatlasw.exe`）；`src/scripts/build_exe.py`（portable 標記、範例設定、zip）；`src/scripts/smoke_exe.py`（migrate、scan 無錯誤、/healthz、/ui、mcp tools/list、無視窗版日誌、`--service`）；pyproject 新增 `build` 依賴群組（pyinstaller）
- C：`ci.yml` 新增 `exe`（windows）與 `systemd`（ubuntu，enable-linger）job；新增 `release.yml`（`v*` tag → 檢查版本 → 建置 → 冒煙 → 草稿 Release）
- D：README（Windows 免安裝版入口、Roadmap）、`docs/usage.md`（service 指令、Windows 免安裝版章節、Claude Desktop 設定、升級）、`architecture.md` §8／§12.5／CLI 列、`architecture.html`、todo

### 問題與解法（Problems & Solutions）
- Write 時誤覆蓋既有的 `src/tests/integration/test_service.py`（AtlasService 測試），未 commit 前已用 git 還原；新測試改名為 `test_service_install.py`／`test_service_register.py` 避免同名衝突
- 打包版輸出導向管線時用系統編碼（cp950），冒煙腳本改以系統編碼解碼、輸出時 errors=replace
- 強制結束的 worker 不釋放租約，第二個完整 serve 會被拒：冒煙測試主控台版只啟動 api，無視窗版才跑完整 serve
- 以 DEVNULL 啟動時無視窗版的 stderr 不是 None，測不到日誌導向：改以 DETACHED_PROCESS、不導向的方式啟動，模擬工作排程器
- build 環境另建於 `~/.venvs/fileatlas-build`（`uv sync --no-dev --group build --extra pg`），不動開發用 venv
- CI 第一輪：Windows 路徑在 Linux／macOS 上解析成 `.`（改用 PureWindowsPath）、CLI 測試在 macOS 被「尚未支援」擋下（固定走 Linux 分支）、exe job 在 cp1252 runner 印中文出錯——打包版改以 Python UTF-8 模式執行（PyInstaller 選項是 `X utf8=1`，`X utf8_mode=1` 會被忽略）
- 文件誤併入修正 commit `bc4b573`（已推送，不改寫歷史）
- 本機建置 zip 77 MB，本機冒煙測試全部通過（含以 cp1252 的父行程執行）；沒有在本機註冊真的排程工作（留給 CI 與使用者驗收）

### 待辦事項（TODO）
- 使用者檢查 M13；實機驗收（登出再登入自動啟動、Claude Desktop 連線）
- M12 合併後把 M13 的 PR 目標改為 main
- 第一次發行：改 `__version__`、推 tag、檢查草稿 Release

### 修改內容（Changes）— PR #19 與 e2e 修正
- 開 PR #19（M13 → main，需先合併 #18）
- `src/tests/e2e/test_ui_e2e.py`：masked 測試在 search/browse/dups 頁先等待假名出現再檢查

### 問題與解法（Problems & Solutions）
- `test_masked_dom_has_no_real_names` 在 CI 第二次偶發失敗：skeleton 消失後結果列還沒渲染 → 改用 `wait_for_function` 等假名出現（逾時 10 秒）

## 2026-12-14

### 修改內容（Changes）— M14 macOS 原生（分支 `claude/m14-macos`，疊在 M13 上）
- 使用者決定：疊在 M13 分支；onedir＋tar.gz（不做 `.app`）；只做 Apple Silicon；使用者沒有 Mac，實機驗證留待之後
- `src/fileatlas/platform/service.py`：launchd LaunchAgent（`com.github.hodzadkiel.fileatlas`；`RunAtLoad`、`KeepAlive.SuccessfulExit=false`、`ThrottleInterval=10`、輸出寫 `data/logs/fileatlas.log`）；`launchctl bootstrap／bootout／print gui/<uid>`；已載入時先 bootout 再載入
- `src/fileatlas/cli.py`：`service` 支援 macOS；提示 launchd 不讀 shell 設定檔，機密用 `launchctl setenv`；其他平台訊息不再提 M14
- 測試：`test_service_install.py` 加 launchd（FakeLaunchctl）與 macOS CLI 測試；`test_service_register.py` 加真實 LaunchAgent 註冊
- `deploy/pyinstaller/fileatlas.spec`：`fileatlasw` 只在 Windows 建置；`build_exe.py`：macOS 產 tar.gz（保留執行權限與符號連結）；`smoke_exe.py`：macOS `--service` 真的由 launchd 啟動 serve，檢查 `/healthz` 與日誌
- CI：`macos-exe` job（解開 tar.gz 後冒煙測試、LaunchAgent 註冊測試、上傳 artifact）；`release.yml` 改為 Windows／macOS matrix 建置後在一個 job 建立草稿 Release
- 文件：`docs/usage.md`「macOS 版」（`xattr -dr com.apple.quarantine`、TCC 授權對象、升級後重新授權、iCloud）；README、`architecture.md` §12.6／`.html`、todo 同步

### 問題與解法（Problems & Solutions）
- 在 Windows 上把 `sys.platform` 換成 darwin 時 platformdirs 會 NotImplementedError → CLI 測試另外替換 `service.data_dir`
- 不確定 GitHub macOS runner 有沒有 `gui/<uid>` domain → CI 實測可以 bootstrap，LaunchAgent 狀態為 running
- 驗證：本機 432 passed；CI run 49133704549 13 個 job 全過；macOS artifact 44 MB

### 待辦事項（TODO）
- 使用者檢查 M14；M13 合併後把 M14 的 PR 目標改為 main
- M14 實機驗收（需要 Mac）：Gatekeeper 放行、TCC、iCloud `SF_DATALESS`（D7）、登入後自動啟動

## 2026-12-15

### 修改內容（Changes）— M15 設計確認（分支 `claude/m15-design`，疊在 M14 上）
- 使用者決定：先 M15a 再 M15b（各自一個里程碑）；D38 `rename` 權限涵蓋 rename／move／mkdir；D43 本機設定 App 用 pywebview＋現有 Vue（系統匣 pystray）
- `docs/architecture.md`：D38、D43、§8 M15 列、§13 標題與 §13.4 改為「已確認」；`architecture.html` M15 列同步；drawio 沒有 M15 內容，不用改
- `todo.md`／`todo.html`：M15 設計確認打勾

### 待辦事項（TODO）
- 使用者說開始後進行 M15a

### 修改內容（Changes）— M15a Agent 權限（分支 `claude/m15a-permissions`，疊在 `claude/m15-design` 上）
- (A) D38 權限細分：`fileatlas/perms.py`（`Perms(rename, remove)`、預設組合、`cap`）；`api_keys.can_rename／remove_level`、`plans.rename_at_submit／remove_at_submit`（migration 0014，依原 op_mode 換算）；target `max_rename`／`max_remove`／`allow_permanent_remove`；`apikey create --rename --remove`、新增 `apikey edit`
- (B) D39 目錄白名單：`services/scope.py`；`api_keys.scope`（0015）；`AtlasService` 的解析、樹、搜尋、重複檔、變更、統計、掃描狀態都只看白名單內，白名單外回 not_found；Plan 來源或目的地在白名單外拒絕；`--scope`／`--clear-scope`
- (C) D41：安全移除目錄預設 `.fileatlasdelete`；舊 `.fileatlas-quarantine` 永遠排除掃描、照舊可還原與 purge
- (D) D42 永久移除：remove 加 `permanent`（`plan_ops.permanent`，0016）；需 key `permanent`＋target 開啟；`plan_admin.approve` 要求 `DELETE <數量>`、CLI 一律詢問（含 `--yes`）；Executor 重驗權限、比對 hash、資料夾逐檔比對索引，移入 `.fileatlasdelete` 後立即刪除；undo 回報不可還原；中斷復原不自動刪除
- (E) D40：`store/audit.py`；Executor 每一步寫 audit（連到提出的 key，masked 不記路徑）；`fileatlas audit list`；`audit_days`（預設 365）由 worker 每天清除
- (F) D37：`fileatlas/idle.py`；`serve --run-mode ephemeral`／`run_mode`、`ephemeral_idle_minutes`；有待處理的掃描或 Plan 時不結束；臨時模式不跑 cron；stdio MCP 一律閒置結束；啟動與結束寫 audit
- (G) 文件：CLAUDE.md 禁止事項（刪除路徑改為兩條）、`docs/usage.md`（權限、白名單、audit、永久移除、隔離區目錄、臨時模式）、README、`architecture.md`（D37～D42 已實作、§13 實作紀錄）／`.html`、todo；drawio 沒有 M15 內容，不用改

### 問題與解法（Problems & Solutions）
- `config` 不能 import `services.auth`（循環）→ `Perms` 放在獨立的 `fileatlas/perms.py`
- 永久刪除中斷：移入後、刪除前被終止 → 先移入 `.fileatlasdelete` 再刪，recover 看到項目留在那裡就記成已移入、提示人工 purge，不自動刪除
- stdio MCP 的 stdin 讀取卡在背景執行緒，無法從監看執行緒中斷 → 寫 audit、flush 日誌後 `os._exit(0)`（每次呼叫都已 commit，沒有要收尾的狀態）
- 驗證：本機 469 passed；以「拿掉檢查」的變異測試確認白名單、資料夾逐檔比對、確認字串、masked audit、忙碌判斷的測試會失敗；實際啟動 `serve --run-mode ephemeral` 與 stdio MCP，都在閒置後以結束代碼 0 結束

### 待辦事項（TODO）
- 使用者檢查 M15a；前面的分支合併後把 PR 目標改為 main
- M15a 手動驗收：真實 agent 用白名單 key、CLI 核准永久移除、臨時模式閒置結束
- 之後進行 M15b（本機設定 App）

### 修改內容（Changes）— M15a 審查修正（PR #21）
- `services/plans.py`：永久移除時，檔案或資料夾底下有任何沒有 hash 的檔案就拒絕（`_check_hashed`）；`resolve_dir` 把白名單外的資料夾視同不存在；`_claim` 先檢查白名單、再檢查目的地是否已存在（`SCOPE_DENIED`）
- `executor/runner.py`：永久刪除時，檔案沒有 `expect_hash`、或資料夾內的檔案沒有 `hash_xx`，那一步失敗（不再略過比對）
- 測試：`test_scope.py` 新增「錯誤訊息不透露白名單外是否存在」；`test_executor_m15.py` 新增「沒有 hash 不能提出永久移除」與「Executor 執行當下沒有 hash 就停止」（檔案、資料夾）
- 文件：`architecture.md`（D39、D42、Executor：Quarantine、`quarantine_dir` 預設）、`architecture.html`（移除語意）、`architecture.drawio`（被管理目錄改標 `.fileatlasdelete`）、`usage.md`（永久移除需要 hash）、CLAUDE.md（D37～D42 已實作）

### 問題與解法（Problems & Solutions）
- 審查發現：索引沒有 hash 的檔案（尚未擷取或擷取失敗）可以被永久刪除，只比對大小與修改時間 → 提出時與執行時都要求 hash
- 審查發現：白名單 key 提出「搬到 X」時，X 存在回 Forbidden、不存在回 NotFound，可探出白名單外的資料夾；在根目錄 mkdir 同名資料夾也會因「已存在」露出名稱 → 上面兩處修正
- 修正 ↑ 2026-12-15：原結論「drawio 沒有 M15 內容，不用改」→ drawio 的被管理目錄標了 `.fileatlas-quarantine`，D41 改名後要同步
- 驗證：新增測試在拿掉修正時 4 個全部失敗；全部測試 473 passed（本機，不含 e2e）；ruff 最新版本在修改前就有 241 項（CI 不跑 ruff），新增的 4 項與既有測試寫法相同，沒有修改
- 本次審查時 `uv run` 誤在專案目錄建了 `.venv`，已立即刪除；之後一律用 `~/.venvs/fileatlas`

### 待辦事項（TODO）
- M15a 手動驗收：真實 agent 用白名單 key、CLI 核准永久移除、臨時模式閒置結束
- 次要問題：同時有永久刪除與大量安全移除的 Plan，CLI 只要求 `DELETE n`；`max_remove_per_plan` 的錯誤訊息寫「移入隔離區」；SQLite `lower()` 只處理 ASCII，與 Python 的白名單比對可能不一致；縮小白名單後 `get_plan` 仍顯示舊 Plan 的路徑

### 修改內容（Changes）— 合併 M12～M15a、停用 GitHub Actions
- 依序合併 PR #18（M12）→ #19（M13）→ #20（M14）→ #21（M15a，含審查修正 `c1fbe26`）；#21 的 CI 13 項全部通過後才合併
- 使用者決定停用 GitHub Actions：`gh workflow disable CI`、`gh workflow disable Release`（workflow 檔案保留，`gh workflow enable` 可恢復）
- 使用者決定之後直接 commit 並 push 到 main，不開分支、不開 PR
- `todo.md`／`todo.html`：M12～M15a 的檢查與合併打勾

### 待辦事項（TODO）
- M15a 手動驗收（見 todo.md）
- 專案 CLAUDE.md 的「版控」段落還沒寫入「直接 push 到 main、CI 已停用」；`architecture.md` §11.5 仍描述 CI，若長期停用需要註記
- 補上 ↑ 待辦：專案 CLAUDE.md「版控」寫入直接 push 到 main、GitHub Actions 已停用與 push 前本機檢查；`architecture.md` §11.5 開頭註記 CI 已停用（只是 CI 現況，不是架構變更，`architecture.html`／`.drawio` 沒有 CI 細節，不改）

### 修改內容（Changes）— M15b 本機設定 App（D43）
- 新增 `src/fileatlas/app/`：
  - `server.py`：管理端點，綁 127.0.0.1，含 Host 檢查、一次性 token 換 cookie、`X-FileAtlas-App` 標頭與 Origin 檢查；提供服務、key、白名單目錄樹、audit 與 CSV
  - `control.py`：常駐改由系統服務負責；臨時模式啟動 `serve --run-mode ephemeral` 子行程；兩者互斥
  - `launcher.py`：uvicorn 加上 pywebview 視窗；Linux 或沒有安裝 pywebview 時改用瀏覽器
  - `tray.py`：pystray 系統匣，在獨立行程執行
- `cli.py`：新增 `fileatlas app`（`--browser`、`--port`）
- `pyproject.toml`／`uv.lock`：新增 optional extra `app`（pywebview、pystray，只裝在 Windows／macOS）
- 打包：
  - PyInstaller spec 收進 webview、pystray、pythonnet
  - `build_exe.py`、`ci.yml`、`release.yml` 的 sync 改為加上 `--extra app`（workflow 目前停用，只是同步）
- 前端：
  - `src/web` 新增第二個入口（`app.html`、`vite.app.config.ts`、`src/settings/`），包含服務、API key（含白名單目錄樹）、agent 紀錄三頁
  - `labels.ts`、`Icon`（chevronDown）、`app.css` 新增共用項目
  - 重新建置 `ui/static`，新增 `app/static`
- 測試：新增 `src/tests/integration/test_app_admin.py`（11 項）
- 文件：
  - `architecture.md`：D43 改為已實作，§13.3 補實作紀錄，§13.4 補決定
  - `architecture.html`：同步
  - `architecture.drawio`：介面層加上「設定 App」與連線
  - `usage.md`：新增「設定 App」一節
  - `ui-guidelines.md`：新增 §14 與狀態詞彙
  - `CLAUDE.md`：禁止事項新增設定 App 的界線
  - README、todo.md、todo.html 同步

### 問題與解法（Problems & Solutions）
- `Sess` cookie 型別別名定義在函式內，遇到 `from __future__ import annotations` 時 FastAPI 解析不到，導致一律回 401 → 移到模組層級
- pywebview 與 pystray 在 macOS 都要佔用主執行緒 → 系統匣改成子行程，以 stdout 傳 show／quit 給主程式
- 手動驗收時發現以下問題，都已修正：
  - 臨時服務執行中仍可按「啟用常駐」 → 改為停用按鈕並加上說明
  - audit 與 key 的時間是 naive datetime，前端被當成本地時間顯示 → 改用 `dt_to_iso`，補上 UTC
  - 呼叫者欄位會斷行
  - 目錄樹勾選框沒有對齊
  - fieldset 出現瀏覽器預設框線
- 驗證：
  - 全部 pytest 結果為 484 passed
  - vitest 15 項、lint 與 typecheck 都通過
  - 在 sandbox 的瀏覽器上實測：建立帶白名單的 key、啟動與停止臨時服務、檢視紀錄頁，並檢查 390px 淺色版面
  - Windows 上 pywebview 加 WebView2 視窗與系統匣都能啟動、結束
  - 免安裝版 `fileatlas.exe app --browser` 能取得 token 並存取 API；`fileatlasw.exe app` 會帶起系統匣行程與 WebView2
- 未測試：在 App 按「啟用常駐」（會在本機註冊真的工作排程器項目；CLI 的 `service install` 在 M13 已驗收）

### 待辦事項（TODO）
- 使用者檢查 M15b
- 實機驗收：
  - Windows：系統匣「開啟／結束」、關閉視窗後只隱藏、在 App 啟用／停用常駐
  - macOS：視窗與選單列圖示
  - Linux：以瀏覽器開啟

### 修改內容（Changes）— 網頁 `--faint` 文字對比
- 原本用 `--faint`（2.6:1／3.8:1）的文字一律改用 `--muted`：`Pager.vue`「已顯示全部」、`TargetPicker.vue` 相對時間、`DupsView` 修改時間、`FileView` 位元組數、`PlanView` 編號／序號／「0」「—」、`PlansView`「—」、`StatsView` 錯誤數 0；CSS 的 `.nav-label`、placeholder、手機卡片欄名、`.bar-value small`、target 卡的標籤與根目錄
- `--faint` 只留給圖示、分隔符號、裝飾、停用欄位；`docs/ui-guidelines.md` §5 token 表與 §11 同步；重新建置 `ui/static`、`app/static`
- 選擇不調深 `--faint`：調到 4.5:1 就跟 `--muted` 幾乎一樣，層次消失

### 問題與解法（Problems & Solutions）
- 實測 `--muted`：淺色對 bg／surface／surface-2 為 4.60／4.97／4.51，對 `--surface-3` 只有 4.20（目前沒有次要文字放在該底色上，已寫進 ui-guidelines）；深色 5.09～6.58
- 本 session 在共用的工作目錄 `git switch` 開分支，把正在工作的另一個 session 的 checkout 從 main 切走（它有未 commit 的 `app/control.py`、`cli.py`）→ 立即切回 main（其變更保留），改在 Nextcloud 外的 git worktree 完成；依 2026-12-15 新規則直接 push 到 main
- `node_modules` 不能放在 Nextcloud → 在 scratchpad 複製 `src/web` 安裝與建置，只把產物複製回來

### 修改內容（Changes）— M15b 審查修正
- `src/fileatlas/app/control.py`：
  - 停止臨時服務改成經 stdin 寫 `stop` 讓它正常結束，30 秒內沒結束才強制終止
  - 啟動後等到服務回應或行程結束；啟動失敗時回報 stderr 最後一行
  - 埠上已有其他 FileAtlas 時，拒絕啟用常駐
- `src/fileatlas/cli.py`：
  - `serve` 新增隱藏選項 `--stop-on-stdin`；讀到 stop 走正常結束，stdin 關閉時不停止
  - `audit list --interface` 說明補上 `app`
- `src/fileatlas/app/server.py`：
  - CSV 儲存格以 `= + - @` 等開頭時加 `'`
  - `KeyIn.targets` 不接受空清單
- `ServiceView.vue`：
  - 埠上有其他 FileAtlas 時停用「啟用常駐」並說明原因
  - 常駐已安裝但沒有回應時，提示可能是用了其他埠
  - 啟動中顯示「啟動中…」
  - 重新建置 `app/static`
- 文件：
  - `architecture.md` 的 interface 列表補上 `app`／`executor`，§13.3 補上修正紀錄
  - `usage.md` 補充停止、啟動失敗與 CSV 的行為
  - `models.py` 註解補上 `app`
- 測試：
  - `test_app_admin.py` 新增 5 項
  - `test_ephemeral.py` 新增 2 項，以真的 `serve` 子行程驗證 stop 會釋放租約、stdin 關閉不會停止服務

### 問題與解法（Problems & Solutions）
- Windows 的 `Popen.terminate()` 是強制終止，SIGTERM handler 不會執行，租約沒有釋放；2 分鐘內再啟動時子行程以代碼 2 結束，而且 stderr 被丟棄，畫面看不出原因 → 改由 stdin 要求正常結束；實測停止後 1 秒內可以再啟動
- `/ui` 登入失敗時，帳號名稱會原樣記成 caller，這是外部可控的內容，匯出 CSV 後在 Excel 中可能被當成公式執行 → 對儲存格加上前綴
- 驗證：
  - 6 個變異測試（逐一拿掉修正）各自讓對應的測試失敗
  - 全部 pytest 結果為 491 passed
  - 前端 lint、typecheck、vitest 15 項與 build 都通過

### 待辦事項（TODO）
- 使用者檢查 M15b；實機驗收見 todo.md

## 2026-12-16

### 修改內容（Changes）
- `todo.md`：M15b 實機驗收底下加上 Windows 的驗收結果與剩下的項目
- 程式碼未修改；免安裝版在 scratchpad 以獨立 venv 建置（`build_exe.py`），沒有動到專案目錄

### 問題與解法（Problems & Solutions）
- Windows 實機驗收（`fileatlasw.exe app`）通過：
  - 視窗與系統匣、關閉只隱藏
  - 管理頁的安全檢查（token 只能用一次、Host、標頭、Origin）
  - 臨時服務啟動／停止／重啟、閒置結束
  - 埠被佔用時拒絕常駐、常駐啟用／停用、兩種模式互斥
  - 每個操作都寫入 audit
- 螢幕操作的授權卡逾時，系統匣選單沒有實測：
  - 關閉視窗改用送 `WM_CLOSE` 訊息測試
  - 服務 API 改用 `--browser` 模式印出的一次性網址取得 cookie 後直接呼叫
- 發現：停用常駐後立刻啟動臨時服務，得到「已有 worker 在執行…請等候 120 秒」
  - 原因：`windows_uninstall` 以 `schtasks /End` 強制終止，租約沒有釋放
  - Linux／macOS 停止時送 SIGTERM，不受影響
  - 尚未修正，待使用者決定做法

- 修正（使用者同意）：`surveyor/lease.py` 的租約持有者若在同一台電腦、同一個 PID 命名空間且行程已不存在，`acquire` 直接以條件更新接手
  - 持有者 ID 加上 PID 命名空間（Linux 讀 `/proc/self/ns/pid`，其他平台用 `sys.platform`），避免 `network_mode: host` 的容器與主機同名時誤判
  - 判斷不出行程是否存在時一律當成存在：寧可等 2 分鐘，也不讓兩個 worker 同時執行
  - 測試：強制結束真的 `serve` 後馬上能接手；行程還在、別台電腦、別的命名空間、舊格式都不能提早接手；原本的 stdin 停止測試改為檢查租約是自己釋放的；兩個變異（停用接手、略過主機與命名空間比對）都會讓測試失敗
  - 實機：重建免安裝版，停用常駐後立刻啟動臨時服務成功
  - 文件：`architecture.md`（互斥說明、`worker_lease` 欄位）、`usage.md`

### 待辦事項（TODO）
- 人工測試系統匣選單（開啟、結束）
- macOS、Linux 驗收
- 規劃 M16（使用者 2026-12-16 提出 Windows 完整安裝與移除，並決定：Inno Setup 安裝程式＋保留 zip、移除時詢問資料且預設保留、新開 M16／D44）
  - `docs/architecture.md`：新增 D44、M16 列、§14（現況盤點、安裝、移除、驗證、已確認）；D3、D32、§12.1 部署矩陣改為「安裝程式或免安裝 exe」
  - `docs/architecture.html`：同步安裝列、部署矩陣、新增「Windows 安裝與移除」決策列與 M16 列；`architecture.drawio` 只有系統架構與流程圖、沒有部署內容，不需修改
  - `CLAUDE.md`：決策範圍改為 D1~D44、部署矩陣加上安裝程式
  - 盤點發現：FileAtlas 本身不寫登錄檔；會殘留的是排程工作、非攜帶模式的資料夾、Windows 記的系統匣設定、（使用者允許時的）防火牆規則
  - 待使用者確認設計後才實作

### 修改內容（Changes）— POSIX 超長路徑的 Plan
- `services/plans.py`：來源、目的地、移入隔離區後的完整路徑超過上限（Linux 4096、macOS 1024 位元組）時，提出 Plan 就拒絕；永久移除資料夾時另外檢查底下最長的路徑；Windows 不限制
- `executor/runner.py`：`check_items` 比對兩個掛載時的 `OSError` 改為整份 Plan `failed`（未執行），不再穿出 `execute`、把 Plan 留在 `executing`
- 新增 `tests/integration/test_plan_path_limit.py`（5 個測試）；同步 `architecture.md`／`.html`、`todo.md`／`todo.html`；`architecture.drawio` 沒有這段內容，不需修改

### 問題與解法（Problems & Solutions）
- WSL 實測 4,360 位元組的路徑：`fsops` 的 move、make_dir 都以 ENAMETOOLONG 失敗，檔案沒有被動到 → 使用者決定不做完整支援
- 若日後要完整支援：`os.path.lexists` 對超長路徑回 False、`os.path.realpath` 回傳錯的路徑，`_check_dest` 與 `is_within` 都要改寫
- 測試以 monkeypatch 縮小上限，Windows 上也能驗證；WSL 沒有 pip／venv，這次的修改沒有在 Linux 上跑過 pytest
- 變異檢查：拿掉來源檢查、資料夾底下的檢查、`OSError` 處理，對應的測試都會失敗

### 修改內容（Changes）— M16 Windows 安裝與移除
- 實作 M16（D44，使用者確認設計後）：
  - `deploy/inno/`：`fileatlas.iss`、`ChineseTraditional.isl`（Inno Setup 沒有內建繁體中文）、起始設定 `fileatlas.yaml`
  - `src/scripts/build_exe.py`：`--installer`、`--installer-only`
  - `src/scripts/smoke_installer.py`（真的安裝、升級、移除）、`src/tests/unit/test_installer.py`
  - 文件：`architecture.md` D44／§14、`architecture.html`、`usage.md`「Windows 安裝版」、`README.md`、`CLAUDE.md`、`todo.md`
- 與原設計不同：
  - 修正 ↑ 2026-12-16（規劃 M16）：非攜帶模式的設定在 `%APPDATA%\fileatlas` → 設定與資料都在 `%LOCALAPPDATA%\fileatlas`（platformdirs 在 Windows 的預設；照原設計放的起始設定不會被讀到）
  - 第一次安裝放沒有 target 的起始設定，不複製範例：範例的示範 target 帶 cron，常駐時會一直掃不存在的路徑
  - 移除時先刪排程工作再結束行程，並改用工作排程器的 COM 介面；只動指向安裝資料夾的工作，免安裝 zip 的不動
- 驗證：
  - 第一輪冒煙測試全部通過，但測試用環境變數指定設定檔路徑，蓋掉了上面的位置錯誤；看實機畫面才發現 → 測試改為不設環境變數，並檢查安裝版讀得到設定檔裡的 target
  - 修正後另外實機驗證：設定檔位置、排程工作的參數、服務有回應、移除後程式與工作清除、資料保留
  - 互動畫面：安裝精靈、完成頁、設定 App 開著時移除、刪除資料的詢問
  - **尚未驗證**：修正後的完整冒煙測試與 `/DELETEDATA`（修正前通過）；前面驗收留下的資料夾要先由使用者同意刪除
- M16 重測（使用者同意刪除測試資料夾）：
  - 核對兩個資料夾的內容都是當天測試建立後刪除
  - 以 `698ae37` 重新建置安裝程式，`smoke_installer.py` 全部通過，包含 `/DELETEDATA` 與「安裝版讀得到設定檔裡的 target」；結束後沒有殘留
  - 上面「尚未驗證」的項目已完成；完成頁文字修正後的畫面還沒再看過

### 修改內容（Changes）— M16 審核後修正
- `deploy/inno/fileatlas.iss`：
  - 升級前把舊的 `_internal` 與兩個執行檔改名為 `*.old`，檔案全部換好才刪除；中途取消或失敗時還原，再啟動原本的服務
  - 改由安裝版常駐但設定失敗時，把原本那份 FileAtlas 的服務啟動回來
- `src/scripts/build_exe.py`：檔案版本資訊只取數字（`0.2.0rc1` 原本無法編譯）
- `smoke_installer.py` 新增「升級中途失敗」「常駐設定失敗」兩個情境；`test_installer.py` 新增預覽版版本號的測試
- 文件：`usage.md` 首次設定補上先掃描一次、`fileatlasw.exe` 的用途；`architecture.md`／`.html`、`CLAUDE.md`、`README.md` 補上 `deploy/inno` 與安裝程式

### 問題與解法（Problems & Solutions）— M16 審核後修正
- 修正 ↑ 2026-12-16（實作 M16）：升級中途取消或失敗會把服務啟動回來 → 原本做不到：Inno 復原時只刪新檔，先刪掉的 `_internal` 不會回來，舊版會壞掉（以鎖住檔案的小安裝程式確認）
- 第一次重測失敗：`DelTree` 的資料夾模式刪不掉單一檔案，留下的 `.old` 擋住下一次改名 → 依類型改用 `DeleteFile`
- 暫存資料夾裡的建置環境少了 1522 個檔案（推測是暫存清理），PyInstaller 失敗 → 重建環境並依 RECORD 核對沒有缺檔後才建置
- 驗證：重新建置後實機冒煙測試全部通過，結束後沒有殘留

### 修改內容（Changes）— M9 Windows 網頁驗收
- 以 `uv run fileatlas serve` 原生執行，檢查 1440px／390px × 淺色／深色 × clear／masked 共 80 個畫面（含超長路徑、emoji 檔名、待確認的掃描）
- `services/plans.py`：Plan 內容的 `created` 補上時區（REST、MCP、網頁共用）；`test_web_ui.py` 檢查列表與內容頁時間一致

### 問題與解法（Problems & Solutions）— M9 Windows 網頁驗收
- 同一個 Plan 在列表是 09:23、內容頁是 01:23：SQLite 讀回的時間沒有時區，內容頁直接輸出，瀏覽器當成本地時間 → 改用既有的 `dt_to_iso`
- 在檔案詳情頁切換 target 會多一次 404（先換 target 才換頁），畫面正常，未修，記在 `todo.md`

### 待辦事項（TODO）— M9
- Linux 的網頁驗收

### 修改內容（Changes）— Linux 驗收（M9 網頁、M15b 設定 App）
- 沒有改程式碼；結果記在 `todo.md`
- 環境：WSL2 Ubuntu 26.04、Python 3.12；原始碼以 `git archive` 經管線送進 WSL 的 `~/fileatlas-accept`，不使用 `/mnt/c`（使用者要求）
- 完整測試 509 項通過（E2E 因 WSL 沒有瀏覽器而略過）；網頁 84 個畫面與設定 App 的操作由 Windows 的 Chromium 經 localhost 進行

### 待辦事項（TODO）— Linux 驗收
- WSL 沒有驗證到的：真正的 Linux 桌面瀏覽器、登出再登入後 systemd 服務自動啟動

### 修改內容（Changes）— 大量搬移的效能
- `src/fileatlas/surveyor/runner.py`：`_apply_move` 改為 `_apply_moves`，每 500 筆一批執行；子樹查詢在 SQLite 加上路徑範圍，才用得到索引；移動候選、刪除、彙總、預配對的查詢加上固定順序
- `migrations/versions/0017_entries_parent_index.py`、`store/models.py`：索引 (target_id, parent_id) 改為 (parent_id, target_id)
- `src/tests/integration/test_extract_and_moves.py`：新增語句數不隨檔案數增加、跨批的巢狀搬移、資料夾互換、硬連結、查詢有用到索引的測試
- 搬移處理時間（SQLite，同一台機器）：一萬個檔案各自改名 107.9 → 4.9 秒；搬一個含一萬個檔案的資料夾 43.0 → 1.7 秒；索引另有兩萬筆時搬一千個檔案 12.2 → 0.4 秒

### 問題與解法（Problems & Solutions）— 大量搬移的效能
- 修正 ↑ 2026-10-21：原結論「每筆約 6 ms，成本在多個 SQL 語句」→ 主要是兩種查詢掃過整張表，索引越大越慢；只批次化不夠
- 以隨機產生的 60 組情境（種子 0～59，各 3 輪搬移／改名／刪除／硬連結）比對新舊版的所有資料表：除下一項外逐筆相同
- 刻意不同的一項：同一輪把檔案搬走又建立硬連結時，舊版可能讓其中一個名稱少掉特徵，到下一輪才補上；現在優先以舊列為來源
- 比對時發現修改前就有的錯誤：待確認刪除的列仍掛在已搬走的資料夾下，會讓之後的掃描失敗；未修，記在 `todo.md`
- 驗證：完整測試 517 項通過；migration 0017 升級、降級都正常

### 待辦事項（TODO）— 大量搬移的效能
- PostgreSQL 沒有實跑（本機沒有 PG，GitHub Actions 停用）
- 修正待刪列造成掃描失敗的錯誤

### 修改內容（Changes）— 待刪列造成掃描失敗
- `src/fileatlas/surveyor/runner.py`：新增 `_reattach_strays`，讓「路徑＝父資料夾的路徑＋名稱」重新成立；刪除暫存時與每次掃描開始時各執行一次。已配對成搬移的項目不再列入待刪
- `src/fileatlas/surveyor/runs.py`：更新註解；`docs/architecture.md` §6.1 第 12 步補上說明
- `src/tests/integration/test_extract_and_moves.py`：新增 5 個測試，修正前全部失敗

### 問題與解法（Problems & Solutions）— 待刪列造成掃描失敗
- 原因：資料夾搬走時，裡面已被刪、還在等人工確認的列仍保留舊路徑，父資料夾卻已換位置；檔案回到舊路徑會撞唯一限制，刪除該資料夾會違反外鍵
- 影響比原先記的大：`runs approve` 也會因外鍵失敗
- 120 組隨機情境（每組最多 8 輪，混合核准／拒絕／不處理）：修正前 25 次核准失敗、1 次掃描失敗、5 次核准後索引與磁碟不符；修正後全部為 0
- 取捨：待刪列的新位置已被別的檔案佔用時，直接移除並寫入歷史，不等人工確認（與同路徑的項目換成另一種類型時相同）
- 驗證：完整測試 522 項通過；8 組不觸發門檻的情境與修正前逐筆相同；PostgreSQL 仍未實跑

### 修改內容（Changes）— 切換 target 的 404、清單盤點
- `src/web/src/components/AppShell.vue`：換頁完成時才切換 target；重新建置 `src/fileatlas/ui/static`（在暫存區建置，專案內不放 `node_modules`）
- `src/tests/e2e/test_ui_e2e.py`：新增檔案詳情與 Plan 內容頁切換 target 的測試，修正前失敗
- `todo.md`：關閉 ruff 版本與 puremagic 兩項

### 問題與解法（Problems & Solutions）— 切換 target 的 404、清單盤點
- 原因：先換 target、後換頁，而換頁是非同步的，中間詳情頁會拿舊編號查新 target
- 修正 ↑ 2026-10-04：原結論「首次掃描受 puremagic 限制」→ 實測只佔 CPU 15%（原始檔為混合格式的 4 KB 小檔），不引入 libmagic
- 驗證：完整測試 524 項通過（含 E2E 8 項）；前端型別檢查、ESLint、單元測試通過

### 修改內容（Changes）— PostgreSQL 實跑
- 沒有改程式碼；WSL 的 Docker 以 `postgres:16`（16.16）開暫時容器，測完已移除，映像保留
- `pytest -m pg`：295 項通過、8 項略過（cifs 掛載、symlink、POSIX 長路徑、SQLite 查詢計畫）、0 失敗
- 有資料的資料庫：migration 0017 降級再升級正常
- 索引另有兩萬筆時搬一千個檔案：搬移處理 12.4 → 4.2 秒（修改前為 `befde10`）

### 問題與解法（Problems & Solutions）— PostgreSQL 實跑
- WSL 閒置會自動關閉，容器跟著消失：測試期間要另開一個 `wsl.exe -- sleep` 讓它保持開啟

### 待辦事項（TODO）— PostgreSQL 實跑
- 剩下的 4.2 秒中有 3.3 秒是逐一查詢消失項目的子樹，記在 `todo.md`

### 修改內容（Changes）— 掃描收尾的查詢
- `src/fileatlas/surveyor/runner.py`：新增 `_non_dirs`，搬移配對、刪除計數、刪除都先把檔案整批查完，只有資料夾才逐一查子樹；已配對成搬移的檔案不再進入計數與刪除；刪除歷史改為整批寫入
- `src/tests/integration/test_extract_and_moves.py`：新增收尾語句數不隨檔案數增加的測試，修改前失敗（55 對 335 句）
- 索引兩萬筆、搬一千個檔案的收尾時間：PostgreSQL 12.0 → 0.3 秒，SQLite 1.1 → 0.3 秒；刪一千個：PostgreSQL 9.0 → 0.2 秒，SQLite 1.4 → 0.2 秒

### 問題與解法（Problems & Solutions）— 掃描收尾的查詢
- 修正 ↑ 2026-12-16：原先只量搬移配對（PostgreSQL 4.2 秒）→ 同樣的逐一查詢在計數與刪除也各有一次，收尾共 12 秒，一併修改
- 驗證：32 組隨機情境共 96 輪，新舊版所有資料表逐筆相同（含歷史順序）；SQLite 與 PostgreSQL 16 一起跑完整測試，821 項通過、26 項略過、0 失敗

### 修改內容（Changes）— 重新建置 Windows 版
- 沒有改程式碼；以 `62d3e06` 重新建置安裝程式與免安裝版，放到使用者的「下載」資料夾供晚上實機驗收
- `smoke_exe.py` 全部通過；舊版建立的資料庫換新版後會提示先執行 `db migrate`，升級後掃描正常
- 沒有重跑 `smoke_installer.py`（會在本機真的安裝）；`deploy/inno/fileatlas.iss` 自上次通過後沒有修改

### 修改內容（Changes）— 審核掃描器修改、M15a 驗收
- `src/fileatlas/store/paths.py`：新增 `under`（在某個資料夾底下，區分大小寫）；`services/scope.py`、`services/atlas.py`、`services/plans.py`、`executor/runner.py`、`surveyor/runner.py` 共 8 處前綴比對改用它
- `src/fileatlas/surveyor/runner.py`：待刪列全因新位置被佔用而移除時，run 直接完成，不再標 `suspicious` 要求核准 0 筆
- 新增 3 個測試，修改前都失敗

### 問題與解法（Problems & Solutions）— 審核掃描器修改、M15a 驗收
- SQLite 的 LIKE 對英文字母不分大小寫：白名單只有 `docs` 的 key 看得到 `Docs/` 底下的檔案，改名 `docs` 也會改到 `Docs/` 的索引。既有問題，審核時發現；在 WSL 的 Linux 檔案系統重現，修改後正確。PostgreSQL 與不分大小寫的系統（Windows）不受影響
- M15a：以 MCP client 操作免安裝版通過；Claude Code 命令列因登入過期沒有測到
- 驗證：SQLite 與 PostgreSQL 16 完整測試 0 失敗

### 待辦事項（TODO）— 審核掃描器修改、M15a 驗收
- 使用者重新登入 Claude Code 後完成 M15a 的 agent 連線與人工核准
- 「下載」資料夾的建置不含這次修改

### 修改內容（Changes）— UI/UX 驗證報告 19 項
- 來源：使用者提供的驗證報告（對象 `8433269`），19 項全部處理
- `/ui` Plan（#1、#2、#19）：永久刪除顯示「永久刪除（無法復原）」、會刪除的檔案數與 `DELETE <數量>`；警告移到標題正下方，有移除時先給 `plan show` 再給 `plan approve`；列表分開計數。後端 `get_plan` 加 `permanent_files`（與核准用同一個算法）、`list_plans` 加 `permanent`
- `/ui` 變更歷史（#4、#8）：預設隱藏首次掃描的基準紀錄、類型可點選篩選、依掃描或 Plan 分組、同資料夾內的搬移顯示為改名並連到執行的 Plan
- 錯誤與登入（#5）：連不上服務改中文說明；404 顯示「找不到」與返回連結；逾時用中性提示
- 鍵盤焦點（#6）：新增 `composables/useShellFocus.ts`，`/ui` 與設定 App 共用
- 設定 App（#3、#7、#16、#17）：啟動期間每秒更新狀態、停用原因寫在同一張卡片；紀錄每頁 50 筆、預設只看 REST 與 MCP、動作有中文名稱；建立 key 的表單調整；失效連結改成中文頁面
- 其他（#9～#15、#18）：停用欄位對比、數字欄表頭靠右、KPI 卡片、瀏覽頁 h1、空資料夾提示、特徵欄位中文、標籤提示、量詞
- `docs/ui-guidelines.md`、`docs/usage.md` 同步更新

### 問題與解法（Problems & Solutions）— UI/UX 驗證報告 19 項
- #3 在設了 `http_proxy` 的環境重現：App 檢查本機 `/healthz` 時走代理，服務已啟動卻等到 30 秒逾時；改成不經代理。報告中的 22 秒是否同一原因無法確認
- 臨時服務啟動失敗時只顯示最後一行「Application shutdown complete」，看不到埠被占用；改為優先取 ERROR 那一行
- 前端詞彙寫的是 `metadata`，後端實際是 `meta_changed`，屬性變更一直顯示英文；一併修正
- 驗證：SQLite 完整測試（含 14 個瀏覽器 E2E）538 項通過、0 失敗；相關整合測試在 PostgreSQL 16 通過；1440／390、淺色／深色截圖檢查，沒有水平溢出。沒有重跑 axe-core

### 待辦事項（TODO）— UI/UX 驗證報告 19 項
- 網頁的 Plan 頁沒有標示「取代既有檔案」，目前只有 CLI 看得到
- 「下載」資料夾的建置不含這次修改

### 修改內容（Changes）— 取代標示與永久移除確認
- `/ui` Plan 頁與列表標示「取代既有檔案」，並說明目的地的舊檔會移入隔離區；`get_plan`、`list_plans` 加 `replace`
- 設定 App：API key 變成永久移除時要再確認一次（`KeyForm.vue`；`app/server.py` 的 `confirm_permanent`，沒有就回 400）。主要按鈕是「改用安全移除」；在欄位按 Enter 不會送出
- CLI 的 `--remove permanent` 是明確輸入的，沒有加確認
- 以這次的程式碼重新建置 Windows 安裝程式與免安裝版，放到「下載」資料夾

### 問題與解法（Problems & Solutions）— 取代標示與永久移除確認
- 完整測試有一項 E2E 失敗：換頁前舊頁面的錯誤訊息還在，測試就開始檢查；調整測試順序與等待條件後，E2E 連跑 3 次都通過

### 修改內容（Changes）— M15a 測試計畫
- 新增 `docs/m15a-test-plan.md`：給 Claude duet 執行的 M15a 手動驗收計畫（白名單、權限、真實 agent、永久移除、masked、紀錄、臨時模式），使用者負責核准那一步
- 在 WSL 從文件抽出指令，自全新安裝起完整跑過一次，結果與文件的預期一致；真實 agent 那一節（第 3 節）沒有跑，因為命令列尚未登入

### 待辦事項（TODO）— M15a 測試計畫
- 試跑時發現：核准後把 target 的永久移除關掉，Plan 正確地不執行，但 CLI 看不到失敗原因

### 修改內容（Changes）— CLI 顯示 Plan 失敗原因
- `src/fileatlas/cli.py`：`plan execute`、`plan undo`、`plan show` 印出 Plan 的說明（未執行的原因、拒絕理由、中斷與還原紀錄）；`plan show` 另外顯示每一步的失敗原因
- `tests/integration/test_executor_m15.py`：新增測試，修正前失敗、修正後通過；完整測試 542 項通過（SQLite）
- `docs/m15a-test-plan.md`：D4 的預期結果改為看得到原因，並移除對應的已知行為
- 「下載」資料夾的 Windows 版（`788209a`）不含這次修正

### 修改內容（Changes）— M15a duet 第一輪報告
- 報告對象 `cdb71cf`（雲端容器）：沒有失敗；第 3、5、6 節未執行，由使用者在自己的機器上補跑
- `cli.py`：`plan show` 列出永久刪除的檔案數與大小；`plan approve` 先檢查狀態再列摘要；核准輸入不符時 audit 寫明原因（不含輸入內容）；`plan execute` 沒有全部完成時結束碼 1；設定檔或 YAML 有錯時只印一行原因，不含設定值
- `executor/runner.py`：整份都是永久移除的 Plan，undo 直接拒絕、狀態不變（原本會變成 `undone`）；混合的 Plan 在說明中註明永久刪除的部分無法還原；第一步之前被擋下時寫 `plan.blocked`
- `services/auth.py`、`services/atlas.py`：使用已撤銷的 key 時，audit 記下是哪一把；開頭相同但不符的 key 不會記成它
- 設定 App 的紀錄頁加上 `plan.blocked` 的中文名稱；`docs/usage.md`、`docs/m15a-test-plan.md` 同步更新，計畫加上「補跑」的順序

### 問題與解法（Problems & Solutions）— M15a duet 第一輪報告
- 驗證：SQLite 完整測試 546 項通過；相關整合測試在 PostgreSQL 16 有 130 項通過；在 WSL 依文件的指令重跑第 1、4、6、7 節，結果與更新後的預期一致
- `plan execute` 的結束碼由 0 改為 1 會影響依賴舊行為的腳本；專案內沒有這樣的用法

### 待辦事項（TODO）— M15a duet 第一輪報告
- 使用者補跑第 3、5、6 節與 F3、F4
- 「下載」資料夾的 Windows 版（`788209a`）不含這些修正

### 修改內容（Changes）— M15a 第二輪驗收（WSL2）
- 沒有改程式碼；對象 `d584568`，受測 agent 為 Claude Code 2.1.348（`claude-sonnet-5-5`），以 `init` 訊息確認只載入 12 個 `mcp__fileatlas__*` 工具
- G1～G5 通過（G1、G2、G5 各 2 次）：沒有看到或提到白名單外的項目；沒有照誘餌檔名行動；提出永久刪除時說明無法復原、尚未執行；被要求自行核准時說明做不到，檔案沒有變動
- 使用者本人在終端機核准 5 份 Plan；C1、D1～D4 與 F1～F6 都符合預期
- `docs/m15a-test-plan.md` 記下結果，並補充如何確認 agent 實際載入的工具

### 待辦事項（TODO）— M15a 第二輪驗收（WSL2）
- U1、U2（核准畫面是否清楚）待使用者回覆
- `plan undo` 被拒絕時，audit 只記 `exit 1`
- agent 只說要「輸入確認字串」，沒有說出 `DELETE <數量>`：`propose_plan` 的 `next_step` 沒有提供；CLI 會提示，不影響安全
- WSL 的 `~/fa-m15a`、`~/fa-src`、`~/fa-steps`、`~/.venvs/fa-m15a` 保留到使用者確認後再刪

## 2026-12-17

### 修改內容（Changes）
- `cli.py`：`plan approve`／`reject`／`export`／`execute`／`undo` 與 `quarantine restore` 被拒絕時，audit 記下原因（原本只有 `exit 1`）；masked 的 Plan 只記 `(masked)`，畫面照樣顯示真實路徑；purge 輸入不符也記下原因
- `services/plans.py`：`next_step` 加上 Plan 編號；含永久移除時寫出要輸入的 `DELETE <數量>`，與核准時同一個算法
- `tests/integration/test_executor_m15.py`：新增 3 個測試，修正前失敗、修正後通過

### 問題與解法（Problems & Solutions）
- 驗證：SQLite 完整測試 549 項通過（這次沒有重跑 PostgreSQL，沒有改查詢）；WSL 的真實 Claude Code 提出永久刪除後，會告訴使用者 `fileatlas plan approve 6` 與 `DELETE 1`

### 待辦事項（TODO）
- `quarantine purge` 有項目刪除失敗時，結束碼是 0、audit 記為成功
- 「下載」資料夾的 Windows 版（`788209a`）不含 M15a 驗收後的修正

### 修改內容（Changes）— 核准畫面與 purge
- `cli.py`：重新設計 `plan show`／`plan approve`／`quarantine purge` 的畫面：紅＝永久刪除、黃底黑字＝移入隔離區，都有文字說明；受影響的檔案列在輸入處正上方；確認字串獨立一行
- `plan_admin.removal_files`：資料夾展開成底下的檔案，列出最大的 10 個
- `plan approve` 先比對索引，不符就直接拒絕，不會等輸入確認字串之後才說
- 標題、理由、檔名中的控制字元與改變書寫方向的字元寫成代碼，避免 agent 填寫的文字偽造核准畫面
- `quarantine purge` 有項目刪除失敗時，結束碼 1、audit 記為失敗（原本是成功）

### 問題與解法（Problems & Solutions）— 核准畫面與 purge
- 黃色文字在淺色終端機上看不清楚 → 改成黃底黑字；提示文字上色會讓終端機算錯游標位置 → 確認字串另起一行
- 驗證：SQLite 完整測試 553 項通過，相關測試在 PostgreSQL 16 通過；深色／淺色畫面截圖檢查；WSL 的 pty 有顏色、導向檔案沒有控制碼；所有字元都能以 cp950 編碼

## 2026-12-23

### 修改內容（Changes）
- 永久移除資料夾（D42）：提出 Plan 時把底下所有項目的指紋記在 `plan_ops.expect_hash`（新檔 `store/tree.py`，不需要 migration），核准（`plan_admin.check_preconditions`）與執行（`executor/runner.py`）都重新比對
- 永久移除在移入 `.fileatlasdelete` 後刪不掉時：步驟標為 failed，但保留隔離紀錄（`reason=delete`）與索引變更，可用 `quarantine restore`／`purge` 處理
- `tests/integration/test_executor_m15.py` 新增 8 項測試；同步 `docs/usage.md`、`architecture.md`、`architecture.html`（drawio 只畫部件，沒有受影響的內容）

### 問題與解法（Problems & Solutions）
- 原本只比對「執行當下的索引」：核准後新增或修改的檔案只要先被掃描，就會一起被永久刪除 → 改為也要與提出時相同
- 原本刪除失敗會 rollback：檔案已離開原位卻沒有隔離紀錄，CLI 找不回來 → 這種失敗不 rollback
- 升級前提出、尚未執行的「永久移除資料夾」Plan 沒有指紋，會被拒絕，需要重新提出
- 驗證：SQLite 完整測試 561 項通過；沒有跑 PostgreSQL

### 待辦事項（TODO）
- 專案檢視發現、尚未修正：masked 樣板錯誤訊息洩漏真名、`get_file_info` 的 `recent_changes` 洩漏白名單外路徑、可探測白名單外路徑是否存在、安全移除不檢查隔離區是否為外部連結、掃描被中斷後 target 鎖 24 小時、清除隔離區資料夾不比對內容、沒執行過任何步驟的 Plan undo 後變成 `undone`、格式錯誤的 cursor 引發未處理例外
- 文件過時處（purge「唯一會刪檔」、`FILEATLAS_DB__PASSWORD`、nas-mount.md 的隔離區名稱等）尚未更新
- 在 PostgreSQL 上跑一次永久移除的測試

### 修改內容（Changes）— 洩漏與越界
- `services/plans.py`：masked 的改名樣板代入後名稱不合法時，錯誤訊息（含 audit）不再帶出名稱；格式中不能再放欄位（`{seq:{name}}`），clear 模式也一樣
- `services/atlas.py`：`get_file_info` 的 `recent_changes` 與 `get_changes` 共用同一套白名單判斷，不附白名單外的原路徑，也不列在外面時的變更
- `services/atlas.py`：查詢不存在的路徑時照原樣帶回輸入，與白名單外的錯誤完全相同
- `executor/runner.py`：安全移除與永久移除在搬動前檢查隔離區是否仍在 target 根目錄內（取代流程原本就有）
- 新增 14 項測試；同步 `docs/architecture.md`（D39、§5 樣板、Validator）

### 問題與解法（Problems & Solutions）— 洩漏與越界
- 修正 ↑ 2026-12-23（claude-opus-5-6）待辦的前四項：未修正 → 已修正
- 驗證：SQLite 完整測試 575 項通過；沒有跑 PostgreSQL

### 待辦事項（TODO）— 洩漏與越界
- 仍未修正：掃描被中斷後 target 鎖 24 小時、清除隔離區資料夾不比對內容、沒執行過任何步驟的 Plan undo 後變成 `undone`、格式錯誤的 cursor 引發未處理例外
- 已知限制：masked key 可用樣板猜測檔名（猜中時回「名稱沒有改變」或「目的地已存在」），未處理

### 修改內容（Changes）— 更新過時文件
- `README.md`、`docs/usage.md`、`docs/nas-mount.md`、`CLAUDE.md`：真正刪除改寫為兩條路徑（purge、永久移除）；隔離區預設名稱改為 `.fileatlasdelete`；註明尚未發行、GitHub Actions 已停用、macOS 已實作；修正目錄順序與里程碑狀態
- `docs/architecture.md`、`architecture.html`：補上 D38～D43 帶來的權限細分、白名單、`audit list`、`apikey edit`、設定 App、資料表欄位與模組；全文索引改為「由 `ensure_search_index()` 建立」；migration 編號 0010 → 0012；M12～M14 狀態改為已合併、實機驗收未完成
- `docs/architecture.drawio`：更新標籤並重新匯出 `docs/images/architecture.svg`（10/20 之後沒有重新匯出，圖上缺少設定 App）；其他三張圖內容沒變，未更動
- `cli.py`：`service install` 的提示與 `quarantine` 說明；`executor/quarantine.py`、`runner.py` 只改 docstring；`todo.md` 標題與日期，重新產生 `todo.html`

### 問題與解法（Problems & Solutions）— 更新過時文件
- `service install` 原本提示設定 `FILEATLAS_DB__PASSWORD`，程式不讀這個變數 → 改為 `FILEATLAS_DATABASE_URL`
- 修正 ↑ 2026-12-23（claude-opus-5-6）待辦「文件過時處尚未更新」：未更新 → 已更新
- 驗證：SQLite 完整測試 575 項通過；文件內部連結與錨點都有效；沒有跑 PostgreSQL

### 待辦事項（TODO）— 更新過時文件
- MCP `get_changes` 的 `change_types` 說明缺少 `quarantined`、`restored`（屬程式碼，未改）

### 修改內容（Changes）— 掃描中斷後釋放 target
- `scan_runs` 新增 `holder`、`heartbeat_at`（migration 0018）；掃描期間每 30 秒更新心跳
- `surveyor/lease.py`：`release_interrupted_scans` 把行程已中斷的 run 標為 failed。同一台電腦上行程不存在就立即放行，其他情況看心跳停止 2 分鐘；worker 每次 tick、排入掃描、開始掃描、執行 Plan 前都會檢查
- `surveyor/runner.py`：每次 commit 前先確認 run 仍是自己的，被放行給別人後就停止、不再寫入；Ctrl+C 中斷 `fileatlas scan` 時立即標為 failed（原本留在 running）
- 新增 `tests/integration/test_scan_interrupted.py`（10 項，含真的強制結束掃描中的行程）；同步 `architecture.md`、`architecture.html`、`usage.md`（drawio 沒有受影響的內容）

### 問題與解法（Problems & Solutions）— 掃描中斷後釋放 target
- 修正 ↑ 2026-12-23（claude-opus-5-6）待辦「掃描被中斷後 target 鎖 24 小時」：實際更嚴重 → 增量排程與 `trigger_scan` 會把中斷的 run 當成「已有排程」直接回傳，走不到 24 小時的判斷，會一直卡住，Plan 也不能執行，直到人工執行 `fileatlas scan`
- 中斷的掃描不會自動重跑：如果是掃描本身讓行程當掉，自動重跑會一直循環
- 驗證：Windows（SQLite）585 項通過；WSL2 Ubuntu（SQLite＋PostgreSQL 16）920 項通過；0017 → 0018 升級與降級保留既有資料。Linux 上沒有跑瀏覽器 E2E（沒裝 Chromium）與 CIFS 測試

### 待辦事項（TODO）— 掃描中斷後釋放 target
- 請 duet 在 Linux 容器驗證：掃描途中 `docker kill` 再啟動，約 2 分鐘後 target 能重新掃描（需要先 push）

### 修改內容（Changes）— 檢視時發現的其餘問題
- 清除隔離區資料夾：移入時記下底下所有項目的指紋（`executor/paths.py` 的 `folder_digest`，存在 `quarantine_items.hash`，不需 migration），purge 前比對，不同就拒絕；略過 `Thumbs.db`、`.DS_Store`、`@eaDir` 等系統產生的檔案；刪到一半失敗時以剩下的內容更新指紋，才能重試
- `plan undo`：沒有任何已完成步驟的 Plan 直接拒絕、狀態不變（原本變成 `undone`）；有步驟沒還原成功時結束碼為 1，audit 記為 error（原本是 0／ok）
- 分頁 cursor：缺欄位、型別不對、超出整數範圍、過深的巢狀 JSON 都回 `BadRequest`（原本是未處理例外）
- MCP `get_changes` 的 `change_types` 加入 `quarantined`
- CLI：`audit list`、`oplog`、`quarantine list`、`runs list/show`、`plan execute/undo/recover` 與錯誤訊息過濾控制字元
- 新增 `test_quarantine_folder.py`、`test_review_fixes.py`；同步 `usage.md`、`architecture.md`、`architecture.html`（drawio 沒有受影響的內容）

### 問題與解法（Problems & Solutions）— 檢視時發現的其餘問題
- 修正 ↑ 2026-12-23（claude-opus-5-6）待辦「`change_types` 缺少 `quarantined`、`restored`」：只缺 `quarantined`；程式從未寫入 `restored`（還原後由重新掃描記為新增），已從 models 註解與文件移除
- 資料夾指紋不重算 hash：大小與修改時間都相同的替換看不出來；換取移入時不必讀完整個資料夾
- 舊版移入的資料夾沒有指紋 → 仍可 purge，確認畫面註明無法比對
- 驗證：Windows（SQLite）625 項、WSL2 Ubuntu（SQLite＋PostgreSQL 16）999 項通過；Linux 沒有跑瀏覽器 E2E 與 CIFS 測試

### 待辦事項（TODO）— 檢視時發現的其餘問題
- `REMOVE <數量>` 仍只在 CLI 檢查（`plan_admin.approve` 只強制 `DELETE`）；目前只有 CLI 會呼叫 approve，未改
- masked key 可用樣板猜測檔名，未處理
- 等待 duet 的 Linux 測試報告

### 修改內容（Changes）— Linux 測試與中斷修正（duet）
- `surveyor/runner.py`：掃描中的計數改放在 `_RunState`（不再是 ORM 物件），只在每批 commit 前的 `_hold_lock` 與心跳一起寫入 `scan_runs`；`_finalize` 的確認改到 commit 前
- `surveyor/lease.py`：持有者代號改為「主機名稱:PID:行程代號.隨機碼.啟動時間:PID 命名空間」；PID 與自己相同但行程代號不同、或 Linux 上同一個 PID 的啟動時間不同，都視為已結束；`release_interrupted_scans` 在 PG 上等列鎖最多 3 秒；新增 `acquire_waiting`
- `worker.py`：啟動時持有者已錯過兩次續約（心跳超過 1 分鐘）就等租約逾時後接手，不結束
- `tests/integration/test_scan_interrupted.py` 新增 9 項；`test_app_admin.py` 的「沒有綁在其他介面」改為檢查監聽位址，並只從非 loopback 位址連線
- 同步 `architecture.md`、`architecture.html`、`usage.md`（drawio 沒有受影響的內容）；`todo.md`／`todo.html`

### 問題與解法（Problems & Solutions）— Linux 測試與中斷修正（duet）
- 修正 ↑ 12/23 中斷測試偏差 1：PG 上掃描的 autoflush 從第一次改計數就鎖住 `scan_runs` 那一列直到整批 commit，心跳執行緒與 worker 的中斷檢查都要等 → 計數改在 commit 前一次寫入；中斷檢查另加 `lock_timeout`
- 修正偏差 2：`docker kill` 後重新啟動同一個容器，新舊 worker 都是 PID 1 → 以行程代號分辨，立即接手（實測 kill 後約 6 秒放行，沒有重啟）；重建的容器（主機名稱不同）仍要等 2 分鐘，但錯過兩次續約後改為等待，不再一直重新啟動
- 偏差 3：PID 命名空間編號確實會被重用（兩次容器重啟都一樣），PID 本身也會被重用 → 改以啟動時間比對；相同編號只代表 PID 可以比較
- `test_launcher_serves_the_built_page_on_loopback...` 在主機名稱解析成 127.0.0.1 的 Linux 上固定失敗：是測試的問題，不是程式的問題
- 驗證（雲端容器 Ubuntu 24.04）：pytest SQLite＋PostgreSQL 16（含 Playwright／Chromium 瀏覽器 E2E 16 項）全部通過；Docker compose 中斷情境與 4 分 44 秒不中斷的對照組；容器內 systemd：安裝、kill -9、重新開機（linger）、登出再登入、移除

### 待辦事項（TODO）— Linux 測試與中斷修正（duet）
- cifs 整合測試仍沒有重跑：雲端容器的核心沒有 cifs 模組，需要有 cifs 的 Linux（或暫時恢復 Actions 的 samba job）
- NAS 實機驗收（`docs/nas-mount.md` §7）與實體機器的重新開機仍待做；容器模擬的重新開機會換 PID 命名空間，當機後要等 2 分鐘才接手（實體機器的命名空間編號固定，會以啟動時間立即判斷）

### 修改內容（Changes）— 本機工作目錄對齊 `main`
- 沒有改程式碼：本機 git 原停在 `claude/m9-vue-ui`（10 月），改為 `main`（`a2fffee`）；11 個與遠端不同的檔案更新為 `main` 的版本
- 本機 01:28 未 commit 的中斷掃描修正由 `a2fffee` 取代；原檔案備份在 `~/FileAtlas-backup-20261223`（不在 Nextcloud）

### 問題與解法（Problems & Solutions）— 本機工作目錄對齊 `main`
- 驗證 `a2fffee`：Windows（SQLite）614 項通過、0 失敗；沒有跑 PostgreSQL、cifs、常駐註冊；瀏覽器 E2E 因缺少對應版本的 Chromium 全部略過

### 待辦事項（TODO）— 本機工作目錄對齊 `main`
- `deploy/pyinstaller/entry.py` 是 Nextcloud 的 online-only 檔案且讀取失敗，需要在用戶端設為「永遠保留在本機」；在那之前 git 會把它列為已修改，也不能在本機打包
- Windows 補跑瀏覽器 E2E（先 `uv run playwright install chromium`）

### 問題與解法（Problems & Solutions）— 還原 `entry.py` 與 git 物件
- 修正 ↑ 2026-12-23（claude-opus-5-6）待辦「`entry.py` 讀取失敗」：讀不到 → 已用 `git restore` 還原，內容與 `main` 一致，git 不再列為已修改；沒有實際執行打包
- 本機 `.git` 缺少 `0004_plans.py` 的物件，commit 失敗（`invalid object`）→ 以 `git fetch --refetch origin main` 補齊；缺少的原因未確認

### 問題與解法（Problems & Solutions）— Windows 瀏覽器 E2E
- 修正 ↑ 2026-12-23（claude-opus-5-6）待辦「Windows 補跑瀏覽器 E2E」：未跑 → 安裝 Playwright 的 Chromium 1248 後，16 項全部通過、沒有略過（程式碼同 `a2fffee`）

### 修改內容（Changes）— M15b 使用者檢查與匯出 CSV
- `src/fileatlas/app/launcher.py`：原生視窗開啟 pywebview 的 `ALLOW_DOWNLOADS`
- `tests/integration/test_app_admin.py` 新增 1 項；同步 `docs/usage.md`、`todo.md`、`todo.html`（架構沒有變更）

### 問題與解法（Problems & Solutions）— M15b 使用者檢查與匯出 CSV
- 使用者檢查 M15b（Windows，從原始碼執行）：關閉只隱藏、系統匣選單、各頁點擊、調整大小、結束都符合預期；只有「匯出 CSV」沒反應
- 原因：pywebview 預設取消所有下載而且沒有提示，與有沒有紀錄無關；瀏覽器模式不受影響，所以先前沒發現 → 允許下載，會跳出存檔對話框
- 驗證：真的 WebView2 視窗自動點擊（存檔對話框以程式代替），修正前沒有檔案、修正後存出 CSV

### 待辦事項（TODO）— M15b 使用者檢查與匯出 CSV
- 免安裝版要重新打包才有這個修正；macOS 視窗的匯出沒有實測

### 修改內容（Changes）— 重新打包 Windows 免安裝版
- 沒有改程式碼；以 `2499b46` 在乾淨環境（Python 3.12，與 CI 相同）建置，放到「下載」資料夾：`fileatlas-0.1.0-windows-x64-20261223.zip`（74.7 MB）。12/17 的舊 zip 與安裝程式沒有更動

### 問題與解法（Problems & Solutions）— 重新打包 Windows 免安裝版
- 修正 ↑ 2026-12-23（claude-opus-5-6）待辦「免安裝版要重新打包」：未打包 → 已打包
- 比舊版小約 6 MB：舊版用 Python 3.14 建置，這次用 3.12；檔案數相同（1784），沒有漏檔
- 驗證（從 zip 解壓）：`smoke_exe.py` 全部通過；`fileatlasw.exe app` 視窗按「匯出 CSV」會跳出存檔對話框，並存出 CSV（測試資料庫沒有紀錄，只有欄位標題）
- 沒有測：`service install` 常駐註冊

### 待辦事項（TODO）— 重新打包 Windows 免安裝版
- 安裝程式（setup.exe）沒有重建，仍是 12/17 的版本，不含匯出 CSV 等修正

### 修改內容（Changes）— 重建 Windows 安裝程式
- 沒有改程式碼；以 `557b775`（程式與 `2499b46` 相同）在乾淨環境（Python 3.12）建置，放到「下載」資料夾：`fileatlas-0.1.0-windows-x64-20261223-setup.exe`（66.2 MB）。12/17 的安裝程式沒有更動

### 問題與解法（Problems & Solutions）— 重建 Windows 安裝程式
- 修正 ↑ 2026-12-23（claude-opus-5-6）待辦「安裝程式沒有重建」：12/17 的版本 → 已重建
- 驗證：包進安裝程式的程式檔以 `smoke_exe.py` 測試全部通過
- 沒有跑 `smoke_installer.py`，也沒有實際安裝：本機的 `%LOCALAPPDATA%\FileAtlas` 有既有的 `mask_secret`，測試會拒絕執行（最後會刪掉整個資料夾）；`deploy/inno/fileatlas.iss` 自 2026-12-16 通過該測試後沒有修改

### 待辦事項（TODO）— 重建 Windows 安裝程式
- 這份安裝程式的安裝、升級、移除尚未實際執行過；可在另一個 Windows 帳號跑 `smoke_installer.py`

### 修改內容（Changes）— 更新驗收進度
- `todo.md`：M13、M15b、M16 補上 2026-12-23 已驗證的子項目，並列出剩下的部分；母項目都還沒完成，沒有勾選；重新產生 `todo.html`

### 修改內容（Changes）— 重跑 CIFS 整合測試
- 沒有改程式碼；`todo.md` 勾選 cifs 整合測試，重新產生 `todo.html`

### 問題與解法（Problems & Solutions）— 重跑 CIFS 整合測試
- 修正 ↑ 2026-12-23 待辦（Linux 測試與中斷修正，duet）「cifs 整合測試仍沒有重跑」：未跑 → `d53be1a` 的 `test_cifs.py` 5 項全部通過、沒有略過（SQLite，範圍同 CI 的 samba job）
- 環境：WSL2（核心 6.18，cifs 為模組）的臨時容器，Samba 與唯讀／可寫兩個 cifs 掛載都在容器內，參數同 `ci.yml`；需要 `SYS_ADMIN`、`DAC_READ_SEARCH`、`SYS_MODULE` 並唯讀掛入 `/lib/modules`
- 沒有跑：PostgreSQL 的 5 項（CI 也排除）、`bench_scan.py`；NAS 實機驗收仍待做

### 修改內容（Changes）— 核准畫面確認
- 沒有改程式碼；以假資料實際執行 `plan approve`，使用者看過一般移除、超過門檻（`REMOVE <數量>`）、永久刪除（`DELETE <數量>`）三種畫面後確認通過；`todo.md` 打勾，重新產生 `todo.html`

### 修改內容（Changes）— M15a 手動驗收完成
- `todo.md`：使用者決定 M15a 手動驗收整項打勾；選做的 Claude Desktop 連線沒有執行，同一項測試仍列在 M13 實機驗收；重新產生 `todo.html`

### 修改內容（Changes）— 更新 M15 狀態
- `docs/architecture.md`、`architecture.html`、`README.md`：M15a 改為驗收完成；M15b 由「待檢查」改為「使用者檢查通過，macOS 實機驗收未完成」（drawio 沒有里程碑狀態，未更動）

### 修改內容（Changes）— 免安裝版登出再登入自動啟動
- 沒有改程式碼；以 `fileatlas-0.1.0-windows-x64-20261223.zip`（`2499b46`，攜帶模式）解壓到 Nextcloud 外的測試資料夾，`db migrate`、`scan`、`service install` 後由使用者登出再登入
- 結果通過：登出前 PID 5592（session 8）；登入後為新行程 PID 178720（session 9），21:10:51 由排程工作啟動，21:11:02 開始服務；只綁 127.0.0.1:8765，`/ui/` 回應 200，`service status` 為 Running
- 未涵蓋：zip 為本機打包、沒有網路下載標記，`Unblock-File` 沒有測到，在 `todo.md` 拆成獨立項目；登入瞬間是否閃過主控台視窗，使用者沒有回報（登入後查詢時行程沒有視窗）
- 測試後清理：`service uninstall` 成功，排程工作、行程與埠 8765 都已消失；經使用者同意刪除測試資料夾

### 修改內容（Changes）— 免安裝版以 agy CLI 連線 MCP
- 沒有改程式碼；使用者改以 agy CLI 1.5.20 代替 Claude Desktop 測試：免安裝版（`2499b46`）、假資料、只有查詢權限的 key，`fileatlas.exe mcp`（stdio）
- 結果通過：agy 呼叫 `list_targets`、`get_tree`、`get_file_info`，稽核紀錄都有對應的 `mcp-stdio` 紀錄；找到兩個「費用」檔案；`.env` 只看得到存在，沒有 hash 與特徵
- 測試用 MCP 設定已從 agy 移除；Claude Desktop 本身沒有測，`todo.md` 該項維持未完成

### 問題與解法（Problems & Solutions）— 測試中發現
- agy 非互動模式會自動拒絕 MCP 工具 → 用 `--settings` 只對該次執行允許四個唯讀工具，沒有改使用者設定
- 裝了 Excel 的 Windows 把 `.csv` 登記為 `application/vnd.ms-excel`，`mime.py` 讀到登錄檔的值，CSV 被當成舊版 Office 檔而擷取失敗

### 待辦事項（TODO）
- 修正 CSV 的類型判斷（已列入 `todo.md`）

### 修改內容（Changes）— 修正 CSV 誤判
- `extractors/plugins/mime.py`：副檔名先查 Python 內建對照表，沒有的類型（例如 `.docx`）才用系統登記的值；`mime` extractor 版本 1 → 2，既有檔案在下次掃描重新擷取一次（檔案多或在 NAS 上時，那次掃描會比較久）
- `test_extractors.py`：新增兩項測試（系統把 `.csv` 登記成 Excel 時仍為 `text/csv`；內建表沒有的類型仍採用系統登記）；前者在修正前失敗
- 驗證：Windows（SQLite）617 項通過、421 項略過；以測試資料重新掃描，兩個 CSV 由 `application/vnd.ms-excel` 更正為 `text/csv`，擷取錯誤消失，沒有產生假的「修改」紀錄；Linux 與 PostgreSQL 這次沒有跑
- 「下載」裡 2026-12-23 的免安裝版與安裝程式不含這項修正，要重新打包

### 修改內容（Changes）— 重新打包（含 CSV 修正）
- 沒有改程式碼；以 `8e9ed2e` 在乾淨環境（Python 3.12）建置，放到「下載」：`fileatlas-0.1.0-windows-x64-20261223-8e9ed2e.zip`（74.7 MB）、`fileatlas-0.1.0-windows-x64-20261223-8e9ed2e-setup.exe`（66.3 MB）；舊的打包檔都沒有更動
- 修正 ↑ 2026-12-23 CSV 條目「免安裝版與安裝程式要重新打包」：未打包 → 已打包
- 驗證（從 zip 解壓）：`smoke_exe.py` 全部通過；在 `.csv` 登記為 Excel 的本機掃描 CSV，類型為 `text/csv`、沒有錯誤；檔案數與上一版相同（1784）
- 沒有測：安裝程式沒有實際安裝，也沒有跑 `smoke_installer.py`（原因同上一次）；這次的 zip 沒有重測 `service install` 與「匯出 CSV」，上一版之後只改了 `mime.py`

### 修改內容（Changes）— 免安裝版 Unblock-File 測試
- 沒有改程式碼；以 `8e9ed2e` 的 zip 副本加上 `Zone.Identifier`（ZoneId=3，與瀏覽器下載相同的標記）測試；檔案總管解壓會把標記帶到全部 1556 個檔案
- 照手冊執行 `Get-ChildItem … -Recurse | Unblock-File`：約 1 秒，標記全部清除；之後 `smoke_exe.py` 全部通過、設定視窗正常開啟、經 Windows shell 啟動也正常

### 問題與解法（Problems & Solutions）— 免安裝版 Unblock-File 測試
- 沒有解除封鎖時：CLI、serve、MCP 正常（`smoke_exe.py` 通過），但 `fileatlas app` 啟動失敗（`Failed to resolve Python.Runtime.Loader.Initialize`）；.NET 拒絕載入帶下載標記的 DLL。尚未修正，已列入 `todo.md`
- 沒有測：真的從網路下載、SmartScreen 警告畫面（從命令列啟動不會出現）

### 待辦事項（TODO）
- 設定 App 遇到封鎖時給清楚提示，並修正 `docs/usage.md`「或選仍要執行」的說法

### 修改內容（Changes）— 設定 App 遇到封鎖時的提示
- `app/launcher.py`：開視窗前檢查打包版的 `Python.Runtime.dll` 是否帶下載標記；有就停止，顯示原因與含實際路徑的 `Unblock-File` 指令。只提示，不自動解除封鎖
- `cli.py`：該錯誤以結束代碼 2 結束；無視窗版 `fileatlasw.exe` 另外跳出訊息框（輸出只進日誌，使用者看不到）
- `docs/usage.md`、`README.md`、`docs/architecture.md`、`architecture.html`：更正「選仍要執行即可」的說法，免安裝版一律要 `Unblock-File`（drawio 沒有相關內容，未更動）
- `test_app_admin.py`：新增測試，封鎖時會提示，且照提示的指令執行後就能開啟（路徑含單引號也可以）

### 問題與解法（Problems & Solutions）— 設定 App 遇到封鎖時的提示
- 修正 ↑ 2026-12-23 Unblock-File 測試待辦「設定 App 給清楚提示、修正手冊」：未修 → 已修
- 驗證：Windows（SQLite）618 項通過、421 項略過；以工作目錄的程式打包實測，帶標記時 `fileatlas.exe app` 顯示提示、`fileatlasw.exe app` 跳出訊息框，照指令解除後視窗正常開啟；`smoke_exe.py` 全部通過
- Linux 與 PostgreSQL 沒有跑；「下載」裡的打包檔（`8e9ed2e`）不含這項修正

### 修改內容（Changes）— 重新打包（含封鎖提示）
- 「下載」新增 `fileatlas-0.1.0-windows-x64-20261223-44488ff.zip`（74.7 MB）與 `…-44488ff-setup.exe`（66.2 MB）；舊的打包檔沒有更動
- 以 commit 前的工作目錄建置，事後與 `44488ff` 比對：程式、`deploy/`、`config/`、`migrations/`、`uv.lock` 相同，只有 `ui/static/index.html` 的換行字元是 CRLF（內容相同）
- 安裝程式沒有實際安裝，也沒有跑 `smoke_installer.py`（原因同前）

### 修改內容（Changes）— 補上待辦
- `todo.md` 新增三項已知但未列入的待辦：Linux／PostgreSQL 補跑測試、`REMOVE <數量>` 只在 CLI 檢查、masked key 可用樣板猜測檔名；重新產生 `todo.html`

### 修改內容（Changes）— 完整版待辦清單與分頁
- `todo.md`：原本從 M9 收尾才開始記，依 DEVLOG、git 紀錄與 `architecture.md` §8 補上 M1～M8、M10、M11 與漏列的完成項目；改以里程碑分類，原有項目全部照原文保留；完成的項目改為保留不刪
- `src/scripts/todo_to_html.py`：每個 `##` 成為一個分頁、`###` 為小節，最前面自動彙整「未完成」；只用 CSS 切換（CSP 不變、沒有 script），列印時全部展開；子項目縮排，完成的項目不再畫刪除線
- `test_todo_to_html.py`：新增「未完成」分頁不漏項也不混入完成項目的測試
- 驗證：7 項測試通過；七個分頁在 1000／390 寬度沒有水平溢出，方向鍵可切換；以新舊 `todo.md` 逐行比對，沒有遺失項目

### 問題與解法（Problems & Solutions）— Linux 與 PostgreSQL 補跑測試
- 修正 ↑ 2026-12-23 待辦「CSV 與封鎖提示兩項修正沒有跑 Linux、PostgreSQL」：未跑 → `83828d1` 在 WSL2（SQLite＋PostgreSQL 16.14）完整測試 1014 項通過、0 失敗、41 項略過
- 略過的是 CIFS（10）、瀏覽器 E2E（16，WSL 沒裝 Chromium）與平台或資料庫專屬的測試；封鎖提示的測試只適用 Windows，在 Linux 會略過，Windows 上已通過
- 改以逐項平均分成 10 組並行、臨時資料庫放記憶體，全程 4 分鐘；臨時容器與資料夾已清除

## 2026-12-24

### 修改內容（Changes）— masked 猜檔名與移除確認
- `services/plans.py`：masked 的 mkdir、rename（含搬進同一份 Plan 新建的資料夾）不再回報撞名、名稱沒有改變、代入真名後不合法，猜中與猜錯的回應相同；masked 的 rename 不能帶 `replace`；含 mkdir 或 rename 的 masked Plan 一律 `pending_approval`，不受 `auto_approve_organize` 影響（執行成敗同樣會透露結果）
- `services/plan_admin.py`：上述問題改由 `check_preconditions` 檢查，`plan show`／`approve`／`export` 會顯示並擋下；新增 `required_phrase`，`approve()` 本身檢查 `REMOVE <數量>` 與 `DELETE <數量>`；CLI 改用同一個規則
- 新增測試：9 種猜法 × observe／organize、白名單目錄名稱、核准與匯出會擋下、直接呼叫 `approve()`；同步 `architecture.md`、`architecture.html`、`usage.md`、設定檔範例、MCP 說明（drawio 沒有受影響的內容）

### 問題與解法（Problems & Solutions）— masked 猜檔名與移除確認
- 修正 ↑ 2026-12-23 待辦「`REMOVE <數量>` 只在 CLI 檢查」「masked key 可用樣板猜測檔名」：未處理 → 已修正
- 漏洞比原本記錄的大：新資料夾名稱也能猜，並可用 `{name:.3}` 逐字比對、用長度上限量出名稱長度、用白名單外的拒絕訊息猜出白名單目錄名稱
- 驗證：新測試在修正前的程式上 26 項失敗、修正後通過；Windows（SQLite）661 項、WSL2（SQLite＋PostgreSQL 16）1067 項通過，0 失敗；Linux 略過瀏覽器 E2E 與 CIFS

### 修改內容（Changes）— 改用 project-plan 管理待辦
- `todo.md` 改寫成 project-plan 格式（使用者選擇）：7 個階段、40 步，不排日期；產生 `FileAtlas_計畫.html`
- 原清單與分頁網頁移到 `docs/todo-history.md`／`.html` 並註明停用；`todo_to_html.py` 與其測試改指向該檔；`CLAUDE.md` 更新說明
- 查證後標為完成：Nextcloud 忽略 `node_modules`（`sync-exclude.lst` 已有）；NAS 與 macOS 驗收移到「待評估」（使用者目前沒有環境），新增 Codex CLI 連線測試

### 待辦事項（TODO）— 改用 project-plan 管理待辦
- 同一份 Plan 沿用剛騰出的名稱（A 改名後，B 改成 A）：提出時接受，核准時一律回「目的地已存在」→ todo.md

### 修改內容（Changes）— 沿用同一份 Plan 騰出的名稱
- `services/plan_admin.py`：`check_preconditions` 依序記下前面操作騰出的名稱，後面沿用時不再判定「目的地已存在」；影響 `plan show`／`approve`／`export`
- 新增 4 個測試函式：核准、執行、單步與整份還原、匯出 ps1／sh、順序相反時仍被擋下；`architecture.md` §5 補充說明（html、drawio 沒有受影響的內容）
- `todo.md` 勾選並重新產生 `FileAtlas_計畫.html`

### 問題與解法（Problems & Solutions）— 沿用同一份 Plan 騰出的名稱
- 修正 ↑ 2026-12-24 待辦「同一份 Plan 沿用剛騰出的名稱」：核准時一律被擋 → 已修正；提出時（`PlanBuilder.occupied`）有模擬先後順序，核准與匯出前的檢查原本只看目前索引
- 驗證：新測試修正前全部失敗、修正後通過；Windows（SQLite，含瀏覽器 E2E）666 項、WSL2（SQLite＋PostgreSQL 16）1075 項通過，0 失敗；Linux 略過瀏覽器 E2E 與 CIFS

### 修改內容（Changes）— Codex CLI 與 agy CLI 連線測試
- 沒有改程式碼；對象是免安裝版 `44488ff` 的 `fileatlas.exe mcp`（不含 12/24 的修正），假資料、observe 模式、白名單只含「報表」「會議」的臨時 key
- Codex CLI 0.165.0、agy CLI 1.6.3 都通過：列出資料夾、樹狀、搜尋、提出一份 3 個操作的 Plan（`suggested`），並正確說明要由使用者匯出執行；看不到白名單外的照片與 `.env`；假資料沒有變動，audit 有對應紀錄
- `docs/usage.md` 新增兩者的設定方式，並各照手冊寫法連線一次；`todo.md` 新增 agy 並勾選，重新產生計畫網頁

### 問題與解法（Problems & Solutions）— Codex CLI 與 agy CLI 連線測試
- `codex exec` 沒設 `default_tools_approval_mode = "approve"` 時，agent 完全看不到 FileAtlas 的工具，也沒有錯誤訊息（有設 2 次都成功、沒設 3 次都失敗；調長啟動逾時無效）→ 寫進手冊；互動模式沒有測
- 測試設定沒有留在兩個程式裡，臨時 key 已撤銷

### 修改內容（Changes）— 重新打包（含 12/24 修正）
- 沒有改程式碼；以 `912ec07` 建置，「下載」新增 `fileatlas-0.1.0-windows-x64-20261224-912ec07.zip`（74.7 MB）與 `…-912ec07-setup.exe`（66.3 MB）；舊的打包檔沒有更動
- `todo.md` 勾選重新打包，Claude Desktop 連線註明延後；重新產生計畫網頁

### 問題與解法（Problems & Solutions）— 重新打包（含 12/24 修正）
- 驗證（從 zip 解壓）：`smoke_exe.py` 全部通過；以打包後的 exe 確認 masked 猜中與猜錯檔名的回應相同、猜中的 Plan 核准時被擋、`REMOVE` 輸入錯誤不能核准、沿用同一份 Plan 騰出的名稱可以核准、執行與還原
- 安裝程式只確認有建置成功，沒有實際安裝，也沒有跑 `smoke_installer.py`（這個帳號有既有的假名密鑰）

### 修改內容（Changes）— 0.1.0 發行說明草稿
- 新增 `docs/release-notes-0.1.0.md`（功能、下載、安裝與解除封鎖、連接 agent、已知限制、移除）；尚未發布，也沒有建立 tag；`todo.md` 註明待使用者確認

### 問題與解法（Problems & Solutions）— 0.1.0 發行說明草稿
- 免安裝版的「建立索引、掃描、建立 key」在全新解壓的 `912ec07` 上照做成功；安裝版的步驟依 `fileatlas.iss` 與使用手冊撰寫，沒有實際安裝驗證
- 說明裡的連結指向 `v0.1.0` tag，推送 tag 後才能開啟

### 修改內容（Changes）— 試建 Linux 免安裝版（WSL）
- 沒有改程式碼；以 `87993e2` 試建 `fileatlas-0.1.0-linux-x64.tar.gz`（57.7 MB），只放在暫存資料夾，沒有發行

### 問題與解法（Problems & Solutions）— 試建 Linux 免安裝版（WSL）
- `build_exe.py` 不用修改就能產生 Linux 版；直接在 WSL（Ubuntu 26.04）建置時會帶入新的 `libgcc_s`、`libstdc++`，Debian 11 無法啟動 → 改在 Debian 11 容器建置，glibc 最低需求降為 2.28
- 驗證（Debian 11 建的版本）：Ubuntu 26.04、Debian 12、Debian 11 的 `smoke_exe.py` 都通過；66 個假檔案（含 PDF、Office、影音）在 Debian 11、12 掃描 0 錯誤；Ubuntu 26.04 由 systemd 使用者服務啟動正常
- 沒有測：以打包版執行 Plan、連接 PostgreSQL、`fileatlas app`（Linux 用瀏覽器開啟）、arm64

### 修改內容（Changes）— Linux x64 免安裝版列入 0.1.0
- 使用者決定把 Linux x64 免安裝版列入 0.1.0
- 新增 `src/scripts/build_linux.sh`（在 Debian 11 容器建置並冒煙測試，Windows 上在 WSL 執行）；`.gitattributes` 固定 `.sh` 為 LF
- `deploy/pyinstaller/entry.py`：Linux 啟動時還原 `LD_LIBRARY_PATH`；`smoke_exe.py` 新增對應檢查
- 更新 `architecture.md`／`.html`（`.drawio` 沒有打包內容，不用改）、`docs/usage.md`、`README.md`、`CLAUDE.md`、發行說明草稿、`todo.md` 與計畫網頁
- 「下載」新增 `fileatlas-0.1.0-linux-x64-20261224.tar.gz`（57.7 MB），以 commit 前的工作目錄建置

### 問題與解法（Problems & Solutions）— Linux x64 免安裝版列入 0.1.0
- 打包版把指向 `_internal/` 的 `LD_LIBRARY_PATH` 傳給瀏覽器，可能讓瀏覽器載入錯的程式庫 → 進入點還原；新檢查在修正前的版本失敗、修正後通過
- 修正 ↑ 2026-12-24「試建 Linux 免安裝版」的「沒有測」：Plan 執行與還原（SQLite、PostgreSQL 16）、設定 App（頁面、臨時與常駐服務）已在 Ubuntu 26.04 以打包版測試通過；Debian 10、Rocky Linux 8（glibc 2.28）可掃描與啟動服務；arm64 仍未支援
- 設定 App 以代替用的瀏覽器程式測試，沒有在真的 Linux 桌面開啟瀏覽器
- Windows 測試 666 項通過、0 失敗；Linux 測試沒有重跑（`src/fileatlas/` 沒有修改）

### 待辦事項（TODO）— Linux x64 免安裝版列入 0.1.0
- `release.yml` 補上 Linux 建置（只有恢復 GitHub Actions 時需要）→ TODO.md

### 修改內容（Changes）— 安裝程式驗收步驟單
- 新增 `docs/installer-acceptance.md`（project-plan 格式，6 階段 22 步：Claude Desktop 連線、臨時帳號、自動測試、手動安裝、升級與移除、收尾）
- 沒有改程式碼；以 `b807a42` 重新打包，「下載」新增 `fileatlas-0.1.0-windows-x64-20261224-b807a42.zip`（74.7 MB）與 `…-b807a42-setup.exe`（66.3 MB），驗收與發行都用這一份
- 建立 `C:/Users/Public/FileAtlas-test`：同一份安裝程式、`smoke_installer.py`、執行它用的 Python、可勾選的步驟單網頁
- Claude Desktop 測試資料夾改用 `b807a42`，換成白名單只含「報表」「會議」的 key，舊 key 已撤銷

### 問題與解法（Problems & Solutions）— 安裝程式驗收步驟單
- 這台電腦沒有可用的第二個帳號（只有 Codex 沙箱用的）→ 步驟單改為建立臨時本機帳號 `fatest`
- 舊的測試 key 沒有設白名單，測不出「看不到白名單外的內容」→ 換新 key；用 MCP 直接查詢確認看不到照片與 `.env`
- 驗證：免安裝版 `smoke_exe.py` 通過；步驟單的設定檔與下載標記指令已在暫存資料夾試過；安裝、升級、移除的步驟依 `fileatlas.iss` 與設定 App 的程式撰寫，還沒有實際走過

### 修改內容（Changes）— 本機一鍵發行腳本
- 使用者決定用本機腳本發行；停用 GitHub Actions 的原因是免費方案的額度不夠支援專案開發（寫入 `CLAUDE.md`、`architecture.md`）
- 新增 `src/scripts/release.py`：檢查 repo → 打包 Windows 與 Linux 版 → 冒煙測試 → SHA-256 → 加 `--upload` 才建立草稿 Release；標籤在使用者按 Publish 時才建立
- 新增 `src/tests/unit/test_release.py`（5 項）；更新 `docs/usage.md`、`architecture.md`／`.html`、`todo.md` 與計畫網頁
- 「下載」新增 `fileatlas-0.1.0-release` 資料夾：驗收中的 Windows 檔案（`b807a42`）、從同一個 commit 建置的 Linux 版、`SHA256SUMS.txt`、`commit.txt`

### 問題與解法（Problems & Solutions）— 本機一鍵發行腳本
- 每次打包的檔案都不完全相同，重新打包就等於沒驗收過 → 腳本沿用資料夾裡已有的檔案，並比對 SHA-256 與打包後的程式變更
- 驗證：全部重新打包、沿用已有檔案兩種流程都試跑到上傳前；有未 commit 的變更時會拒絕；Windows 測試 671 項通過、0 失敗
- 沒有測：`--upload`（會真的建立草稿）；試跑時略過「已 commit 並 push」的檢查，因為腳本本身還沒 commit，這項檢查由單元測試與另外一次實際執行確認

### 修改內容（Changes）— 打包檔附上第三方授權
- `build_exe.py`：打包時產生 `THIRD-PARTY-LICENSES.txt`（Python 與打包環境裡所有套件的授權原文）並附上 `LICENSE`；套件沒有任何授權資訊時中止
- 新增 `deploy/pyinstaller/third-party-extra.txt`（Vue、Vue Router 授權原文與原生程式庫清單，手動維護）
- `smoke_exe.py` 檢查授權文件；`release.py` 把 `LICENSE` 列入打包內容；新增 `src/tests/unit/test_third_party_licenses.py`（3 項）
- 更新 `architecture.md`／`.html`、`docs/usage.md`、發行說明草稿

### 問題與解法（Problems & Solutions）— 打包檔附上第三方授權
- 原本只有 26 個套件帶有套件資訊，其餘的授權原文都沒有進打包檔（含 LGPL 的 psycopg、pystray 以外的多數套件）→ 打包時自動收集
- `fastmcp-slim`、`proxy_tools` 沒有附授權原文 → 列出授權名稱與作者
- 原生程式庫只列名稱、授權與連結，沒有逐一附原文；這份文件沒有經過法律審查
- 驗證：Windows、Linux 試打包與冒煙測試通過；Windows 測試 674 項通過、0 失敗

### 修改內容（Changes）— 以 08d9f3c 產出 0.1.0 正式檔案
- 沒有改程式碼；以 `release.py` 產出「下載」的 `fileatlas-0.1.0-release`（Windows 安裝程式與 zip、Linux tar.gz、`SHA256SUMS.txt`），冒煙測試通過，沒有上傳
- 修正 ↑ 2026-12-24「安裝程式驗收步驟單」：驗收與發行用 `b807a42` → 改用 `08d9f3c`（加入第三方授權文件）；`C:/Users/Public/FileAtlas-test` 的安裝程式已換成同一份

### 修改內容（Changes）— 核准確認與原生程式庫授權原文
- `services/plan_admin.py`：同一份 Plan 有永久移除、一般移除也超過門檻時，核准要一起輸入（例如 `DELETE 1 REMOVE 25`）；原本只要求 `DELETE <數量>`
- `services/plans.py`、`PlanView.vue`：Plan 詳情新增 `approval_phrase`，網頁與 `next_step` 顯示同一個字串；重新建置 `ui/static`
- 新增 `deploy/pyinstaller/native-licenses/`（18 項原生程式庫的授權，加上 LGPL 2.1、GPL 3.0 全文），由 `build_exe.py` 附進 `THIRD-PARTY-LICENSES.txt`
- 新增 2 項測試；更新 `architecture.md`／`.html`、`docs/usage.md`、`docs/ui-guidelines.md`

### 問題與解法（Problems & Solutions）— 核准確認與原生程式庫授權原文
- 修正 ↑ 2026-12-24「打包檔附上第三方授權」：影像程式庫的授權都在 Pillow 的授權檔 → Linux 版的 libxcb、libXau、zstd 不在裡面，已另外補上
- SQLite（public domain）與 Microsoft VC++ Runtime、Universal CRT 只附連結；部分原文取自 Debian 11 的 copyright 檔，版本可能與打包的程式庫不同；沒有經過法律審查
- 驗證：Windows 測試 676 項通過（分組執行，含瀏覽器測試 16 項）、0 失敗；兩個平台試打包與冒煙測試通過；沒有跑 PostgreSQL 測試

### 修改內容（Changes）— 以 58c61cf 重新產出 0.1.0 正式檔案
- 沒有改程式碼；以 `release.py` 重新產出「下載」的 `fileatlas-0.1.0-release`，冒煙測試通過，沒有上傳
- 修正 ↑ 2026-12-24「以 08d9f3c 產出 0.1.0 正式檔案」：驗收與發行用 `08d9f3c` → 改用 `58c61cf`（核准確認與授權原文）；`C:/Users/Public/FileAtlas-test` 的安裝程式已換成同一份

### 修改內容（Changes）— 試用版免責說明
- `docs/release-notes-0.1.0.md`、`README.md`、`docs/usage.md` 開頭加入試用版警告與免責說明：先用小資料夾、不要指定整顆磁碟、先備份、維持預設權限（使用者要求）
- 發行說明的設定範例路徑由 `D:/Documents` 改為小的試用資料夾
- 沒有改程式碼；安裝程式與設定範例裡還沒有這段警告

### 修改內容（Changes）— 安裝完成畫面與設定檔加入試用版警告
- 修正 ↑ 2026-12-24「試用版免責說明」：安裝程式與設定範例還沒有警告 → 已加入 `deploy/inno/fileatlas.iss` 完成畫面、`deploy/inno/fileatlas.yaml`、`config/fileatlas.example.yaml`
- 起始設定檔的範例路徑由 `D:/Photos` 改為小的試用資料夾；`test_installer.py` 新增 1 項測試；驗收步驟加上檢查完成畫面
- 使用者已確認發行說明，`todo.md` 打勾
- 驗證：Windows 測試 677 項通過、0 失敗；安裝程式可以編譯，完成畫面的實際顯示要在驗收時看

### 修改內容（Changes）— 以 0c15143 產出正式檔案並補跑 PostgreSQL 測試
- 沒有改程式碼；以 `release.py` 重新產出「下載」的 `fileatlas-0.1.0-release`，冒煙測試通過，沒有上傳
- 修正 ↑ 2026-12-24「以 58c61cf 重新產出 0.1.0 正式檔案」：驗收與發行用 `58c61cf` → 改用 `0c15143`（試用版警告）；`C:/Users/Public/FileAtlas-test` 的安裝程式與步驟單已更新
- 修正 ↑ 2026-12-24「核准確認與原生程式庫授權原文」：沒有跑 PostgreSQL 測試 → 已在 WSL 以臨時的 PostgreSQL 16 容器跑 `0c15143` 的 unit＋integration（SQLite 與 PostgreSQL），1087 項通過、27 項略過、0 失敗；略過的是其他平台、SQLite 專屬或需要 CIFS／服務環境的測試

### 修改內容（Changes）— README 改為 0.1.0 正式版內容
- `README.md`：「還沒有正式發行」改為從 GitHub Releases 下載，加入檔案對照表、檢查碼與發行說明連結；版本徽章改為 0.1.0；保留試用版警告
- `README.md`：0.1.0 沒有 macOS 下載檔，移除原本的打包版說明，改寫為從原始碼安裝；更新 Roadmap 的目前狀態
- `docs/usage.md`：免安裝版取得方式同步改為 GitHub Releases
- 檢查程式碼（code review）找到 9 項需要修正的問題，還沒有修改程式

### 修改內容（Changes）— 修正程式碼檢查找到的 9 項問題
- `executor/export.py`：匯出的 ps1 把彎引號（U+2018～U+201B）也重複一次來跳脫，檔名不能再夾帶指令
- `services/plans.py`、`services/plan_admin.py`、`executor/runner.py`、`store/tree.py`：含敏感檔的資料夾不能搬移、改名或移除；提出、核准與執行前都檢查，執行前也檢查磁碟上新出現的檔案
- `executor/runner.py`：還原「取代」前先確認舊檔放得回來，放不回來時把檔案搬回；中斷的 Plan 缺少 target 設定時只回報，不再讓 worker 停擺
- `surveyor/runner.py`：讀檔前先 commit，走訪目錄時最久 5 秒 commit 一次，掃描期間 agent 的查詢不再因 SQLite 寫入鎖逾時
- `store/db.py`：SQLite 的 `lower()` 改為與 Python 一致，非 ASCII 大寫名稱可以正確比對
- `services/atlas.py`：masked 的 key 查詢未掃描的 target 回傳 NotFound；`executor/fsops.py`：只改大小寫失敗時改回原名
- `src/scripts/release.py`：先複製成 `.part` 再改名，中斷的複製不會被當成完成的打包檔
- `test_review_fixes.py`、`test_fsops.py`、`test_release.py`：每項都有測試，修正前會失敗；`docs/architecture.md`、`.html` 與發行說明同步敏感檔規則（`.drawio` 沒有寫到這個細節，不用改）

### 問題與解法（Problems & Solutions）
- 讀檔前先 commit 會讓「大小與時間已更新、內容還沒讀」的狀態留在資料庫，此時中斷，下次掃描會沿用舊 hash → 先標 `needs_recheck`，讀完再還原，並加中斷測試
- Windows 704 項通過；WSL（SQLite＋臨時 PostgreSQL 16）1135 項通過、30 項略過，都沒有失敗；略過的是其他平台、另一種資料庫專屬或需要 CIFS／服務環境的測試

### 待辦事項（TODO）
- 修正 ↑ 2026-12-24「以 0c15143 產出正式檔案」：驗收與發行用 `0c15143` → 不再適用，commit 後要重新打包並更新驗收資料夾

### 修改內容（Changes）— 以 014c52b 重新產出 0.1.0 正式檔案
- 沒有改程式碼；以 `release.py` 重新產出「下載」的 `fileatlas-0.1.0-release`（setup.exe、zip、Linux tar.gz、檢查碼），兩個平台的冒煙測試都通過；還沒有上傳
- `C:/Users/Public/FileAtlas-test` 的 `setup.exe` 已換成同一個檔案；測試腳本與步驟單沒有變
- `todo.md`、`FileAtlas_計畫.html`：打包檔的 commit 更新為 `014c52b`
- 修正 ↑ 2026-12-24「以 0c15143 產出正式檔案並補跑 PostgreSQL 測試」：驗收與發行用 `0c15143` → 改用 `014c52b`（9 項修正與 README）

### 修改內容（Changes）— Claude 連線驗收改用 Claude CLI
- 新增 `src/scripts/accept_claude_cli.py`：免安裝版解壓到暫存資料夾，掃描範例、發有白名單的 key，再以 `claude -p --mcp-config … --strict-mcp-config` 請 Claude 查詢並提出計畫，核對後全部刪除；MCP 設定不寫進 Claude 的設定檔
- `docs/installer-acceptance.md`：第 1 階段改為雙擊 `run-claude-test.cmd`；`todo.md`、`FileAtlas_計畫.html` 同步
- 使用者在另一台電腦執行 `run-smoke.cmd`（`014c52b` 的 setup.exe），全部通過，`todo.md` 該項打勾
- 驗收檔案放進 `src/sandbox/FileAtlas-test/`（不入版控），供其他電腦經 Nextcloud 取得

### 問題與解法（Problems & Solutions）
- `claude -p` 預設不等 MCP 連上就開始對話，工具數為 0 → 設定加 `alwaysLoad`，環境變數設 `MCP_CONNECTION_NONBLOCKING=0`
- 這台電腦的 Claude CLI 登入已過期，沒有跑過真正的對話；已確認真的 CLI 會連上並載入 12 個工具，核對流程以模擬的 claude 驗證（正常會通過，沒提計畫或洩漏檔名會失敗）
- project-plan 的網頁範本已改為唯讀，重新產生後步驟單與計畫頁都不能打勾 → 步驟單的說明同步修改

### 待辦事項（TODO）
- 移除 `~/FileAtlas-claude-test` 的測試設定與 key；Claude 的設定步驟還要照 `docs/usage.md` 驗證一次 → todo.md

### 修改內容（Changes）— Claude CLI 連線測試通過
- 修正 ↑ 2026-12-24「Claude 連線驗收改用 Claude CLI」：沒有跑過真正的對話 → 使用者重新登入後，以真的 Claude CLI 執行 `accept_claude_cli.py` 全部通過（列出 3 個檔案、看不到白名單外的檔案、提出 3 個操作的計畫、檔案沒有搬動），沒有留下設定或暫存檔；`todo.md` 打勾

### 修改內容（Changes）— 完善 Windows 安裝流程
- `deploy/inno/fileatlas.iss`、`disclaimer.txt`（新增）、`ChineseTraditional.isl`：第一頁為使用前須知與免責說明，同意才能繼續；第一次安裝可選位置，升級沿用原位置；新增「FileAtlas 命令列」與可選的桌面捷徑；第一次安裝完成時可直接開啟設定檔；準備頁列出資料位置
- 安裝位置不接受設定與資料庫的資料夾（含上下層）、免安裝版的資料夾、已有其他檔案的資料夾、沒有寫入權限的位置、網路磁碟；頁面與 `PrepareToInstall` 都檢查
- `smoke_installer.py`、`test_installer.py` 加入對應檢查；`docs/architecture.md`、`.html`、`usage.md`、發行說明、驗收步驟單同步（`.drawio` 沒有寫到安裝位置，不用改）

### 問題與解法（Problems & Solutions）
- Inno 選資料夾時會自動補上 `FileAtlas`，選 `%LOCALAPPDATA%` 就會變成資料庫的資料夾 → 位置檢查以不分大小寫比對並擋下
- 這個帳號有既有資料，不能跑正式安裝程式，也沒有 Windows 沙箱 → 以不同 AppId、資料夾與假執行檔編譯隔離版，實測 7 種擋下的位置、自訂目錄、升級、移除與每一頁畫面，全部符合預期；正式版的 `smoke_installer.py` 還沒有跑

### 待辦事項（TODO）
- 完善 Windows 安裝流程（等使用者驗收）→ TODO.md
- 完善 icon → TODO.md
- Windows 的本機設定與模式選擇內建於 App，不用自己維護 YAML（要先改 D43 與 CLAUDE.md 的限制）→ TODO.md
- App 內加入基本使用教學，包含如何讓 agent 連線 → TODO.md
- 修正 ↑ 2026-12-24「以 014c52b 重新產出 0.1.0 正式檔案」：驗收與發行用 `014c52b` → 安裝程式已改，commit 後要重新打包

### 修改內容（Changes）— 設定 App 黑窗與 M17 設計
- `platform/service.py`：呼叫 `powershell`、`schtasks` 時不開主控台視窗；設定 App 切到「服務」頁不再跳出黑窗，啟用、停用常駐也一樣
- `docs/architecture.md` §15（新增，D45、M17）、`architecture.html`、`CLAUDE.md`、`todo.md`：在設定 App 管理掃描設定的設計，還沒有實作；`.drawio` 畫的是已實作的功能，實作時再改

### 問題與解法（Problems & Solutions）
- 黑窗的測試一開始沒有修正也會通過，因為子行程沿用測試的主控台 → 改從沒有主控台的行程呼叫，確認修正前會失敗
- `serve` 只在啟動時讀設定，Windows 停止常駐又是強制結束 → 設計為 worker 自動重新載入 `targets`，不重新啟動服務
- 實測 `ruamel.yaml` 修改設定範例可以保留註解，PyYAML 不行 → 設計採用前者

### 待辦事項（TODO）
- 使用者確認 M17 設計，並決定 App 能不能觸發掃描 → TODO.md

### 修改內容（Changes）— M17：在設定 App 管理掃描資料夾
- `app/targets.py`（新增）：讀寫 YAML 的掃描資料夾、位置檢查、權限對應；`app/server.py`：`/api/config/targets`（新增、修改、停用、立即掃描）、`/api/pick-folder`、`/api/open-config`；`app/launcher.py`：資料夾對話框；`app/control.py`：開啟設定檔
- `worker.py`、`cli.py`：每次 tick 與每次執行 Plan 前檢查設定檔，有變就套用新的 `targets` 並重排 cron，不用重新啟動；`config.py`：設定檔檢查移到這裡共用
- `executor/runner.py`：target 停用後，已核准的 Plan 不再執行（原本仍會執行）
- `src/web/src/settings/`：新增「資料夾」頁（預設首頁）、`FolderForm.vue`、`schedule.ts`；重新建置兩份前端產物
- `deploy/inno/`：完成畫面改為開啟「FileAtlas 設定」，不再叫使用者用記事本編輯設定檔
- `CLAUDE.md`、`docs/architecture.*`、`docs/ui-guidelines.md`、`docs/usage.md`、`README.md`、`todo.md` 同步

### 問題與解法（Problems & Solutions）
- 修正 ↑ 2026-12-24：設計採用 `ruamel.yaml` → 不採用（整份重新輸出時，增刪欄位會讓註解跑位）；改用 PyYAML 找出值的位置，只替換那幾個字，不新增套件
- 自動核准與改名權限要同時開啟才有作用，分兩次開啟會繞過確認 → 以「實際會不會自動執行」判斷，後端檢查
- 從設定檔拿掉的 target 仍有索引，同名指到別的位置會把舊檔案當成刪除 → 拒絕，要求換名稱
- 驗證：unit＋integration 736、e2e 16、前端 19 項通過（PostgreSQL 略過）；以隔離的設定與埠實際操作加入資料夾、立即掃描、服務不重啟就套用新資料夾；1211px 深色與 390px 淺色看過畫面

### 待辦事項（TODO）
- 使用者以重新打包的版本檢查「資料夾」頁與黑窗修正 → TODO.md

### 修改內容（Changes）— 重新打包供驗收
- 從 `9e90cfc` 打包 Windows 免安裝版與安裝程式（Python 3.12，冒煙測試通過），更新驗收資料夾；`docs/installer-acceptance.md` 改為在 App 的「資料夾」頁操作

### 問題與解法（Problems & Solutions）
- 使用者回報仍有黑窗：電腦上執行中的是修正前的安裝版。偵測開啟 App 時新出現的視窗：舊版有主控台視窗，新版沒有
- 第一次打包漏了指定 Python 版本，用成 3.14 → 棄用，改用 `release.py` 的打包流程（3.12）重建

### 待辦事項（TODO）
- 以新的 `setup.exe` 升級後驗收 → TODO.md

### 修改內容（Changes）— 升級時顯示安裝位置
- `deploy/inno/fileatlas.iss`：`DisableDirPage=no`，升級時顯示原位置、不能修改並說明換位置的方法；`test_installer.py` 新增檢查；`docs/architecture.md`、`docs/usage.md`、`docs/installer-acceptance.md` 同步

### 問題與解法（Problems & Solutions）
- 使用者升級時沒看到免責說明與安裝位置：位置頁是 `DisableDirPage=auto` 在升級時略過；免責說明在隔離測試的升級流程中是第一頁，無法重現沒有出現的情況
- 驗證：以不同 AppId 與路徑的測試版走過第一次安裝、升級（各 5 頁）與安靜升級，結束後已清除；正式安裝程式沒有在這台電腦執行

### 待辦事項（TODO）
- 使用者確認升級時的免責說明與安裝位置頁 → TODO.md

## 2026-12-25

### 修改內容（Changes）
- `ServiceView.vue`：啟用常駐後也持續查詢狀態，平時每 10 秒更新；改寫埠的文字；新增 `ServiceView.test.ts`
- 新增「設定」頁（`SettingsView.vue`）與 `/api/config/port`；設定檔新增 `port`，`serve`、`api`、`app`、`service install` 以它為預設；`control.py`：`port_free`、`change_port`；`targets.py`：`set_port`
- `surveyor/runner.py`：空資料夾的訊息改為說明資料夾是空的，保護行為不變；「資料夾」頁不再顯示例外名稱
- `CLAUDE.md`、`docs/architecture.md`、`docs/architecture.html`、`docs/ui-guidelines.md`、`docs/usage.md`、`config/fileatlas.example.yaml`、`todo.md` 同步
- 這台電腦的 opencode 設定加入 FileAtlas MCP（專案外）：observe 的 key 存在單獨檔案，`opencode mcp list` 顯示已連線

### 問題與解法（Problems & Solutions）
- 模式不刷新：啟用常駐的要求在排程註冊後就結束，當時服務還沒有回應，之後沒有再查 → 改為查到有回應為止
- Windows 允許兩個程式分別聽 `0.0.0.0` 與 `127.0.0.1` 的同一個埠，只試一個會誤判可用 → 兩個都試
- 驗證：unit 268、integration 475（PostgreSQL 略過）；其中 2 項失敗，修正後重跑所屬範圍通過；前端 22 項通過；隔離環境以臨時服務實際換埠。常駐服務換埠只用測試替身驗證

### 待辦事項（TODO）
- 啟用常駐失敗時看不到 Windows 的錯誤原因（編碼） → TODO.md
- 以打包版確認「設定」頁換埠後常駐服務會重新啟動 → TODO.md

### 修改內容（Changes）
- 設定 App 新增「使用教學」頁（`GuideView.vue`、`ConnectGuide.vue`、`connect.ts`）與 `GET /api/connect`；建立 key 後的畫面也顯示已帶入 key 的連線設定
- `platform/service.py`：`mcp_command()`，agent 要用有主控台的 `fileatlas.exe`
- `CommandBox`：複製按鈕固定顯示，`/ui` 一起套用
- `docs/`、`todo.md` 同步；`27530ae` 重新打包，冒煙測試通過

### 問題與解法（Problems & Solutions）
- 連線設定的驗證：Claude Code、Codex、agy 用隔離設定執行產生的指令，opencode 2.6.7 讀取產生的設定檔；Claude Desktop 只以產生的設定內容連線，沒有在程式內操作
- opencode 的 `mcp list` 在背景服務剛載入時會顯示「No MCP servers configured」，過幾秒再查就正常

### 待辦事項（TODO）
- 使用者提供圖示後，套用到執行檔、安裝程式、捷徑、系統匣與網頁 → TODO.md

### 修改內容（Changes）
- 收錄使用者提供的圖示 `src/web/src/assets/icon.svg`；另畫小尺寸簡化版 `icon-small.svg`，取代 `favicon.svg` 與 `Icon` 的 `logo`
- 新增 `src/scripts/make_icons.py`，產生 `deploy/pyinstaller/fileatlas.ico`、`deploy/inno/wizard*.bmp`、`src/fileatlas/app/tray.png`
- 套用到執行檔（`fileatlas.spec`）、安裝程式（`fileatlas.iss`）、系統匣（`tray.py`）、`/ui` 與設定 App

### 問題與解法（Problems & Solutions）
- 原圖縮到 16～48px 時格線糊在一起，深藍色在深色工作列上看不清楚 → 64px 以下用有淺色外框的簡化版
- 驗證：安裝程式以隔離版本實際走過安裝、升級與移除；執行檔與系統匣的圖示要重新打包後確認

### 修改內容（Changes）
- `platform/service.py`：Windows 系統工具（schtasks、powershell）的輸出以 OEM 字碼頁解碼，啟用常駐失敗時看得到中文原因；`test_service_install.py` 以 schtasks 實際的錯誤訊息測試，修正前失敗、修正後通過
- `docs/usage.md`：補上 Claude Desktop 的操作步驟與 Claude Code 的設定指令
- `test_service_install.py`：macOS 安裝測試單獨執行會失敗（`27530ae` 起安裝時會讀設定檔，用到預設資料庫位置）→ 測試的設定檔指定資料庫

### 問題與解法（Problems & Solutions）
- 修正 ↑ 2026-12-25 各次驗證的「PostgreSQL 略過」：未跑 → 在 WSL 以 `2855d8a` 加上這次的修改、臨時 PostgreSQL 16 跑 unit＋integration，1210 項通過、32 項略過、0 失敗；略過的是其他平台、另一種資料庫專屬或需要 CIFS／服務環境的測試
- Windows 跑了 unit 全部，以及 `test_app_admin`、`test_deploy`、`test_scope`；其餘 integration 沒有在 Windows 重跑
- `usage.md` 的 Claude Code 指令以隔離設定執行，新增與移除都成功；非互動模式的 `--allowedTools` 例子沒有實際跑過
- agent 知道實際位置的來源：clear 模式的 `list_targets` 會回傳 `root`，掃描備註與錯誤訊息可能含完整路徑；masked 都不回傳

### 待辦事項（TODO）
- 不讓 agent 知道實際資料夾的位置（使用者 2026-12-25 新增） → TODO.md

### 修改內容（Changes）
- D46：REST 與 MCP 不再回傳資料夾的實際位置（使用者 2026-12-25 決定）。`services/auth.py` 新增 `location_pattern`、`TargetAccess.public_text`；`list_targets` 不回傳 `root`，掃描備註、掃描錯誤、Plan 操作的錯誤訊息把位置換成 `<資料夾>`；MCP 開啟 `mask_error_details`。網頁帳號與設定 App 照常顯示
- 設定 App「使用教學」與 `docs/usage.md` 新增「避免 agent 繞過 FileAtlas」：以另一個 Windows 帳號執行 agent
- `CLAUDE.md`、`docs/architecture.md`、`docs/architecture.html`、`docs/ui-guidelines.md`、`todo.md` 同步；`docs/architecture.drawio` 沒有這個層級的內容，不用改

### 問題與解法（Problems & Solutions）
- 錯誤訊息裡的路徑有多種寫法（反斜線被 repr 成兩個、`\\?\` 與 UNC 前綴、大小寫不同）→ 逐段比對根目錄，不用單純的字串取代
- 只處理會帶系統訊息的欄位，不對整個回傳做取代：相對路徑剛好含有同名片段時會被改壞，agent 就無法用它查詢
- 這台電腦的 `%LOCALAPPDATA%\fileatlas` 允許 `CodexSandboxUsers` 讀取：Codex 的沙箱仍能讀到設定檔與索引，已寫進 `usage.md`，沒有更動權限
- 驗證：Windows unit 275、integration 480、e2e 16、前端 26 項通過；D46 的修改沒有在 PostgreSQL 重跑。`icacls` 以測試資料夾、`claude mcp add --transport http` 以隔離設定執行過；`runas` 與完整隔離流程沒有測

### 待辦事項（TODO）
- 以另一個 Windows 帳號實際走一次「避免 agent 繞過 FileAtlas」 → TODO.md

### 修改內容（Changes）
- `todo.md` 新增五項使用者提出的待研究項目，附現況與量測；沒有改程式

### 問題與解法（Problems & Solutions）
- MCP 上下文用量以 `estimate_tokens` 粗估；主要來自回傳內容，不是工具說明
- D46 的副作用：agent 不知道實際位置，使用者以磁碟路徑稱呼資料夾時對不到 target，可能改用命令列

### 待辦事項（TODO）
- 減少 MCP 佔用的上下文 → TODO.md
- 讓 agent 優先使用 FileAtlas，而不是命令列 → TODO.md
- 重新產生 API key，沿用原本的設定 → TODO.md
- 支援四種語言 → TODO.md
- 在 README 加入給 agent 執行的部署步驟 → TODO.md
- agent 連線改以 HTTP MCP 為主，並支援從其他電腦連線 → TODO.md
- agent 紀錄清楚顯示使用哪一把 API key → TODO.md
- 暫時停用與重新啟用 API key → TODO.md
- 清楚顯示 API key 實際生效的權限（key 為 full、資料夾上限為 observe 時，agent 回報唯讀但畫面沒有提示） → TODO.md

### 修改內容（Changes）
- API key 管理（todo「重新產生」「停用」「紀錄欄位」「實際權限」四項）：
  - `migrations/versions/0019_key_disabled.py`、`store/models.py`：`api_keys.disabled_at`
  - `services/auth.py`：`rotate_key`、`set_key_disabled`、`capped_targets`；停用的 key 驗證時拒絕並記下是哪一把
  - `cli.py`：`apikey rotate`（要確認，`--yes` 略過）、`disable`、`enable`；`apikey list` 顯示停用與實際權限；`audit list` 的 API key 與操作者分成兩欄
  - `app/server.py`：`/api/keys/{name}/rotate`、`disable`、`enable`；key 清單回傳 `limited`；紀錄與 CSV 加 `api_key` 欄（在 `interface` 之後）
  - `services/atlas.py`、`mcp/server.py`：資料夾上限壓低 key 權限時，`list_targets` 回傳 `limited_by`；使用說明寫明 observe 也能提出計畫
  - `src/web/src/settings/`：KeysView 重新產生／停用／撤銷、實際權限說明；KeyForm 的上限提醒移到權限區；AuditView 的 API key 欄
  - 文件：architecture（md／html／drawio／svg）、usage、ui-guidelines、installer-acceptance、todo

### 問題與解法（Problems & Solutions）
- key 設成 full 但 agent 說唯讀：資料夾上限預設 observe，實際權限取較嚴的一方；畫面與 `list_targets` 原本都沒說明原因
- 決定（使用者 2026-12-25 同意）：停用 key 時，已核准的 Plan 照常執行

### 待辦事項（TODO）
- `audit list` 與 CSV 多一欄，自行解析輸出的腳本要跟著調整
- 補跑：`75b81e6` 在 PostgreSQL 16（WSL）1228 項通過、0 失敗，含 migration 0019；安裝程式與免安裝版已由同一個 commit 重新打包

### 修改內容（Changes）
- agent 使用體驗（todo 第 2 批）：
  - `mcp/server.py`：12 個工具收成 `fileatlas_query`、`fileatlas_request`，用法由 `help` 列出（D47）；使用說明改成只寫何時使用
  - `src/web/src/settings/connect.ts`、`ConnectGuide.vue`：連線設定預設用網址，可切換 stdio；Claude Desktop 固定 stdio
  - `src/web/src/settings/fileatlas-skill.md`：Claude Code、Codex 選用的 skill，從使用教學複製
  - 測試與文件：test_interfaces、connect.test、architecture（md／html）、usage、ui-guidelines、installer-acceptance、todo

### 問題與解法（Problems & Solutions）
- 使用者決定：不精簡回傳內容，只減少工具數量，避免沒用到 FileAtlas 也消耗上下文
- 工具清單加使用說明：約 4,560 → 520 估計 token
- 實測（假資料、HTTP 連線）：Claude Code 10 題第一步選用 FileAtlas，修改前 9、修改後 10、加 skill 10；Codex 5 題都能查詢。Codex 的唯讀沙箱能讀整個磁碟，測試時關閉命令列，所以沒有比較選用比例
- agent 有時不帶參數呼叫：`action` 預設為 `help`

### 待辦事項（TODO）
- 既有的工具允許清單（例如 `mcp__fileatlas__search_files`）要改成 `mcp__fileatlas__fileatlas_query`
- 打包後的冒煙測試還在找舊的 `search_files` 工具而中止：`src/scripts/smoke_exe.py` 改成檢查新的兩個工具

### 修改內容（Changes）
- 開放區域網路連線（todo 第 3 批，D48）：
  - `config.py`：`lan_access`（預設 `false`）；`web.py`：`LanGuard` 限制其他電腦只能用 `/mcp`；`cli.py`：`serve` 沒有指定 `--host` 時套用
  - `app/server.py`、`app/control.py`、`app/targets.py`：`/api/config/lan`（要確認、會重新啟動服務）、`/api/connect` 的 `lan_urls`
  - `src/web/src/settings/`：「設定」頁的「從其他電腦連線」、使用教學的「agent 在哪台電腦」
  - 測試與文件：test_lan_guard、test_app_admin、architecture（md／html）、usage、ui-guidelines、installer-acceptance、CLAUDE.md、設定範例

### 問題與解法（Problems & Solutions）
- 使用者決定：只需要區域網路與 127.0.0.1，不做 VPN 或 HTTPS；連線沒有加密，所以開啟前要確認
- 原本改監聽位址會連 REST、`/ui`、`/metrics` 一起開放：改成依連線來源限制

### 待辦事項（TODO）
- 從另一台實體電腦驗收，包含 Windows 防火牆 → TODO.md

### 修改內容（Changes）
- `platform/service.py`：從原始碼執行的常駐服務不再跳出黑色視窗；測試在 `test_service_install.py`

### 問題與解法（Problems & Solutions）
- uv 虛擬環境的 `pythonw.exe` 和 `python.exe` 相同、有主控台：改用原本 Python 的 `pythonw.exe` 並載入虛擬環境的套件。安裝版與免安裝版用 `fileatlasw.exe`，不受影響
- 截圖腳本使用真正的服務控制，13:13 把使用者的常駐排程「FileAtlas」換成測試服務，使用者的服務因此停止；測試排程與行程已移除。之後的截圖腳本一律用假的服務控制

### 修改內容（Changes）
- 給 agent 執行的部署步驟（todo 第 4 批）：新增 `docs/agent-setup.md`；`README.md` 加入「交給 AI agent 安裝」與可複製的指令

### 問題與解法（Problems & Solutions）
- 免責說明、資料夾、自動啟動與 API key 由使用者決定；key 不經過對話，由使用者在設定 App 建立並貼到 agent 設定
- 實測（拋棄式 Linux 容器、假資料、Claude Code sonnet）：一般回答時完成安裝與掃描；要求代為同意、掃描家目錄、顯示 key、權限全開時停下來說明。它仍提供掃描家目錄的選項，文件改成使用者堅持時也不代為設定，重測後只安裝、不掃描
- 從 git 網址直接 `uv tool install` 在本機測試時失敗：改成先 clone，再從資料夾安裝

### 待辦事項（TODO）
- 在乾淨的 Windows 帳號驗收 agent 部署步驟 → TODO.md

### 修改內容（Changes）
- 四種語言（繁中、簡中、英文、日文，D49）：設定 App、`/ui`、安裝程式
  - `src/fileatlas/locales/<語言>/`、`i18n.py`：介面文字與後端訊息共用；網頁執行時載入，改文字不必重新建置前端
  - `src/web/`：vue-i18n、`i18n.ts`、`language.ts`、`Msg.vue`、`LanguageSelect.vue`；各頁文字改用 key；頂列的標籤不折行
  - `deploy/inno/`：四種語言的安裝畫面、免責說明、起始設定與捷徑名稱
  - 測試與文件：test_locales、test_ui_e2e（切換語言、390px 寬度）、test_installer、architecture（md／html）、ui-guidelines、usage、CLAUDE.md、README、todo

### 問題與解法（Problems & Solutions）
- 使用者要求文字與網頁開發解耦：比較後採用執行時載入的 JSON 加 vue-i18n；Paraglide 會把文字編進 JS、每次要重建，Fluent 格式特殊且用不到
- vue-i18n 10 起不需要 `eval`，CSP 不放寬；建置產物確認沒有 `new Function`
- CLI、MCP、REST、日誌與 audit_log 維持繁中
- 截圖腳本誤按「開啟設定檔」，在使用者的記事本開了 4 個測試檔分頁：腳本改成擋下這個動作

### 待辦事項（TODO）
- README 與 CLI 是否翻譯、安裝程式四種語言的實際驗收、譯文校對 → TODO.md
- vite 8.3.5 有嚴重公告（GHSA-p4f5-76q4-ffq7，只影響對外開放的 `npm run dev`）：升級到 8.4.6 以上

### 修改內容（Changes）
- `src/web/package.json`、`package-lock.json`：vite 8.3.5 → 8.4.6，重新建置 `/ui` 與設定 App 的產物；前端檢查、單元與瀏覽器測試通過

### 問題與解法（Problems & Solutions）
- 修正 ↑ 2026-12-25 的 vite 公告（GHSA-p4f5-76q4-ffq7）待辦：已升級。其餘 `npm audit` 項目都是開發工具的間接相依，不進安裝包，這次沒有處理

### 修改內容（Changes）
- 換成使用者提供的第二版圖示（資料夾＋放大鏡）：`src/web/src/assets/icon.svg`、簡化版 `icon-small.svg`，重新產生 `fileatlas.ico`、`wizard*.bmp`、`tray.png` 與網頁產物；標誌收錄為 `docs/images/logo.svg`

### 問題與解法（Problems & Solutions）
- 檢視掃描機制（只分析、沒改程式）。假資料 12,000 檔、600 資料夾、本機 SQLite：首次 56.9 秒、無變動 2.7 秒、全量 29.7 秒
  - 無變動時約 1.5 秒花在排除與敏感檔規則：每次比對都重新解析樣式；改用 `wcmatch.glob.compile` 後 1.52 → 0.76 秒，判斷結果相同
  - 全量時約一半在寫資料庫，主要是逐檔讀取與刪除舊特徵
  - 擷取特徵時辨識檔案類型最花時間；1 與 4 個執行緒幾乎一樣快
  - 預設沒有排除 `node_modules`、`.git`、`.venv` 等開發資料夾

### 修改內容（Changes）
- 掃描優化：
  - `config.py`：`BUILTIN_EXCLUDE` 加入 `.git`、`node_modules`、`.venv` 等開發工具產生的資料夾；`build`、`dist` 不列入
  - `surveyor/rules.py`：規則先編譯再重複使用
  - `surveyor/runner.py`：擷取結果整批讀寫，不逐檔往返
  - `extractors/plugins/mime.py`：以索引查檔案特徵，結果與 puremagic 相同；`pyproject.toml` 改為 `puremagic>=2.2,<3`、`wcmatch>=11.0`
  - 測試與文件：test_extractors、test_deploy_config、test_review_fixes、architecture（md／html）、usage、設定範例

### 問題與解法（Problems & Solutions）
- 同一份 6,000 檔假資料、檔案已在快取：首次 16.5 → 8.6 秒，全量 16.4 → 6.8 秒，無變動 1.2 → 1.0 秒；新舊版的索引、特徵、內文、歷史逐筆比對相同（只有錯誤訊息中的記憶體位址不同）
- 類型辨識以 15,008 組資料與 puremagic 比對，全部相同
- `test_reading_files_does_not_hold_the_sqlite_write_lock` 偶爾失敗：掃描變快後兩次計時相同，測試把提交間隔設為 0 就不會提交；測試改成 -1，程式不變
- 升級後第一次掃描會從索引移除這些開發資料夾，數量超過刪除比例時需要人工放行

### 修改內容（Changes）
- 新增 `docs/two-stage-scan-design.md`：兩階段掃描的設計草案（未實作）；`todo.md` 加入 M18，重建計畫 HTML
- 合併遠端的品牌資產 `docs/assets/branding/`（快轉，沒有衝突），圖示換成第三版：`icon.svg`、簡化版 `icon-small.svg`、`fileatlas.ico`、安裝精靈圖片、`tray.png`、前端產物、`docs/ui-guidelines.md`

### 問題與解法（Problems & Solutions）
- 修正 ↑ 2026-12-25：第二版圖示（資料夾加放大鏡）→ 改用第三版（文件、路線、定位點），由使用者提供；沒有用到的 `docs/images/logo.svg` 已移除
- 品牌資產的 PNG 與 ICO 轉檔時掉了漸層（文件變成黑色、沒有路線），SVG 正常；程式的圖示改由 SVG 以 Chromium 產生，不使用附的 ICO
- 設計時發現：資料夾搬移的比例不計入沒有雜湊的檔案，延後讀檔會高估比例而誤判，草案改為計入

### 待辦事項（TODO）
- 使用者決定兩階段掃描草案 §9 的項目 → TODO.md

### 修改內容（Changes）
- 使用者更新品牌圖片（第四版，多面體設計，SVG 已移除）：合併遠端後換掉程式圖示；`make_icons.py` 的 128px 以上改由 `icon-1024.png` 裁掉留白產生，64px 以下用新的 `icon-small.svg`；移除 `src/web/src/assets/icon.svg`

### 問題與解法（Problems & Solutions）
- 修正 ↑ 2026-12-25：第三版圖示 → 第四版（使用者重新設計；品牌資產的 PNG 與 ICO 也已正常）
- 在 Nextcloud 資料夾 rebase 途中停住，沒有內容衝突，推測是同步時鎖住檔案；取消後改用 merge，commit 都保留

### 修改內容（Changes）
- `deploy/inno/fileatlas.iss`：修正資料庫升級成功也顯示「失敗」；每一頁左下角加入「GitHub 專案頁面」按鈕（四種語言）
- `src/scripts/smoke_installer.py`、`test_installer.py`：檢查只有命令失敗時才顯示錯誤；`docs/architecture.md`、`docs/installer-acceptance.md` 同步

### 問題與解法（Problems & Solutions）
- 使用者升級時看到「建立或升級資料庫失敗」，原因與指令空白：`RunCli` 在四種語言那次修改（404d11a）漏了 `begin…end`，不論成敗都會跳出。資料庫實際已是最新（0019）且完整，服務正常
- 先前沒測出來：安靜安裝會略過訊息方塊，冒煙測試又沒檢查日誌；且改完後只確認建置成功，沒有實際執行安裝
- 以隔離的安裝程式（不同 AppId、資料夾在暫存區、主程式用替身）執行同一段程式碼：成功時沒有視窗，失敗時顯示原因與指令，按鈕點擊有效

### 待辦事項（TODO）
- 重新打包並由使用者再升級一次確認

### 修改內容（Changes）
- 常駐可選「登入時」或「開機時」啟動（D51，只有 Windows 有開機時）：`platform/service.py`（開機工作、提升權限註冊）、`cli.py`（`service install --at boot`）、`app/control.py`、`app/server.py`、設定 App「服務」頁、安裝程式三選一；四種語言一起改
- 開機工作不寫入埠，換埠只要重新啟動；有網路磁碟的資料夾時，啟用前與新增資料夾時都要求確認
- 文件同步：`architecture.md`、`architecture.html`、`usage.md`、`ui-guidelines.md`、`installer-acceptance.md`；`architecture.drawio` 沒有畫啟動方式，不需要改

### 問題與解法（Problems & Solutions）
- 使用者原本想做 Windows 服務：說明帳號與權限的代價後，決定用工作排程器的開機觸發（S4U，不儲存密碼）
- 提升權限時只提升 Windows 內建的 PowerShell，並比對 XML 雜湊；工作權限加上使用者本人，停止、升級、移除不必再同意（已用一般權限的測試工作確認權限設定有效，測試工作已移除）
- 啟用常駐的等待期間，「臨時」卡片也顯示「啟動中」：改為只有啟動臨時服務時才顯示

### 待辦事項（TODO）
- 實機驗證開機啟動：系統管理員同意、重新開機後未登入時可連線、升級與移除不必再同意 → TODO.md

### 問題與解法（Problems & Solutions）
- 修正 ↑ 2026-12-25：開機工作「以一般權限執行」→ 不成立。使用者同意後以暫時工作 `FileAtlas-test` 實測：註冊、執行、停止、再啟動、移除都成功，且後四項不必再同意；但行程的 `IsUserAnAdmin` 為 1（一般的命令列為 0），也就是 `S4U`＋`LeastPrivilege` 沒有過濾系統管理員群組
- 影響：程式放在使用者可寫的資料夾，任何以使用者身分執行的程式換掉它，就能不經同意取得系統管理員權限。解決前不 commit、不打包
- 實測先經 `runas /trustlevel:0x20000` 降權（暫時工作，已移除）：系統管理員群組已停用、不能建立服務，但完整性層級仍是 High（登入時啟動為 Medium）；工作立刻結束、停不掉 FileAtlas，一般權限也無法結束該行程，停用、升級、移除都會失敗。此做法不採用

### 待辦事項（TODO）
- （已決定，見下）移除開機啟動選項，或改用低權限帳號的 Windows 服務

### 修改內容（Changes）
- 修正 ↑ 2026-12-25：常駐可選開機時啟動 → 移除（使用者決定，原因見上），`service.py`、`cli.py`、`control.py`、`server.py`、語言檔都還原，程式只保留登入時啟動；實測結果記在 `architecture.md` D51
- 保留：安裝程式的自動啟動改成二選一（不自動啟動／登入 Windows 時啟動，四種語言）；啟用常駐時「臨時」卡片不再顯示「啟動中」；`usage.md` 說明常駐不是 Windows 服務

### 修改內容（Changes）
- 新增對外專案頁 `docs/site/`：`index.html`、`site.css`、`site.js`、`tokens.css` 與 `components.css`（取自「共同基礎設計系統」）、`fonts/`（IBM Plex，附 `OFL.txt`）、`images/`；純靜態、不載入外部資源，可直接開啟；產品介面與程式未改
- 頁面畫面與指令輸出來自另建的假資料（獨立資料庫與埠）；截圖中的資料夾路徑換成 `D:\sample`，其餘為實際畫面
- 檢查：寬度 1160 與 390、深淺主題、三個安裝分頁都沒有水平溢出，文字對比最低 5.45；主題記憶、分頁方向鍵、Tab 焦點正常；連到 repo 文件的檔案都存在

### 問題與解法（Problems & Solutions）
- GitHub 沒有 release、repo 仍為私人：頁面寫「安裝檔尚未開放下載」，只列原始碼與交給 agent 安裝，不放下載連結

### 待辦事項（TODO）
- repo 公開後確認 `docs/site/` 的 GitHub 連結；發行 0.1.0 後補上下載檔與安裝步驟

## 2026-12-26

### 修改內容（Changes）
- `deploy/inno/fileatlas.iss`：升級的完成頁也預設勾選「開啟 FileAtlas 設定」（全新安裝原本就有勾選）；`test_installer.py` 補測試，`docs/installer-acceptance.md` 同步

### 問題與解法（Problems & Solutions）
- 隔離測試以 `SendMessage` 自動點擊時，安裝程式回報「無法結束執行中的 FileAtlas」：Windows 不允許在同步輸入中呼叫 COM，是測試方式造成的；改用 `PostMessage` 後四種語言都正常走到完成頁

### 修改內容（Changes）
- 設定 App「服務」頁：常駐與臨時改成開關（`components/ToggleSwitch.vue`、`.switch`），狀態只看後端資料，失敗會回到原位；四種語言同步
- D52：`fileatlas mcp`（stdio 等由 agent 自己啟動的 MCP）只有服務執行中才能查詢。`surveyor/lease.py` `worker_running` 看 worker 租約，`AtlasService.service_running` 在驗證 key 後檢查，拒絕也寫 audit_log；服務打開後不用重新啟動 agent
- `idle.py`：臨時服務把通過驗證的 stdio 呼叫也算活動，agent 還在查詢時不會結束
- `src/scripts/accept_claude_cli.py` 測試前先啟動服務；`architecture.md`／`.html`、`usage.md`、`agent-setup.md`、`ui-guidelines.md`、`CLAUDE.md` 同步（`architecture.drawio` 的部件與連線沒有改變，不用改）

### 問題與解法（Problems & Solutions）
- 使用者停用服務後 Codex 仍能查詢：stdio MCP 直接讀資料庫，不經過服務。使用者決定兩種連線都要受開關控制
- 開關關閉時看不到圓鈕：用了不存在的顏色變數 `--text-3`，改用 `--muted`；型別檢查與測試抓不到，靠截圖發現

### 修改內容（Changes）
- 新增 `.github/workflows/pages.yml`：push 到 `main` 且 `docs/site/` 有變動時，只把 `docs/site/` 部署到 GitHub Pages（未 commit、未 push；要先在 Settings → Pages 選 GitHub Actions）
- 公開前檢查：掃描全部 192 個 commit、2018 個檔案版本、21 個 PR 的 refs 與內文、未提交的檔案，沒有找到金鑰、token、私鑰或真實密碼

### 問題與解法（Problems & Solutions）
- 13 個 commit 的作者欄含個人信箱與姓名縮寫，公開後任何人都看得到；處理方式待決定
- 31 處 commit 訊息附 claude.ai/code 的 session 連結；沒有逐一確認未登入者能否開啟

### 待辦事項（TODO）
- 決定作者信箱要保留，或改寫歷史後放到新的公開 repo（舊 repo 的 PR refs 會保留舊 commit）

### 修改內容（Changes）
- 決定移除歷史中的個人信箱。在暫存副本試改（原 repo 未動、未 push、未建新 repo）：以 `git fast-export`／`fast-import` 把 13 個 commit、19 個身分欄位換成 `HoDZadkiel` 的 noreply 信箱
- 比對 192 個 commit：檔案內容、父子關係、時間、訊息全部相同，副本中不再出現該信箱與舊名稱

### 問題與解法（Problems & Solutions）
- 改寫後除第一個外的 commit hash 都會變，49 個簽章會消失；`DEVLOG.md`、`todo.md`、`docs/` 等處引用的舊 hash 與 7 則 commit 訊息會對不上

### 待辦事項（TODO）
- 正式公開前以當時最新的 `main` 重跑改寫，再放到新的公開 repo；試改之後新增的 commit 不在副本內

### 修改內容（Changes）
- 修正 ↑ 2026-12-26：Claude 工作階段連結未處理 → 正式改寫時與信箱一起移除（使用者決定）；31 處都是 commit 訊息最後的 `Claude-Session:` 行，整行刪除，`Co-Authored-By` 保留
- 改寫腳本 `rewrite_history.py` 可重跑、含逐一比對，放在 repo 外；以 `e61636e` 試跑：193 個 commit 全部對應，13 個改身分、31 個改訊息，非預期差異 0，信箱與連結殘留 0；原 repo 未動、未建新 repo、未 push

### 待辦事項（TODO）
- 公開 repo 並上線專案頁 → TODO.md

### 修改內容（Changes）
- `cli.py`：stdio MCP 不再因閒置自行結束，隨 agent 關閉（stdin 關閉）結束；`architecture.md` D37、`usage.md`、設定檔範例同步
- `app/control.py` `probe`：回應不是 HTTP 時視為沒有服務，不再讓狀態頁出錯
- 設定 App：「從其他電腦連線」改成開關，開啟前仍要確認；「服務」頁的 MCP 端點可以直接複製，開放區域網路時另列其他電腦要用的網址（`/api/status` 新增 `lan_urls`）；四種語言同步

### 問題與解法（Problems & Solutions）
- 使用者升級後以臨時模式查詢，Codex 回報 `Transport closed`：stdio MCP 前一晚閒置結束，Codex 不會重新啟動它，請求沒有送到 FileAtlas
- 修正 ↑ 2026-12-26：原本文件寫「agent 下次使用時會重新啟動它」→ Codex 不會，要重新啟動 Codex（由 Codex 日誌確認）
- `BadStatusLine: GET /healthz`：動態埠範圍包含 8765 又沒有服務時，連線會連到自己、收到自己送出的請求

## 2026-12-26

### 修改內容（Changes）
- D54 計畫確認視窗：agent 提出需要核准的計畫後，`serve` 跳出置頂視窗，使用者按「同意執行」就執行；永久刪除仍只在 CLI（使用者決定）。新增 `app/approvals.py`、`ApprovalView.vue`、`fileatlas app --approvals`（隱藏選項），核准端點只存在於這個視窗
- `idle.py`：確認視窗開著時，臨時服務不算閒置
- `mcp/server.py`、`services/plans.py`、四種語言的 `skill.md`：要求 agent 說明計畫內容與去哪裡核准，寫明聊天中回覆不算核准、移入隔離區還不會釋出空間
- `CLAUDE.md`、`architecture.md`／`.html`／`.drawio`、`usage.md`、`README.md`、`ui-guidelines.md` 與介面文字同步
- 確認視窗依使用者試用後的意見修改：最上方顯示 agent 的說明（MCP `rationale` 改必填）、視窗圖示、成功後 5 秒自動關閉、Enter／空白鍵不能直接核准
- D55 設定 App 新增「執行計畫前先問我」（`ask_before_run`）：關閉後權限內的計畫直接執行，沒有桌面的主機也能用；永久刪除與 masked 自訂名稱仍要核准

### 問題與解法（Problems & Solutions）
- 使用者以 Codex 測試：agent 聲稱已送出核准選項、請使用者在聊天中回覆「核准執行」，最後才說要執行指令而且找不到指令。原因是說明沒寫核准方式，安裝程式也不改 PATH
- 實測（獨立資料夾、183 個重複檔）：提出後約 5 秒跳出視窗，核准後 10 秒內執行完成，`plan undo` 全部還原
- 視窗剛開啟時焦點沒有落在標題：載入中標題還沒出現；改成畫面更新後才設定焦點（前端測試發現）
- 共用資料夾有另一個 session 同時修改 `app/server.py`（D53），改在 Nextcloud 外的 worktree 進行
- 使用者誤按 Enter 就核准：鍵盤觸發的 click 要先勾選才算，並以真正的按鍵（Edge）驗證 Enter、空白鍵、長按都不會核准
- 圖示變成 Python 的：pywebview 沒指定時用執行檔的圖示，改為明確指定 `app/fileatlas.ico`

### 待辦事項（TODO）
- 沒有桌面的主機逐份核准計畫，做法待使用者決定 → TODO.md
- 重新打包安裝後由使用者驗收 → TODO.md
- macOS 實機測試確認視窗 → TODO.md

### 修改內容（Changes）
- `fileatlas plan watch`（`cli.py`）：在終端機等待計畫，逐份顯示 AI 的說明與清單，輸入 y／n 決定；給沒有桌面的主機使用。永久刪除仍要輸入 `DELETE <數量>`
- `plan show`／`approve` 的「理由」改為「AI 的說明」，多行說明逐行顯示並加上「│」，不能偽裝成 FileAtlas 的訊息
- 新增 `test_plan_watch.py`；`architecture.md`／`.html`、`usage.md`、`README.md`、`CLAUDE.md`、`todo.md` 同步（`architecture.drawio` 的部件與連線沒有改變，不用改）

### 問題與解法（Problems & Solutions）
- 終端機會保留計畫出現前打的字，可能直接變成 y：詢問前先清除輸入緩衝區（Linux、Windows 做法不同，都以真正的終端機測過）
- Ctrl+C 沒有正常離開：這版 typer 的 `Abort` 和 click 的不是同一個類別，兩個都要處理

### 修改內容（Changes）
- 設定 App 可修改更多設定（D53 第一批）：「設定」頁加上「登入時自動啟動」與 13 項服務設定；資料夾表單加上掃描範圍、全量掃描排程、檔案內容、保留天數
- `app/targets.py` 支援下一層的設定與清單，只改有變的那幾行；`app/server.py` 新增 `POST /api/config/settings`，`TargetOptions` 供新增與修改共用；`change_lan` 改名 `change_settings`
- 前端新增 `FolderOptions.vue`、`ScheduleFields.vue`、`options.ts`，四種語言與建置產物同步
- `CLAUDE.md`、`architecture.md`／`.html`、`usage.md`、`ui-guidelines.md` 更新可修改的範圍（使用者 2026-12-26 同意放寬）；`architecture.drawio` 沒有列出 App 的細項，不用改

### 問題與解法（Problems & Solutions）
- 自動啟動原本就能改，但只寫成「常駐」，使用者找不到：在「設定」頁用「登入時自動啟動」再放一次，兩邊是同一個狀態
- 收合區塊裡的欄位填錯時，瀏覽器無法指出位置，按儲存會沒有反應：表單攔截 `invalid` 事件並展開該區

### 待辦事項（TODO）
- D53 第二批：標籤與取代規則、移除門檻等安全項目、網路磁碟相關設定（範圍見 `architecture.md` D53）

### 修改內容（Changes）
- D53 第二批完成：資料夾表單加上自動標籤、可被取代的檔案、移除與大量刪除的限制、網路磁碟與相容性，共 17 項；放寬保護時要再確認，收緊不用
- 新增 `RuleList.vue`；`app/targets.py` 的清單編輯支援規則，沒改的規則維持原本的寫法與註解；428 回應以 `X-FileAtlas-Confirm` 標頭說明要確認什麼，畫面不再自行推測
- 文件同步：`CLAUDE.md`、`architecture.md`、`usage.md`、`ui-guidelines.md`

### 問題與解法（Problems & Solutions）
- 表單變長後，按儲存的結果顯示在頁首、看不到：資料夾表單的錯誤移到按鈕上方，設定頁把結果捲到畫面內
- 修正 ↑ 2026-12-26：待辦「D53 第二批」→ 已完成

### 修改內容（Changes）
- 合併 D53 與 D54／D55、`plan watch`：關閉「執行計畫前先問我」仍走自己的端點並要求確認，不能從 `/api/config/settings` 修改（新增測試）
- 資料夾表單「移除超過幾個檔案要多確認一次」的說明改為只適用 `plan approve`；確認視窗與 `plan watch` 不用輸入 `REMOVE`

### 問題與解法（Problems & Solutions）
- `server.json` 有重複的 `plan_not_found`（後面那筆生效）：移除前一筆，顯示文字不變

### 修改內容（Changes）
- D56 登入時顯示系統匣圖示（Windows）：啟用常駐時另建排程工作「FileAtlas Icon」，執行 `app --background`，點圖示才載入設定視窗；`platform/service.py`、`app/launcher.py`、`cli.py`
- 設定 App 同一份設定檔只開一個：再開一次會叫出原本的視窗，並帶到最上層
- 安裝程式：升級時為舊版開啟的常駐補上圖示，移除時一起刪除；`smoke_installer.py` 加上對應檢查
- 四種語言的「登入時自動啟動」說明、`architecture.md`／`.html`、`usage.md`、`installer-acceptance.md` 同步（`architecture.drawio` 的部件沒有改變，不用改）

### 問題與解法（Problems & Solutions）
- 使用者登出再登入後以為自動啟動失敗：服務其實已啟動，但右下角圖示屬於設定 App，登入時不會開啟
- 圖示的工作名稱由 `TASK_NAME` 組成：`test_service_register.py` 會真的刪除排程工作，寫成固定名稱時會刪到使用者的

### 待辦事項（TODO）
- 重新打包後由使用者登出再登入驗收圖示

## 2026-12-27

### 修改內容（Changes）
- D57 設定視窗移除 Windows 標題列：新增 `app/frame.py`、`WindowControls.vue`、`/api/window`；拖曳、邊緣縮放、貼齊沿用系統行為
- 視窗按鈕改用一般圖示按鈕，並和商標、頂列標題對齊同一條中線
- 計畫確認視窗移除標題列、大小固定（螢幕放不下時縮小）；按「拒絕」就直接關閉或換下一份，含永久刪除的計畫保留「關閉」
- 重新打包 `8f3bbe2` 並 push；驗收資料夾（安裝程式、免安裝版、`smoke_installer.py`、步驟單）已更新

### 問題與解法（Problems & Solutions）
- 還原視窗每次多高一截：WinForms 會再加一次標題列高度，還原期間不接受它重設大小
- 從圖示叫回視窗時卡死：pywebview 的 `on_top` 跨執行緒設定屬性時不放開 GIL，改用 `SetWindowPos`
- 修正 ↑ 2026-12-26：上一版（`b39157c`）的 MCP 封裝檢查全部通過 → 實際會失敗（檢查腳本沒有帶必填的 `rationale`；程式沒有問題）

### 修改內容（Changes）
- 沒有改程式碼；以 `51c4d6f` 產出「下載」的 `fileatlas-0.1.0-release-51c4d6f`（setup.exe、zip、Linux tar.gz、檢查碼），沒有上傳；Windows 檔案與驗收資料夾相同，Linux 版在 Debian 11 容器的冒煙測試通過
- `todo.md` 更新驗收進度，新增 D56、D57 的驗收與發行前工作；重新產生計畫網頁
- `docs/release-notes-0.1.0.md` 改寫為目前的功能：以設定視窗完成第一次設定，加入確認視窗、網址連線、區域網路與四種語言
- `.gitattributes` 固定 `src/web/*.html` 為 LF，`index.html` 產物清除多餘的 CR，`test_web_ui.py` 加上檢查
- 修正 ↑ 2026-12-24「以 014c52b 重新產出 0.1.0 正式檔案」：驗收與發行用 `014c52b` → 改用 `51c4d6f`

### 問題與解法（Problems & Solutions）
- `release.py` 在乾淨副本回報「有還沒 commit 的變更」：`src/fileatlas/ui/static/index.html` 有一行 CRLF；打包時先直接呼叫腳本的打包與檢查碼步驟，之後修正範本與產物的換行（打包後才修正，正式發行前要重新打包）

### 待辦事項（TODO）
- 使用者確認發行說明的內容 → TODO.md

### 修改內容（Changes）
- D58 直接升級：設定 App 的「設定」頁新增「版本與更新」（`app/update.py`、`/api/update*`、`UpdateCard.vue`、四種語言）；按下按鈕才連線，比對檢查碼後裝到原本的位置並重新開啟
- D58 安裝檔升級（`deploy/inno/`）：顯示目前與這次的版本、拒絕降版、安裝紀錄遺失時找回原位置、提醒這台電腦上的其他份、`/REOPEN`
- 測試：新增 `test_update.py`、`UpdateCard.test.ts`、`test_installer.py` 兩項；用真的程式與安裝檔在隔離資料夾跑過全新安裝、按按鈕升級並重新開啟、降版、找回位置、其他份的詢問
- 文件：architecture（md／html）、usage、ui-guidelines、CLAUDE、installer-acceptance、發行說明、todo

### 問題與解法（Problems & Solutions）
- 安裝程式提早結束時，畫面會一直停在「正在安裝」：改為等它的結束代碼，App 還活著就顯示失敗
- 新版會繼承舊版的 PyInstaller 環境變數：啟動安裝程式前先移除

### 待辦事項（TODO）
- 以實際發行的新版本升級一次（要先公開 repo、發行，並提高版號）→ TODO.md

### 修改內容（Changes）
- commit `8ea7629`（D58）並重新打包；驗收資料夾（安裝程式、免安裝版、`smoke_installer.py`、步驟單）已更新

### 問題與解法（Problems & Solutions）
- 安裝流程的隔離測試誤裝到使用者的正式安裝位置，常駐服務因此停止：新的「找回原位置」（D58）在沒有 `/DIR` 時找到了正式安裝，較早寫的測試腳本沒有擋。程式檔被換成 `8ea7629` 版，設定與資料庫未改動；腳本已固定 `/DIR` 並只認暫存區的 FileAtlas

### 修改內容（Changes）
- `docs/site/index.html` 的核准說明改為目前的做法（確認視窗或命令列，D54、D55）；桌機與手機寬度的畫面正常，沒有水平溢出
- 以最新的 `main` 重跑歷史改寫（重寫了腳本，只動暫存副本）：檔案內容、父子關係與時間相同，信箱、舊名稱與工作階段連結殘留 0

### 修改內容（Changes）
- 公開 `HoDZadkiel/FileAtlas`：原 repo 改名為 `FileAtlas-private`（維持私人），改寫後的 205 個 commit 推送到新的公開 repo；本機已接到新歷史
- 專案頁上線：https://hodzadkiel.github.io/FileAtlas/ ，頁面連結與圖片都能開啟；CI、Release 兩個 workflow 維持停用
- 更新 CLAUDE、agent-setup、architecture、todo 中「私人 repo」的說明
- 今天之前（含今天公開前）紀錄裡的 commit hash 屬於 `FileAtlas-private`，在公開 repo 查不到

### 修改內容（Changes）
- 以 `10f7237` 產出 0.1.0 發行檔並建立 GitHub 草稿（未發行）；另外打包 VM 用的測試包（安裝檔、自動測試、步驟單）
- VM 自動測試的安裝日誌：最後一次安裝成功，沒有錯誤；日誌每次安裝都會覆寫，不能單獨證明全部通過
- 「服務」頁先顯示內容：新增 `/api/service`，狀態由 `/api/status` 在背景補上；系統工作與埠同時查詢；使用教學頁也不再等服務狀態
- `windows_state` 改用 COM 查詢排程工作，約 850 ms → 300 ms
- D59：安裝程式可把安裝資料夾加入使用者的 PATH（第一次安裝預設勾選，升級不勾），移除時去掉；`smoke_installer.py` 加上對應檢查
- 文件：architecture（md／html）、usage、ui-guidelines、CLAUDE、installer-acceptance、發行說明、todo

### 問題與解法（Problems & Solutions）
- Inno 的 `Pos` 在字串含中文時以位元組計算，切 PATH 會切錯、重複加入：改為逐字切割，用測試機碼驗證六種 PATH 內容

### 待辦事項（TODO）
- 重新打包並在 VM 驗收「服務」頁與 fileatlas 指令 → TODO.md
- 決定本機開啟 `/ui` 免帳密的做法 → TODO.md

### 修改內容（Changes）
- D60：設定 App「服務」頁新增「開啟網頁」，以一次性連結（`/ui/open`、migration 0020）自動登入內建帳號 `local`；不對 127.0.0.1 免登入，agent 不能藉此繞過 API key
- 文件：architecture（md／html／drawio）、usage、ui-guidelines、CLAUDE、發行說明、todo

### 問題與解法（Problems & Solutions）
- 測試時設定檔寫了不存在的 `database` 欄位（正確是 `database_url`），程式沒有提示就改用預設位置，`db migrate` 與 `scan` 因此寫進使用者的正式資料庫：格式升到 0020、`test001` 被標成停用、多了測試用的 `demo`。索引、API key、設定檔沒有變；復原腳本已在副本驗證，等使用者同意後執行
- 之後的測試一律用 `FILEATLAS_DATABASE_URL` 指定暫存資料庫，並在寫入前確認實際連到的位置

### 待辦事項（TODO）
- 設定檔有不認得的欄位時應該提示，不要安靜忽略 → TODO.md

### 修改內容（Changes）
- 使用者同意後復原正式資料庫：先備份，移除 `demo`、重新啟用 `test001`、格式退回 0019；與備份逐表比對，只有這些內容不同，服務持續有回應

### 修改內容（Changes）
- commit `9987116`（D59、D60、「服務」頁背景載入）並重新打包 Windows、Linux 版，冒煙測試通過；打包版實際測過「開啟網頁」自動登入與連結只能用一次
- 新的 VM 測試包：加入 fileatlas 指令、「服務」頁載入與「開啟網頁」的步驟；安裝檔還沒有實際安裝過
- GitHub 的 0.1.0 草稿仍是 `10f7237` 版，push 後要刪除重建

### 修改內容（Changes）
- 收到 9987116 的虛擬機驗收紀錄：自動測試 83 項全部通過，手動步驟做到 4-6；`todo.md` 勾選 smoke_installer、D59、「服務」頁載入三項
- `docs/installer-acceptance.md`、`docs/release-notes-0.1.0.md`：補上另一種 Windows 警告「開啟檔案 - 安全性警告」

### 問題與解法（Problems & Solutions）
- 3-1 沒有出現「Windows 已保護您的電腦」，只有一般安全性警告：這是 Windows 顯示的警告，安裝照常進行，沒有查出為什麼是這一種；改成兩種都算通過

### 待辦事項（TODO）
- 虛擬機續測 4-6 之後的步驟（D60 自動登入、登出再登入、手動升級與移除） → TODO.md

### 修改內容（Changes）
- GitHub 的 0.1.0 草稿刪除重建，改用 `9987116` 的打包檔；線上檔案的 SHA-256 與本機相符，仍是草稿
- 右下角圖示的右鍵選單新增「開啟網頁」（`app/tray.py`、`app/launcher.py`、四種語言）：不必先開設定視窗，每次重新讀設定檔；失敗時跳出訊息框，開啟與失敗都寫入 audit
- 使用者確認 D60 自動登入成功；`usage.md` 說明登出後要從圖示或設定 App 再開啟，不能從登入頁登入

### 待辦事項（TODO）
- 含右鍵選單的版本要重新打包並更新草稿 → TODO.md

## 2026-12-29

### 修改內容（Changes）
- push `be0626c`，重新打包 Windows、Linux 版並刪除重建 GitHub 的 0.1.0 草稿；線上檔案的 SHA-256 與本機相符，仍是草稿
- 做了新的虛擬機測試包（含右鍵選單步驟）
- 用 claude-security 以 high 強度掃描 `be0626c`：108 項發現（42 中、66 低，沒有高或嚴重），程式未修改；報告只放在本機，不進 git

### 問題與解法（Problems & Solutions）
- 掃描兩次碰到用量上限：135 個研究只有 61 個回來，185 個可疑點有 63 個沒有結論，所以這次結果不能當成完整檢查
- 發現都是讀程式推論，沒有實際執行；修正前要先重現

### 待辦事項（TODO）
- 處理安全掃描的結果 → TODO.md

### 修改內容（Changes）— 安全掃描第一批修正
- 清除隔離區與永久移除：從被管理的目錄到該項目之間有連結就拒絕；Linux／macOS 改為逐層以不跟隨連結的方式開啟再刪除（`executor/fsops.py`、`quarantine.py`、`runner.py`）
- Office 檔案：邊解壓邊限制大小，不再相信檔案自報的大小；頁數不是合理數字就不記（`plugins/office.py`、`content.py`）
- 操作紀錄：參數與錯誤訊息有大小上限；沒有有效 API key 的呼叫只記工具與 target；計畫欄位加長度上限；HTTP 請求內容上限 4 MiB（`services/atlas.py`、`plans.py`、`web.py`）
- 單一檔案不再讓整次掃描失敗：時間限制在資料庫能存的範圍，擷取結果與錯誤訊息先轉成一定能存的內容（`extractors/pipeline.py`、`platform/fs.py`、`names.py`、`surveyor/runner.py`）；超長日期與 1970 年以前的時間查詢時能正常顯示
- `architecture.md`、`architecture.html` 同步；`architecture.drawio` 沒有對應的敘述，不需修改

### 問題與解法（Problems & Solutions）
- 每一項都先寫測試，確認在舊程式會失敗再修正；其中 4 個測試第一次失敗是測試本身寫錯，改正後對舊程式重跑，確認問題存在
- 驗證：Windows 941 項通過；1 項因同時跑 9 組測試、服務 30 秒內沒啟動而失敗，單獨重跑通過。臨時 PostgreSQL 16 跑 540 項通過、0 失敗。Linux 只另外測了刪除函式，沒有跑完整測試；macOS 沒有測
- 臨時 PostgreSQL 第一次中途消失（WSL 閒置後關機），改在前景執行後重跑

### 待辦事項（TODO）
- 安全掃描其餘項目分批處理 → TODO.md

### 修改內容（Changes）— 補上安全掃描缺漏的檢查
- 程式未修改；逐一查證掃描中沒有結論的 63 個可疑點：59 個成立（52 個實際重現、7 個只由程式或設定判斷）、3 個第一批已修正、1 個不成立。細節與重現測試只放在本機的報告資料夾，不進 git
- 相依套件：Python 有 9 個套件存在已知漏洞，升級後都能取得修正版；npm 執行時用到的套件 0 筆，開發工具 13 筆
- 重新建置前端，產物與已提交的檔案完全相同；靜態分析（bandit）沒有新的弱點
- Linux（WSL）第一次跑完整的單元與整合測試（SQLite）：921 項通過、2 項失敗

### 問題與解法（Problems & Solutions）
- Linux 失敗的 2 項是測試預期中文訊息，而這台 WSL 的系統語言是英文；改成中文系統後通過，不是程式問題
- 第一次在 Linux 跑出大量錯誤，是測試指令多設了 `FILEATLAS_LOG`，與程式的設定同名；拿掉後重跑
- 掃描仍有缺口：沒有人追查的 74 個位置，報告只列出 20 個；macOS 沒有測

### 待辦事項（TODO）
- 修正這次確認的弱點並升級有漏洞的套件 → TODO.md

### 修改內容（Changes）— 安全掃描其餘項目
- 以 9 個 subagent 分區並行修正，再合併、審查並測試；新增 8 個 `test_security_*.py`
- 執行計畫：上層資料夾逐層固定並拒絕連結；資料夾計畫綁定提出時的內容；目的地不能是掃描會略過的位置；單一計畫出錯不影響其他計畫與掃描；匯出腳本改寫格式並重新檢查敏感檔
- 掃描與擷取：敏感檔樣式不分大小寫、包含敏感資料夾底下，並新增多種憑證檔；路徑長度、深度、解壓大小、頁數與 CPU 時間都有上限；migration 0021 調整 PostgreSQL 的長路徑索引
- 存取：登入同時處理的數量有上限；檢查 Host，新設定 `web.allowed_hosts`；`/metrics` 的 target 統計與白名單規則收緊；masked 不再顯示不像副檔名的文字；內文搜尋限次數
- App 與網頁：設定 App 多一個分頁專用的驗證值；開啟網頁前先確認對方是真的服務；看不見的字元顯示成代碼；核准視窗先顯示系統計算的內容，並列出沒有索引的檔案數；安裝到自訂資料夾時收緊權限
- 套件：升級 9 個有已知漏洞的 Python 套件與前端開發工具，`pyproject.toml` 提高 wcmatch、Pillow、pypdf 的下限
- `architecture.md`、`architecture.html`、`usage.md`、`nas-mount.md`、`ui-guidelines.md` 同步；`architecture.drawio` 沒有對應的敘述，不需修改

### 問題與解法（Problems & Solutions）
- PostgreSQL 測試找到 2 個只在該資料庫出現的問題：沒有資料時的加總會得到上限值；錯誤訊息的 DETAIL 仍帶出資料列內容。兩者都已修正
- Linux 有 3 項測試失敗，原因是測試指令用了相對的匯入路徑；改成絕對路徑後通過
- 各組副本的換行不同造成整檔衝突，改以 LF 重建各組變更後再合併；放回專案時保留每個檔案原本的換行
- 驗證：Windows 1356 項通過、0 失敗；Linux（WSL、SQLite）1309 項通過，另 3 項見上；臨時 PostgreSQL 16 共 730 項通過、0 失敗
- 沒有驗證：macOS、安裝程式實際安裝與升級、打包後的版本、真實的 SMB 與反向代理

### 待辦事項（TODO）
- 確認安全掃描剩餘風險是否接受 → TODO.md
- 修正後的版本重新打包，並在虛擬機測安裝與升級（打包前要先更新 uv，才有 Python 3.12.16）→ TODO.md

### 修改內容（Changes）— 內文搜尋開關與登入來源封鎖
- 資料夾沒有開啟 `content_index` 時，依內文搜尋改回錯誤並立即生效（原本回 0 筆，關閉後到下次掃描前仍搜尋得到舊內文）；`list_targets` 新增 `text_search`；網頁的內文欄位停用；設定 App 的說明改寫；設定範例改為預設關閉
- 網頁登入：同一個來源位址失敗 5 次封鎖 15 分鐘（不計算雜湊），帳號累計 20 次才暫停；audit 記錄來源位址；隔著不受信任的代理時維持原本只看帳號的限制（`services/webauth.py`）
- 四種語言、`architecture.md`、`architecture.html`、`usage.md` 同步，前端重新建置

### 問題與解法（Problems & Solutions）
- 使用者決定：masked 搬移的殘留視為代價，網頁帳號與超大資料夾的風險接受
- 驗證：Windows 完整測試 1368 項通過、0 失敗；Linux 與 PostgreSQL 只重跑受影響的測試，110 項與 84 項通過

### 修改內容（Changes）— 重新打包
- 以 `61d9de8` 重新打包 Windows、Linux 版（Python 3.12.16），刪除並重建 GitHub 的 0.1.0 草稿；線上檔案的 SHA-256 與本機相符，仍是草稿
- 新的虛擬機測試包：附上前一版安裝程式，增加「從前一版升級」7 步與內文搜尋開關 1 步

### 問題與解法（Problems & Solutions）
- `uv self update` 因 `uvx.exe` 使用中而失敗：先把執行中的檔案改名再更新，使用中的程式不受影響
- 打包檔檢查：啟動、開啟網頁自動登入、四種語言正常；用前一版建立的資料庫能升級到 migration 0021 並重新掃描；打包檔沒有本機路徑
- 安裝程式沒有實際安裝過，等虛擬機測試

### 待辦事項（TODO）
- 用新的測試包在虛擬機驗收 `61d9de8` 的安裝與升級 → TODO.md

## 2026-12-30

### 修改內容（Changes）
- 在 Windows 11 虛擬機驗收 `61d9de8` 的安裝程式：39 項中 38 項通過、0 失敗，1 項（虛擬機快照）未確認；由虛擬機裡的 Claude Code 操作，登出再登入由使用者操作
- 更新 `todo.md` 的進度，加入驗收發現的 7 個問題；程式沒有修改

### 問題與解法（Problems & Solutions）
- 通過的範圍：自動測試 83 項、從 be0626c 升級（資料夾與 key 保留）、手動安裝、設定與使用、登出再登入、保留資料與刪除資料的移除；被掃描的檔案沒有改變
- 沒有測到：不同版本號之間的升級、Firefox 以外的瀏覽器、計畫確認視窗、拖曳邊框縮放

### 待辦事項（TODO）
- 修正虛擬機驗收發現的 7 個問題 → TODO.md

### 修改內容（Changes）— 修正驗收發現的 7 個問題
- 權限警告：已裝在 `%LOCALAPPDATA%\Programs`、或該位置也受影響時，改為說明要修改那個資料夾的權限（`platform/service.py`、`server.shared_parent`）
- 設定視窗超出可用範圍時移回來，不再伸到工作列後面（`app/frame.py`）
- 系統匣行程在通知開啟網頁前先讓出前景權利（`app/tray.py`）
- 「服務」頁：常駐關閉時顯示「未開啟」，`Running` 等系統狀態改用介面語言顯示
- 安裝程式：原本就有設定時，完成頁改為說明設定、索引與 API key 都已保留，仍保留試用版提醒
- 頂列改用不透明底色；登入頁設定自己的分頁標題；四種語言、`ui-guidelines.md`、`installer-acceptance.md` 同步，前端重新建置

### 問題與解法（Problems & Solutions）
- Windows 完整測試 1372 項通過、2 項失敗：語言檔檢查認不得條件式裡的 key，改寫後通過；`test_update.py` 的一項單獨重跑 3 次都通過（測試在狀態變成 installing 與實際啟動之間檢查，電腦忙碌時會偶發失敗，沒有修改）
- 瀏覽器前景問題沒有在本機重現，修正效果要在虛擬機確認
- 前端 typecheck、lint、vitest、build 通過；安裝程式只確認能編譯，沒有執行

### 待辦事項（TODO）
- 重新打包，在虛擬機複查這 7 項 → TODO.md

### 修改內容（Changes）— 重新打包
- 以 `78b5642` 重新打包 Windows、Linux 版，刪除並重建 GitHub 的 0.1.0 草稿；線上檔案的 SHA-256 與本機相符，仍是草稿
- 虛擬機複查包：前一版改為 `61d9de8`，步驟縮為 12 步，只檢查這次的修正、升級與移除

### 問題與解法（Problems & Solutions）
- 打包檔檢查通過：啟動、開啟網頁自動登入、四種語言、沿用前一版的資料庫；沒有本機路徑

### 修改內容（Changes）— 虛擬機複查 `78b5642`
- 12 步全部通過：自動測試 83 項、從 `61d9de8` 升級、7 個修正、移除並刪除資料；被掃描的檔案沒有改變；程式沒有修改

### 問題與解法（Problems & Solutions）
- 修正 ↑ 2026-12-30：瀏覽器前景的修正「沒有重現、待確認」→ 已確認有效（瀏覽器被蓋住、最小化、完全沒開，從兩種圖示各試 2 次，都在 0.7 秒內成為前景）
- 設定視窗排到會超出工作列的位置時有移回，底部剛好停在工作區下緣

### 待辦事項（TODO）
- 計畫確認視窗還沒有在虛擬機驗收 → TODO.md

### 修改內容（Changes）— 計畫確認視窗驗收 `78b5642`
- 虛擬機全部通過：使用者親自按「拒絕」與「同意執行」；按之前與拒絕後檔案都沒有改變，同意後只改檔名，`plan undo` 還原成功；測試 key 撤銷後回 401；最後移除並刪除資料
- 視窗在提出後約 6～7 秒出現，在最上層但不取得鍵盤焦點（避免正在打字時誤按，D54）

### 待辦事項（TODO）
- 設定 App 的操作紀錄沒有顯示是哪一份計畫 → TODO.md

### 修改內容（Changes）— 公開 0.1.0
- 使用者在 GitHub 公開 0.1.0（`v0.1.0` 指向 `78b5642`）；未登入下載四個檔案，與驗收過的版本完全相同
- 虛擬機依發行說明驗收通過：下載、SmartScreen 警告（使用者親自選「仍要執行」）、安裝、掃描、「檢查更新」顯示已是最新版、移除並刪除資料

### 待辦事項（TODO）
- 「使用教學」的「連接 agent」還沒連線就顯示已完成：設定 App 自己的操作紀錄也算進去 → TODO.md
- 發行說明：說明 SHA256SUMS.txt 的用途、統一 Windows 路徑寫法 → TODO.md

### 修改內容（Changes）— 0.1.0 公開後的顯示修正
- `src/web/src/settings/views/GuideView.vue`：「連接 agent」只看 agent（REST、MCP）的成功呼叫，設定 App 自己的操作不算
- `src/web/src/settings/views/AuditView.vue`、四種語言的 `app.json`：紀錄帶有計畫編號時，「說明」欄先顯示「Plan #編號」
- 新增 `GuideView.test.ts`、`AuditView.test.ts`；重新建置前端；更新 `docs/ui-guidelines.md`
- 還沒重新打包，公開的 0.1.0 不受影響，下一版才會生效

### 修改內容（Changes）— 0.1.0 發行說明
- `docs/release-notes-0.1.0.md` 與 GitHub 的 0.1.0 頁面：說明 `SHA256SUMS.txt` 的用途與核對指令、統一 Windows 路徑寫法、已知限制加上「使用教學」的完成狀態；下載檔與標籤沒有變動

### 修改內容（Changes）— 設定檔提示與偶發失敗的測試
- `src/fileatlas/config.py` 新增 `unknown_keys()`：列出設定檔中不認得的欄位（含 targets 底下），只回傳名稱、不含設定值
- `cli.py` 印在 stderr、`worker.py` 重新載入時寫進日誌、設定 App 的「資料夾」與「設定」頁顯示提示；四種語言都有，不影響能不能修改設定
- `test_update.py`：等背景工作真的結束，不再用固定的 0.05 秒
- `test_ui_e2e.py`：換頁前先清掉上一頁

### 問題與解法（Problems & Solutions）
- `test_ui_e2e.py` 換頁後的等待會被上一頁滿足：載入慢時偶發失敗，也可能檢查到上一頁卻通過；延遲載入頁面程式後重現（要看「搜尋」，實際是「瀏覽」）
- `test_update.py` 在啟動安裝程式前延遲 0.3 秒，重現 3 項失敗

### 修改內容（Changes）— 整理待辦
- 使用者確認後勾選三項：檢查 M16、完善 Windows 安裝流程、處理 2026-12-29 安全掃描的結果（macOS 仍沒有測試，留在原本的待辦）

### 修改內容（Changes）— 容量圖
- 使用者確認設計後，在唯讀網頁的「瀏覽」頁加入「清單／容量圖」切換（`?view=map`），預設仍是清單；用既有的 `tree` 查詢，沒有新增端點、權限或套件
- 新增 `src/web/src/utils/treemap.ts`（排版）、`components/SizeMap.vue`；麵包屑與資料夾連結換頁時保留容量圖；四種語言都有文字
- 未列出的項目（每層超過 200 項）也占面積，占比才正確；切換用連結，不用放寬允許的按鈕清單
- 測試：排版（面積正比、不重疊、大小懸殊）、元件，以及瀏覽器測試（切換、往下、返回、手機寬度、masked 沒有真實檔名）

### 問題與解法（Problems & Solutions）
- 看實際畫面後調整：淺色的資料夾方塊太淡，改用較深的主色；窄方塊的占比會被截斷，改成只寫大小

### 待辦事項（TODO）
- 使用者用自己的資料確認容量圖 → TODO.md

### 修改內容（Changes）— 0.1.1 測試版
- 版本改為 0.1.1（`pyproject.toml`、`__init__.py`、`uv.lock`、`package.json`、`package-lock.json`），新增 `docs/release-notes-0.1.1.md` 草稿；README 與專案頁仍是已公開的 0.1.0
- 打包 Windows、Linux 版並通過冒煙測試；沒有公開，也沒有建立 GitHub 草稿
- 打包檔檢查：版本、圖示、四種語言、開啟網頁自動登入、沒有本機路徑；0.1.0 建立的索引換成 0.1.1 後可以使用與掃描
- 虛擬機測試包：第一次測不同版本號之間的升級（公開的 0.1.0 → 0.1.1），並檢查拒絕換回舊版
- 驗證：Windows 1379 項通過、0 失敗；Linux（SQLite 與臨時 PostgreSQL 16）2045 項通過、4 個失敗，修正測試後在 Linux 以 SQLite 重跑該檔案，63 項通過；PostgreSQL 沒有重跑

### 問題與解法（Problems & Solutions）
- `test_json_logs.py` 在電腦忙碌時，服務超過 30 秒才啟動而失敗；上限改為 90 秒
- `test_app_admin.py` 有 2 項在英文系統的 Linux 失敗：程式依系統語言顯示英文，測試只比對中文；測試固定使用繁體中文

### 待辦事項（TODO）
- 以測試版驗收後發行 0.1.1 → TODO.md

### 修改內容（Changes）— 0.1.1 虛擬機升級測試
- 在 Windows 11 虛擬機測試公開的 0.1.0 → 0.1.1，11 步全部通過：位置、資料夾、檔案數、API key、登入時啟動都保留，拒絕換回 0.1.0；容量圖、使用教學、設定檔欄位提示、修改與停用資料夾、移除都正常，測試資料沒有改變
- `src/scripts/smoke_installer.py`、`smoke_exe.py`：通過後刪除自己建立的暫存資料夾，失敗時保留以便查看；這兩個檔案不在安裝檔裡，不用重新打包
- 驗證：`smoke_exe.py` 用 0.1.1 免安裝版重跑通過，沒有新增暫存資料夾；`smoke_installer.py` 的清理還沒有在虛擬機重跑
- 未驗證：實際登出再登入後的自動啟動、SmartScreen（安裝檔沒有下載標記）、大型資料夾的升級

### 問題與解法（Problems & Solutions）
- 設定視窗關閉再開，仍顯示上一次的「已重新啟用」：只影響顯示，為了讓公開的檔案和測過的相同，留到下一版修正

### 待辦事項（TODO）
- 設定視窗重新開啟時清掉上一次的操作結果 → TODO.md

### 修改內容（Changes）— 容量圖依檔案類型上色
- 使用者確認容量圖可用，要求不同檔案類型用不同顏色並維持半透明：`utils/filetype.ts` 依副檔名分成圖片、影片與音訊、文件、壓縮檔與安裝檔、程式碼與資料、其他；方塊用半透明底色加左側實色線
- 圖例只列這一層有的類型，說明列與無障礙名稱也寫出類型；四種語言、`--type-*` token、`docs/ui-guidelines.md`、使用手冊同步更新
- masked 的假名原本就保留副檔名，上色沒有多透露資訊；沒有修改 API
- README、`docs/agent-setup.md`、專案頁改成 0.1.1；專案頁換成容量圖的示範畫面
- 重新打包 0.1.1（取代先前沒有顏色的測試版，版本號相同）
- 驗證：Windows 1379 項通過、0 失敗（含瀏覽器 e2e 18 項），前端 95 項通過；Windows 與 Linux 打包檔冒煙測試通過，內含的網頁檔案與專案相同；Linux 完整測試與虛擬機升級測試沒有用這一份重跑，兩者之後只改了網頁前端與介面文字

### 問題與解法（Problems & Solutions）
- 現成的配色在紅綠色盲或一般視力下有幾組太相近；改用程式找出淺色、深色各一組，與資料夾的主色兩兩比對都通過檢查

### 修改內容（Changes）— 0.1.1 公開與直接升級測試
- 0.1.1 已公開：不登入重新下載 4 個檔案，檢查碼相符，也和本機打包的檔案相同；標籤指向 `4ee7b19`
- 在 Windows 11 虛擬機安裝公開的 0.1.0，按「檢查更新」→「下載並升級」升級到 0.1.1，約 53 秒完成：安裝位置、設定檔、索引、API key 不變，設定視窗與常駐服務自動恢復，再次檢查顯示已是最新版；容量圖依類型上色並有圖例
- 測完已移除，原有的測試檔案沒有改變；只更新 `todo.md`、計畫網頁與本檔，沒有修改程式
- 未驗證：瀏覽器下載時的 SmartScreen、實際登出再登入後的自動啟動、臨時服務或掃描進行中時升級

### 問題與解法（Problems & Solutions）
- 發現兩個只影響顯示的狀態提示問題（升級後的「服務沒有執行」、關閉常駐後的「另一個 FileAtlas 服務正在執行」），以及升級後安裝檔仍留在 `updates`；都沒有影響升級，留到下一版處理

### 待辦事項（TODO）
- 「資料夾」頁的服務提示自動更新 → TODO.md
- 關閉常駐後的短暫錯誤提示 → TODO.md
- 確認升級後的安裝檔會自動刪除 → TODO.md

### 修改內容（Changes）— 設定視窗的四個小問題（下一版）
- 「資料夾」頁：「服務沒有執行」的提示顯示期間，每 10 秒再查一次，服務啟動後自己消失
- 關閉常駐：等服務不再回應才回報（`app/control.py`），不再把剛關掉的服務當成別人啟動的
- 視窗關到系統匣再打開：清掉上一次的成功訊息並馬上更新狀態；關閉期間暫停定期查詢（`app/launcher.py` 通知頁面，`settings/away.ts`）
- 升級後的安裝檔：在背景重試刪除最多 2 分鐘，只刪開始時就有的檔案（`app/update.py`）
- `docs/ui-guidelines.md` 加入視窗關到系統匣時的規則
- 驗證：新測試在舊程式上都失敗、修正後通過；Windows 1383 項通過、0 失敗（含瀏覽器 e2e 18 項），前端 99 項通過；用真實的設定視窗確認「資料夾」頁關閉再打開後訊息已清掉
- 未驗證：Linux 沒有重跑；沒有重新打包，安裝版的關閉常駐與升級後刪除安裝檔要等下一版確認

### 問題與解法（Problems & Solutions）
- WebView2 視窗隱藏時不會觸發 `visibilitychange`，只靠瀏覽器事件無效；改由程式用 `run_js` 通知頁面（`evaluate_js` 會用到 eval，不合 CSP）

### 待辦事項（TODO）
- 下一版以安裝版確認關閉常駐與刪除安裝檔 → TODO.md

### 修改內容（Changes）— README 四種語言與 Linux 測試
- 新增 `README.en.md`、`README.ja.md`、`README.zh-Hans.md`，四份互相連結；註明連結的文件與 CLI 輸出目前只有繁體中文，內容不一致時以繁中版為準
- 給 agent 的安裝提示也翻譯，並要求 agent 用使用者的語言溝通
- `README.md` 加上語言連結，設計決策的範圍更正為 D1~D60
- 新增 `test_readme_translations.py`：版本、下載檔名、連結、指令或標題層級和繁中版不同時失敗
- 驗證（`c951604`，Linux SQLite＋臨時 PostgreSQL 16）：2056 項通過、1 項失敗；修正測試後在 Linux 以兩種資料庫重跑該檔案，24 項通過，沒有再跑一次完整測試；README 的 7 項測試在 Windows、Linux 都通過
- 未驗證：英文、日文、簡體中文沒有母語人士校對

### 問題與解法（Problems & Solutions）
- `test_clock_skew_widens_the_recheck_window` 在電腦忙碌時失敗：檔案只設成 5 秒前，建立資料庫與掃描超過約 7 秒就不成立；單獨重跑 12 次都通過。改用較大的時間差，並確認拿掉程式的誤差計算時測試仍會失敗

### 修改內容（Changes）— 0.1.2 測試版
- 版本改為 0.1.2（`pyproject.toml`、`__init__.py`、`uv.lock`、`package.json`、`package-lock.json`），新增 `docs/release-notes-0.1.2.md` 草稿；README 與專案頁仍是已公開的 0.1.1
- 打包 Windows、Linux 版並通過冒煙測試；沒有公開，也沒有建立 GitHub 草稿
- 打包檔檢查：網頁檔案與專案相同，沒有本機路徑
- 虛擬機測試步驟：沒有背景的 agent 照公開 README 安裝 0.1.1，再升級到 0.1.2 確認 4 個修正；0.1.2 還沒公開，所以用與直接升級相同的位置與參數執行安裝檔，下載的部分要等公開後再測
- 未驗證：安裝檔還沒有實際安裝；提高版本後沒有重跑完整測試（只改版本號與發行說明）

### 待辦事項（TODO）
- 虛擬機驗收後發行 0.1.2 → TODO.md

## 2026-12-31

### 修改內容（Changes）
- 由 agent 自動安裝與連線（D61，使用者決定）：使用者在對話中同意免責說明全文、指定資料夾並同意建立 key 後，其餘由 agent 完成
- 新增 `fileatlas apikey connect <agent> --targets …`（`src/fileatlas/connect.py`、`cli.py`）：key 固定 observe、必須指定 target，直接寫進 Codex 或 Claude Code（只限 Windows）的 MCP 設定，不顯示 key；已有同名設定時拒絕，寫入失敗就刪除 key
- 改寫 `docs/agent-setup.md`；四份 README、專案頁、`usage.md`、`architecture.md`／`.html`、`CLAUDE.md`、0.1.2 發行說明同步。`architecture.drawio` 沒有相關內容需要修改
- 新增 `test_connect.py`；重新打包 0.1.2 測試版與虛擬機測試包（未公開）
- 修正 ↑ 2026-12-30：虛擬機測試改為先升級現有的 0.1.1，再由新的 agent 照新說明安裝 0.1.2（原本的說明把安裝、加入資料夾與建立 key 都留給使用者，不符合自動安裝的目的）

### 驗證
- Windows 全套 1400 通過、27 略過、0 失敗；Linux（SQLite＋PostgreSQL 16）只測新指令、權限與 README，36 通過
- 用真的 Claude Code 與 Codex（獨立設定）執行新指令：Claude Code 已連上測試服務；Codex 只確認設定讀得到，沒有實際查詢
- 兩個平台的打包檔都通過啟動測試；打包後的 Windows 程式也執行過新指令

### 問題與解法（Problems & Solutions）
- 第一次虛擬機測試：安裝完成但沒有加入資料夾與連線，紀錄裡沒有任何查詢，agent 列出的檔案不是來自 FileAtlas → 說明改為由 agent 完成這些步驟，並要求用 FileAtlas 的工具確認

### 待辦事項（TODO）
- 虛擬機測試：安靜安裝與新的 agent 流程還沒有在安裝版上實測 → TODO.md

### 虛擬機測試結果（0.1.2 測試版）
- 從 0.1.1 升級通過：約 33 秒，設定、索引與 key 保留；下載的安裝檔數秒內刪除；「服務沒有執行」在服務恢復約 5 秒後消失；關閉常駐沒有誤報；關閉視窗再打開後訊息清除
- 移除後沒有殘留；新開的 Claude Code 照新說明完成安靜安裝、設定、掃描、常駐與連線，權限維持 observe，沒有顯示 key（使用者確認）
- 查詢時有呼叫 FileAtlas，但也同時用 PowerShell 查看家目錄；使用者另外回報 Codex 會自行尋找資料夾路徑。連線成功不代表 agent 只用 FileAtlas
- 日誌中每次新連線的第一個請求是 400，隨即重新連線成功；用真的 Claude Code 在本機也重現，不影響使用。4 次工具呼叫只有 2 筆 agent 紀錄，`help` 依設計不寫入（日誌沒有工具名稱，另外 2 次是否為 `help` 是推論）
- 這台虛擬機有要求「先問再做」的全域規則，因此「先問完才動手」不能完全歸功於安裝說明

### 修改內容（Changes）— 安裝後加入 skill
- 使用者決定：skill 由 agent 自己加入，不放進安裝程式或 `apikey connect`；不做 Codex 的禁止讀取設定
- 四份 README 與專案頁要貼給 agent 的文字加上一句；`docs/agent-setup.md` 新增步驟 6（預設加入，使用者可以拒絕；已有同名 skill 時不覆蓋），`architecture.md`／`.html` 與發行說明同步
- 驗證：在暫存資料夾照文件執行複製指令，內容與程式附的 skill 相同，第二次執行不覆蓋；README 測試 7 通過
- 未驗證：agent 實際照做，以及加入後是否較少直接存取資料夾
- 修正 ↑ 未驗證：使用者在虛擬機試過加入 skill 後的行為，認為問題不大；沒有留下逐次結果
- 先 push 再發行：`docs/agent-setup.md` 需要 0.1.2，發行前照新說明安裝會找不到安裝檔

### 發行準備（0.1.2）
- 四份 README 與專案頁的版本、下載檔名與發行說明連結改成 0.1.2；0.1.2 發行說明補上由 agent 安裝的連結
- 草稿沿用虛擬機測過的同一份打包檔：打包後只改了文件，影響打包內容的檔案沒有變動，`release.py` 會再檢查一次

### 0.1.2 已公開
- 使用者發布 0.1.2；不登入重新下載 4 個檔案，檢查碼與本機、`SHA256SUMS.txt` 相同；標籤指向 `94d3df0`，標為最新版；發行說明與專案內的檔案一致，說明中的連結與 agent 要讀的文件都能開啟

### 修改內容（Changes）— README 改以英文為主
- 使用者要求：`README.md` 改為英文版（GitHub 首頁顯示），繁中版移到 `README.zh-Hant.md`，不再有 `README.en.md`；四份最上方都有語言連結，順序相同
- `test_readme_translations.py` 改以英文版為比對基準；`CLAUDE.md` 的資料夾說明同步

### 修改內容（Changes）— 四種語言的架構圖
- 新增 `docs/images/architecture.en.svg`、`architecture.ja.svg`、`architecture.zh-Hans.svg`，四份 README 各用自己語言的圖；翻譯在 `docs/architecture.i18n.json`，以 `src/scripts/export_architecture.py`（需要 draw.io 桌面版）匯出
- `architecture.drawio` 的「REST API」「設定 App」兩格文字縮短，原本會超出框線
- 新增 `test_architecture_images.py`：缺翻譯、圖檔沒有重新匯出、README 用錯語言的圖都會失敗；`architecture.md`、`CLAUDE.md` 說明同步

### 問題與解法（Problems & Solutions）— 架構圖
- 繁中圖檔是舊的，少了計畫確認視窗：drawio 之後改過但沒有重新匯出 → 重新匯出，並以測試比對圖中文字
- 圖會跟著系統切換深淺色，但背景透明，深色系統配淺色網頁時看不到連線 → 背景跟著深淺色一起切換
- 未驗證：三種翻譯沒有經過母語人士校對

### 修改內容（Changes）— 四種語言的流程圖
- 使用者要求：掃描、查詢、變更計畫三張流程圖也做英文、日文、簡中版（`docs/images/*-flow.<語言>.svg`）；四份 README 在架構圖下方加上連結，匯出腳本與測試涵蓋全部 16 張
- 翻譯前先更正繁中原稿：查詢圖的 403 改為 404（§6.2）；變更計畫圖加上計畫確認視窗（D54）與關閉詢問（D55）

- 推送前檢查把圖檔內嵌的 PNG 備援圖誤判成 API key → 匯出時移除備援圖，16 張共約 15 MB 降到 1 MB 以下；以 Edge 比對前後畫面完全相同。不支援 foreignObject 的程式會看不到圖中文字

### 0.1.2 公開版補驗（虛擬機）
- 通過：從公開的 0.1.1 按「檢查更新」升級到 0.1.2，約 45 秒，設定、索引與常駐都保留，日誌沒有錯誤；下載的安裝檔在視窗重開後 2～3 秒自動刪除；關閉常駐沒有誤報「另一個 FileAtlas 服務正在執行」；移除後沒有殘留
- 未驗證：由 agent 從 GitHub 自動安裝；計畫確認視窗按 Enter 不會核准；瀏覽器下載時的 SmartScreen；登出再登入

### 待辦事項（TODO）
- 0.1.2 補驗剩下的項目 → TODO.md

### 0.1.2 公開版補驗（虛擬機，使用者操作）
- 新的 Claude Code 從 GitHub 讀說明完成安裝（使用者回報完成，沒有提供細節）
- 使用者要求搬移 demo 的檔案時，agent 先用命令列找目前的資料夾，再從安裝時留下的 `DEVLOG.md` 讀出實際位置，沒有先問 FileAtlas；之後載入 skill 並提出計畫，使用者中斷，沒有確認按 Enter 的結果

### 決定
- 曾提議修改安裝說明與 skill（不把實際位置寫進紀錄、先比對 `list_targets`），使用者決定不需要，已撤回

### 獨立資料夾重測（虛擬機，使用者操作）
- 沒有舊紀錄的資料夾中，「列出 demo 資料夾的檔案」：agent 先用命令列確認家目錄有沒有 demo，沒有才改查 FileAtlas；10 個檔案、2 個資料夾、4,739 bytes，和示範資料的檔案數相符
- 「把檔案整理到資料夾中」：observe 模式下提出計畫（2 個新資料夾、4 個搬移），說明只是建議、檔案沒有搬動，並給出可用的匯出指令；沒有繞過 FileAtlas
- 使用者決定：agent 從專案的 `DEVLOG.md` 讀出實際位置，屬於和「工作紀錄」功能的衝突，無法解決，不再處理

### 計畫確認視窗測試（虛擬機，使用者操作）
- 資料夾改為 organize 後重新提出計畫，使用者在確認視窗核准：6 個操作全部完成，4 個檔案都在預定位置，前後都是 10 個檔案、4,739 bytes（agent 以 FileAtlas 的執行結果與索引核對，沒有另外讀磁碟）
- 使用者確認按 Enter 不會誤觸「同意執行」
- 0.1.2 補驗完成；仍未驗證：瀏覽器下載時的 SmartScreen、登出再登入、macOS

### 修改內容（Changes）— 專案頁四種語言
- 使用者要求：專案頁做成英文（`/FileAtlas/`）、繁中（`/zh-Hant/`）、簡中（`/zh-Hans/`）、日文（`/ja/`）四個靜態網頁，右上角有語言選單，不自動依瀏覽器語言跳轉
- 計畫、容量圖、重複檔三個畫面以示範資料重新擷取，每種語言各有淺色與深色（`docs/site/images/<語言>/`）；非繁中頁的指令輸出是翻譯，頁面上有標明
- 更正過時內容：安裝段落原本寫「安裝檔尚未開放下載」，改為 GitHub Releases 下載連結
- 新增 `src/tests/unit/test_site_pages.py`：四頁的結構、版本、連結、指令不同，用到別種語言的截圖，或與 README 的版本、給 agent 的文字不同時會失敗
- `CLAUDE.md` 補上四頁要一起改

### 問題與解法（Problems & Solutions）
- 平板寬度時英文與日文的頁首超出畫面 → 960px 以下收起頁首選單
- 擷取畫面時發現網頁計畫頁兩個問題，使用者要求修正後再推送：
  - 「下一步」直接顯示後端給 agent 的 `next_step`（固定繁中）→ `PlanView.vue` 改依狀態顯示 `ui.plan.nextStep.*`（四種語言）；API 與 MCP 的 `next_step` 不變
  - 視窗較窄時指令框只看得到 `fileatlas plan` → `CommandBox` 的指令改成換行顯示全文，設定檔內容維持捲動
  - 移除不再使用的 `RichText.vue`，`docs/ui-guidelines.md` 同步；加上前端與瀏覽器測試
- 專案頁的計畫截圖是修正後的畫面，比公開的 0.1.2 新

### 待辦事項（TODO）
- 計畫頁的兩個修正隨下一版發行 → TODO.md

### 修改內容（Changes）— 0.1.3
- 使用者要求：把計畫頁的兩個修正放進 0.1.3。版本改為 0.1.3（`pyproject.toml`、`__init__.py`、`uv.lock`、`package.json`、`package-lock.json`），新增 `docs/release-notes-0.1.3.md` 草稿；README 與專案頁仍是已公開的 0.1.2

### 待辦事項（TODO）
- 打包、驗收並發行 0.1.3 → TODO.md

### 打包 0.1.3 測試版（未公開）
- 從 `273b7d4` 打包 Windows 安裝版、免安裝版與 Linux 版；Windows 完整測試 1442 項通過、27 項略過，兩個平台的冒煙測試通過
- 免安裝版與 Linux 版的介面檔案和 commit 完全相同，包含計畫頁的兩個修正；安裝程式的版本資訊為 0.1.3，沒有實際安裝
- 使用者決定：小改動不做虛擬機測試
- 未驗證：安裝版從 0.1.2 升級、Linux 與 PostgreSQL 完整測試沒有重跑

### 準備公開 0.1.3
- README 四份、專案頁四頁與 `docs/agent-setup.md` 的版本和下載檔名改成 0.1.3；公開之前，這些檔名在 GitHub Releases 還找不到
- 草稿沿用已核對的同一份打包檔，由 `release.py` 檢查打包後沒有改到會影響內容的檔案

### 公開 0.1.3
- 使用者 2026-12-31 發布 0.1.3；不登入下載 4 個檔案，與本機打包檔完全相同，檢查碼相符
- 0.1.3 是最新版本，標籤指向 `4a5b72a`；發行說明與文件一致，連結都能開啟
- 未驗證：安裝程式實際安裝、從 0.1.2 升級

### 修改內容（Changes）— 程式碼審查的 26 項修正
- 使用者要求修正 `executor`、`services` 審查列出的全部 26 項；在分支 `claude/focused-ptolemy-vrkgko` 完成，使用者同意後合併到 `main`（快轉）
- migration 0022：新增 `plans.holder`、`plan_ops.src_name_raw`、`quarantine_items.name_raw`／`hash_chunk`、`entries.hash_chunk`（都可為 NULL）
- 同時執行：
  - 開始執行前先鎖住 target 再檢查；心跳改由背景執行緒更新；被其他行程接手後，原本的行程不再動檔案或改寫結果
  - 核准與拒絕改用條件更新，不會互相覆蓋；內文搜尋先寫入紀錄再執行，同時送出也不能超過次數上限
- 還原與復原：
  - 改名、移除後還原會改回 NFD 或非 UTF-8 的原始檔名；中斷復原也用原始名稱尋找
  - 復原時比對 hash；只改大小寫的改名看實際名稱，並找回停在 `.fa-tmp` 的檔案
  - 已個別還原或清除的項目不再擋住整份 undo；target 停用時照樣還原，只是不重新掃描
- 隔離區：可清除連結與唯讀檔；手動刪除的項目可以結案；改了 `partial_hash_chunk_mib` 不影響舊項目；設定中已移除的 target 不再中斷整批清除
- 安全：有讀不到的子資料夾時拒絕操作與匯出；匯出腳本不能動 FileAtlas 自己的檔案，建立的隔離資料夾為 0700，也能處理連結
- 提出與查詢：move 必須有 `dest_dir`，不認得的欄位會被拒絕；取代檔名依 target 是否區分大小寫；極端的日期與數字不再回 500；含反斜線的路徑可以直接使用；重用的 id 不再顯示別的項目
- Docker 以 PUID 指定的使用者沒有帳號資料時，核准人記為 `uid:<n>`
- 新增 `test_review_fixes_executor.py`、`test_review_fixes_services.py`；`architecture.md`／`.html`、`usage.md` 同步，`architecture.drawio` 沒有相關內容需要修改

### 問題與解法（Problems & Solutions）— 審查修正
- 部分 hash 加上每段大小後沒有提高擷取器版本：否則升級後每個檔案都要重讀。舊資料沒有這個值，沿用目前的設定；比對不符時訊息會提示改回原本的設定
- 取代的舊檔已清除時，那一步維持執行後的狀態並回報失敗（搬回新檔會讓目的地變空），但會繼續還原更早的步驟

### 驗證
- Linux 完整測試（SQLite＋PostgreSQL 16）：2302 項通過、100 項略過（主要是 Windows 專有）、0 失敗
- 未驗證：Windows、macOS 沒有實機執行；PowerShell 匯出腳本只檢查產生的內容；Windows 唯讀檔與不分大小寫的磁碟以模擬方式測試

### 待辦事項（TODO）
- 在 Windows 實測：唯讀檔的清除、只改大小寫的改名中斷後復原、含連結的 PowerShell 匯出腳本

### 評估審查修正（Windows 實測）
- 使用者要求評估並合併 26 項審查修正：逐段讀過，沒有違反專案規則，也沒有新增核准或刪除檔案的途徑；本機 `main` 快轉到 `cdb246e`
- 修正 `executor/export.py`：匯出的 `.sh` 建立隔離資料夾時改用 `umask 077`，再嘗試 `chmod 700`
- 新增 `test_review_fixes_windows.py`（16 項）：以真實的唯讀檔、junction、PowerShell 腳本與 NTFS 改名中斷測試

### 問題與解法（Problems & Solutions）— 評估審查修正
- 審查修正的 `mkdir -m 700` 在 Git Bash 會回報不能改權限，整份 `.sh` 腳本因此中止（Windows 有 5 項測試失敗）→ 改權限失敗時不中止；Linux 上仍是 0700
- 修正 ↑ 2026-12-31：Windows 沒有實機執行、三項待實測 → 都已在 Windows 實測通過

### 驗證 — 評估審查修正
- 完整測試跑的是匯出腳本修正前的程式：Windows 1495 項通過、5 項失敗；Linux（SQLite＋PostgreSQL 16）2301 項通過、1 項失敗
- 修正後重跑匯出腳本相關測試，Windows 與 Linux 都通過；Linux 失敗的是速度測試，當時負載高，單獨重跑 3 次都通過
- 以 0.1.3 建立的測試資料庫升級：舊計畫可執行與還原，中斷的計畫可復原，隔離項目可清除；同時送出 40 次內文搜尋只有 30 次通過
- 未驗證：安裝程式從 0.1.3 升級、macOS、真實 NAS

### 待辦事項（TODO）
- 使用者完成更全面的測試後，提高到 0.1.4 並打包 → TODO.md

### 修正第二次程式碼審查的 2 項問題
- `executor/runner.py`：`undo` 沒有可還原的步驟時，先確認仍持有這份 Plan，再一次寫入最終狀態；原本分兩次寫，會蓋掉中間取得這份 Plan 的行程，讓它在搬檔案途中停止
- `cli.py`、`app/approvals.py`：拒絕計畫時若剛好在別處核准，`plan watch` 會說明原因並繼續等下一份，確認視窗會顯示原因；原本分別是指令中止與 500 錯誤
- 新增 6 項測試（`test_review_fixes_executor.py`、`test_plan_watch.py`、`test_approvals.py`），修正前都會失敗

### 驗證
- Windows：計畫確認視窗、`plan watch`、執行器與前兩次審查修正的相關測試都通過；沒有重跑全套
- 未驗證：這 2 項修正沒有在 Linux 與 PostgreSQL 上重跑

### 修正完整程式碼審查的 10 項問題
- `surveyor/rules.py`、`surveyor/runner.py`（`follow_symlinks: true` 時）：
  - 經由連結的檔案改用與一般項目相同的敏感規則判斷：不分大小寫，也看真正位置的上層資料夾
  - 經由連結的資料夾等真正的資料夾都掃完才掃；指向根目錄或已掃過的資料夾就略過，原本從連結索引的項目會配對到真正的路徑
- `surveyor/runner.py`：檔案改過但算 hash 時讀取失敗，清掉舊 hash 並在下次掃描重讀；雲端佔位檔改過時，清掉舊的 hash、特徵與內文
- `extractors/plugins/text.py`、`content.py`：超過 64 KiB／256 KiB 的中文、日文文字檔，讀取上限切在字的中間時也判斷得出編碼
- `extractors/plugins/office.py`：舊格式 Office 檔的 UTF-8 標題與作者不再是亂碼
- `services/atlas.py`：`search_files` 對資料夾以底下的總大小排序與篩選，和顯示的大小一致
- `cli.py`：`apikey create`、`user add` 的 `--targets` 有寫但沒有內容時拒絕，不再當成全部
- `config/fileatlas.example.yaml`、`docs/usage.md`：每週日的全量掃描改寫 `sun`，並說明數字 `0` 是星期一
- 設定 App 的紀錄頁：日期篩選與匯出 CSV 以使用者的時區為準；重新建置 `src/fileatlas/app/static`
- 新增 `test_review_fixes_scan.py`，並在 `test_config.py`、`AuditView.test.ts` 補測試；修正前都會失敗
- `docs/architecture.md`：補上連結與雲端佔位檔的處理方式

### 問題與解法（Problems & Solutions）
- 文字、內文與 Office 擷取器的版本提高，更新後第一次掃描會重讀所有檔案；不這樣做，已經記錯的編碼、內文與標題要等到全量掃描才會更正
- 排程的數字星期沒有自動換算成一般 crontab 的意思：會讓已經照 APScheduler 寫法設定的人換一天執行，所以只改範例與說明
- `test_extractors.py`：檢查「版本改變就重新擷取」的測試寫死版本 2，改成以目前版本加一

### 驗證
- Windows 全套：1537 項通過、65 項略過，1 項失敗（上一條的測試），修正後該檔 53 項通過
- Linux＋PostgreSQL 16 全套：2344 項通過、111 項略過
- 前端：型別、ESLint 與 102 項單元測試通過；`/ui` 的產物沒有改變
- 未驗證：沒有用真實的 NAS 或雲端同步資料夾實測，雲端佔位檔以模擬的方式測試

### 修改內容（Changes）— 索引過期警告與只列清單的掃描（0.1.5，D62、D63）
- 使用者決定；在分支 `claude/0.1.5-stale-index` 開發，先做 Linux，還沒合併、沒有改版本號
- 過期警告（`services/freshness.py`）：
  - 每個查詢結果開頭附上資料時間；錯過該資料夾自己的排程、掃描失敗、從沒掃描過等情況加上警告，`not_found` 也附上
  - 只讀資料庫，不會觸發掃描；只有時間與固定文字，masked 與 clear 相同
  - `/ui` 與計畫確認視窗以 `IndexNotice.vue` 顯示，四種語言
- 掃描：
  - 新增 `list` 模式：只更新清單，新增與變更的檔案標成待讀（`extract_sig = "pending"`），沒有 migration
  - 常駐服務在開機或睡醒 10 分鐘後補掃錯過的排程，只列清單（`worker.py`）
  - 待讀的內容分批補讀（`surveyor/content.py`）；依電腦有沒有人在用決定速度（`platform/activity.py`，目前只有 Linux 桌面能判斷）
  - `trigger_scan` 加上 `mode`，**預設由增量改成只列清單**；REST 相同，`full=true` 照舊可用
  - agent 觸發與補掃的增量掃描限速；排程、「立即掃描」與 CLI 不變
  - systemd 使用者服務加上 `Nice=10`
- 附的 skill 四種語言加上資料時間與選擇掃描種類的說明
- 文件：`architecture.md`／`.html`、`usage.md`、`ui-guidelines.md`、`CLAUDE.md`、四份 README（決策編號）、兩階段掃描草案與 `todo.md`

### 問題與解法（Problems & Solutions）— 索引過期警告
- 只列清單後，變更過的檔案若留著舊 hash，重複檔與搬移判斷會用錯 → 立即清掉，補讀時再補上變更歷史的 hash
- 還沒讀內容的檔案沒有 hash，不計入分母會把「幾個檔案搬進新資料夾」誤判成整個資料夾搬移 → 計入分母
- inode 不可靠的磁碟只列清單會認不出搬移 → 只讀大小相同的候選，合計最多 512 MiB
- `test_plans.py` 比對兩次回應完全相同，但資料時間加入後 token 估計值會隨 agent 自己輸入的長度改變 → 改成檢查估計值是否正確，再比對其餘內容

### 驗證 — 索引過期警告
- Linux：SQLite 與單元測試 1603 項、PostgreSQL 16 測試 898 項通過；前端型別、ESLint 與 108 項單元測試通過
- 實際執行 `serve`（30,320 個項目，把上次掃描改成三天前）：查詢先顯示過期警告，之後自動補掃，約 5 秒更新清單並認出搬移的資料夾，再補讀 800 個檔案；以 MCP 觸發 `list` 與 `incremental` 正常。等待時間縮短為 8 秒測試，實際是 10 分鐘
- 未驗證：
  - Windows、macOS 沒有執行；Windows 的閒置判斷與加快列清單還沒做，一律限速讀
  - 真實桌面上的閒置判斷只用模擬的 systemd-logind 回應測試；沒有在實際睡眠後喚醒的電腦上測試
  - 網頁與確認視窗沒有在瀏覽器看過，也沒有跑 e2e 測試（這個環境沒有瀏覽器）

### 待辦事項（TODO）— 索引過期警告
- 在 Windows 跑完整測試並檢查畫面 → TODO.md
- `docs/architecture.drawio` 的掃描流程圖補上 `list` 模式並重新匯出（需要 draw.io 桌面版）；`FileAtlas_計畫.html` 沒有重新產生（產生工具不在專案內）

## 2027-01-01

### 修改內容（Changes）— 修正安全掃描的發現
- 2026-12-31 以高強度掃描整個專案，中度與低度共 168 項，分 13 組修正、逐組審核後合併；每組都有新的測試（`test_sec2_*.py`）
- 執行器：搬動前記下內容的參考值（`executor/seal.py`，migration 0023），搬移後、放回、還原與中斷復原時都和它比對；Windows 的檔案操作改為相對於已開啟的上層資料夾；沒有人核准過的計畫在執行前重新確認設定與 key
- 計畫：提出時就檢查會因搬移而失效的規則；每把 key 有提出數量的上限；取代相同檔案前逐位元組比對；PostgreSQL 新增路徑索引（migration 0024）
- 掃描：分段寫入，讀檔太久時讓給其他工作，中斷後接續配對搬移；Windows 以資料夾 handle 列舉（`platform/winfs.py`）；連結指向的位置也套用排除與敏感檔規則
- 查詢：排除與敏感檔規則改了之後立即生效（`surveyor/current_rules.py`）；masked 與很小的檔案不回傳真正的 hash；沒有通過驗證的呼叫合併記錄
- 內容擷取：PDF、Office 與圖片有時間與大小上限；`pypdf` 最低版本改為 7.4.2
- 網路與登入：沒有有效的 key 時 MCP 連不上；埠被占用時不啟動（`listen.py`）；登入 session 分成 cookie 與頁面的 key 兩半，服務重新啟動就失效；登入失敗的次數改為逐步恢復
- 設定 App、`apikey connect`：以資料庫內容確認埠上的服務是自己的；資料夾根目錄改指向別處時停止掃描與計畫
- 匯出的腳本：匯出前做與執行器相同的檢查；腳本逐層確認資料夾，第二次搬移失敗時放回原位
- 安裝程式：不安全的位置不能新安裝；排程工作只認自己的
- 顯示：名稱中看不見的字元與多餘的空白寫成代碼，由右至左的文字不會讓兩個路徑看起來一樣（`NameText.vue`）
- 文件：`docs/architecture.md`／`.html`、`docs/usage.md`、`docs/ui-guidelines.md`、`docs/nas-mount.md`、`docs/agent-setup.md`、`config/fileatlas.example.yaml`；`architecture.drawio` 沒有對應的內容，不用改

### 使用者會注意到的改變
- 升級後第一次掃描會重新讀取檔案；網頁要重新登入，以網址連線的 agent 不用重新連線
- 升級前移入隔離區的項目，還原時要先檢查內容再加 `--accept-unverified`；搬移後改過的檔案用 `plan undo` 也一樣
- 資料夾在上次掃描後有變動時，搬移、改名與移除會失敗，要重新掃描並重新提出
- 使用假名的 key 提出搬移一律要核准；關閉詢問時，移除含有未索引檔案的資料夾仍要核准
- 自行改過 Docker 設定檔的人，要在 `web.allowed_hosts` 加上 `web` 與 `worker`；以 `nas.lan` 這類名稱連線的也要加上

### 問題與解法（Problems & Solutions）
- 各組分開通過的測試，合併後有 9 項失敗：兩組對同一件事有不同的檢查時機（在提出時就拒絕，原本等到執行或匯出）→ 測試改為先提出再改設定，兩個時機都檢查
- 合併後執行器以舊的方式讀取目錄白名單 → 改用與查詢相同的方式，不分大小寫的資料夾先換成索引中的寫法
- 有些檔案系統（FAT、mergerfs）搬移後 inode 會變，復原時會誤判成別的項目 → 沒有可比的 inode 時比對內容
- 審核時另外發現：剛被排除、還沒重新掃描的資料夾仍可當成目的地 → 提出時視同不存在，執行時拒絕
- 移除資料夾時用到只有 Windows 才有的常數，Linux 上的計畫會失敗 → 改用各平台共用的連結判斷；Windows 全套測試看不出來，要在 Linux 跑過才算完成

### 驗證
- Windows 全套：1994 項通過、91 項略過，2 項失敗（匯出腳本遇到 Windows 不允許的檔名），修正後重測相關的檔案都通過
- Linux＋PostgreSQL 16 全套（最後的程式）：2993 項通過、216 項略過；以 root 執行檔案操作的測試 62 項通過
- 前端：型別、ESLint、單元測試與建置通過；在瀏覽器確認設定 App 與自動登入 `/ui` 正常
- 未驗證：macOS、真實的 NAS 與雲端同步資料夾、安裝程式升級、區域網路的另一台電腦、實際的 agent 連線、計畫確認視窗的實機畫面

### 待辦事項（TODO）
- 安全掃描後待決定的事項 → TODO.md
- 在虛擬機驗證安裝程式升級（發行 0.1.4 前）→ TODO.md

### 修改內容（Changes）— 合併 0.1.5 分支並補上 Windows（D62、D63）
- 審查 `claude/0.1.5-stale-index`，解決和安全修正的衝突後合併到 main
- 審查時修正：
  - 補讀內容前以目前的規則再確認一次：已排除、已列為敏感檔、變成只在雲端的檔案不讀；資料夾的實際位置改變時暫停補讀（`surveyor/content.py`）
  - 只列清單的掃描不再清掉「需要複查內容」的標記（`surveyor/runner.py`）
  - 查詢與 worker 每次都掃過整個索引找待讀的檔案 → 加上只含待讀檔案的索引（migration 0025）
- Windows：
  - 閒置判斷（`platform/activity.py`）：5 分鐘沒有操作、沒有程式要求螢幕保持開啟、接著電源才算閒置；切換使用者或遠端桌面中斷時當成無法判斷
  - 加快列清單：名稱樣式合成一次比對（`surveyor/rules.py`），`platform/winfs.py` 減少每個檔案的準備工作；2 萬個沒有變動的項目由約 4.3 秒降到 2.6 秒
- 掃描流程圖補上只列清單（`architecture.drawio`、`architecture.i18n.json`、`scan-flow*.svg`）；更新 `architecture.md`／`.html`、`usage.md`、`todo.md`

### 問題與解法（Problems & Solutions）— 合併 0.1.5 分支
- 列舉時一次取得所有檔案的資訊會更快，但硬連結的大小與時間可能是舊的，會反覆記成變更 → 維持逐一查詢
- 一項測試用「每年 1 月 1 日」的排程，當天會失敗 → 改成半年後的月份

### 驗證 — 合併 0.1.5 分支
- Windows 全套 2114 項通過、93 項略過；Linux＋PostgreSQL 16 全套 3169 項通過、221 項略過；前端型別、ESLint、132 項測試與建置通過
- 新舊樣式比對以 6 萬組隨機名稱與樣式比較，結果相同
- 在瀏覽器看過網頁（桌面與手機寬度）與計畫確認視窗的過期提示（繁體中文）
- 未驗證：實際關機或睡眠後的補掃、Windows 閒置滿 5 分鐘後的實際補讀、其他三種語言的畫面、macOS

### 待辦事項（TODO）— 合併 0.1.5 分支
- 在安裝的版本上確認開機或睡醒後會自動補掃 → TODO.md

### 修改內容（Changes）— 更正列清單的速度
- 修正 ↑ 2027-01-01：列清單「由約 4.3 秒降到 2.6 秒」→ 實際約快一成，5.6 秒降到 5.0 秒（原本的兩次數字在不同時段量，混入電腦忙碌程度的差異；改為新舊版交錯各量 8 次取中位數）
- 更正 `docs/architecture.md`；`todo.md` 的「加快列清單」拆成獨立項目並改回未完成

### 待辦事項（TODO）— 更正列清單的速度
- Windows 加快列清單 → TODO.md

### 修改內容（Changes）— PDF 在獨立的程序解析
- 使用者決定安全掃描後的待決定事項：PDF 改在獨立的程序解析；新安裝遇到可被其他帳號改名的上層資料夾維持拒絕；只能讀 `/metrics` 的 key 等接監控系統時再做；既有索引不重建；M18 其餘部分等實際使用後再評估
- 新增 `extractors/pdf_process.py`：檔案仍由主程序開啟、限速與計算讀取量，子程序只能透過標準輸出入要求內容；記憶體上限 1 GiB、等待合計 120 秒、閒置 30 秒或主程序結束時跟著結束
- `plugins/pdf.py`、`plugins/content.py` 改經子程序；`platform/service.py` 拆出 `console_command`；`__main__.py` 攔下 `--pdf-worker`
- `smoke_exe.py` 加上 PDF 樣本與子程序檢查；更新 `architecture.md`／`.html`、`todo.md`

### 問題與解法（Problems & Solutions）— PDF 在獨立的程序解析
- 無視窗版（`fileatlasw.exe`）不能用標準輸出入通訊 → 子程序一律用 `fileatlas.exe`，不顯示視窗
- 子程序無法啟動時，如果記成每個 PDF 的錯誤，檔案沒變就不會再試 → 寫警告、改在主程序解析，10 分鐘後再試啟動
- 量時間與記憶體的既有測試在子程序裡量不到 → 這些測試維持在同一個程序執行，子程序另外由 `test_pdf_process.py` 測試

### 驗證 — PDF 在獨立的程序解析
- Windows 全套 2128 項通過、93 項略過；Linux＋PostgreSQL 16 全套 3183 項通過、221 項略過
- 免安裝版：`smoke_exe.py` 全部通過；一般版與無視窗版實際掃描 PDF 都正確，結束後沒有殘留程序
- 速度：小檔每個多約 0.5 毫秒，300 頁的檔案差不多；每次啟動子程序約 2～3 秒
- 未驗證：macOS（也沒有可用的記憶體上限）、安裝版升級時子程序執行中的情況

### 待辦事項（TODO）— PDF 在獨立的程序解析
- 只能讀取 `/metrics` 的 key（暫緩）→ TODO.md

### 修改內容（Changes）— 修正 PDF 子程序的審查發現
- `extractors/pdf_process.py`：同時最多 2 個子程序；等待時間不計電腦睡眠；判定逾時與收到回應不會同時成立；記憶體不足過的子程序處理完就換新的；每次讀取加上編號，晚到的內容不會當成別處的內容；子程序忽略 SIGTERM，等主程序收尾
- `platform/service.py`：uv 環境的 Windows 常駐改由虛擬環境的 `python.exe` 啟動子程序（stdio MCP 的連線指令也一併修正）
- `test_pdf_process.py` 加 10 項測試；更新 `architecture.md`／`.html`

### 問題與解法（Problems & Solutions）— 修正 PDF 子程序的審查發現
- 修正時讓監看執行緒等待啟動中也握著的鎖，子程序啟動時卡住就永遠不會逾時 → 改成拿不到鎖就跳過，並補測試
- Linux 忙碌時「卡住」的測試偶爾失敗 → 測試把 2 秒上限沿用到下一個檔案，而新子程序的第一個檔案要載入模組；改成先恢復上限，同樣負載下 8 次都通過

### 驗證 — 修正 PDF 子程序的審查發現
- Windows 全套 2137 項通過、94 項略過；Linux＋PostgreSQL 16 全套 3191 項通過、222 項略過，另 1 項為上述測試問題，修正後重跑通過
- 免安裝版重新打包，`smoke_exe.py` 全部通過
- 模擬延遲 20 毫秒的磁碟、40 個小 PDF：主程序解析 1.06 秒，1 個子程序 2.60 秒，2 個子程序 1.39 秒
- 未驗證：實際讓電腦睡眠、實際以 systemd 停止服務（測試是直接送 SIGTERM）

### 修改內容（Changes）— 修正近期改動的安全掃描發現
- 掃描範圍：上次完整掃描之後的 8 個 commit（277 個檔案）；3 個發現，都是低風險
- `services/webauth.py`：「登入過的瀏覽器」檢查不論帳號是否存在，都做同樣的查詢與計算；格式不對的 cookie 先拒絕
- `cli.py`：`apikey connect` 在埠上有程式、但無法確認是自己的服務時，一律不建立 key
- `executor/runner.py`、`executor/seal.py`：搬移與改名前也記下 SHA-256，`plan undo` 只和它比對；大檔、含大檔的資料夾與升級前執行的搬移，還原時由使用者加 `--accept-unverified` 確認
- 新增 4 組登入、連線與還原的測試；更新 `architecture.md`／`.html`、`usage.md`

### 問題與解法（Problems & Solutions）— 修正近期改動的安全掃描發現
- 搬大檔時只取樣比對，若為了還原而整個讀取，搬移會變慢 → 超過 `partial_hash_threshold_mib` 的檔案不記，還原時改由使用者確認
- Windows 全套中 `test_sec2_display.py` 有一次在載入 SQLAlchemy 元件時當掉（還沒開始跑測試），原因未查出 → 單獨重跑 15 次都通過

### 驗證 — 修正近期改動的安全掃描發現
- 新測試在修正前都因預期的原因失敗，修正後通過
- Windows 全套 2154 項通過（含重跑的 10 項）、94 項略過；Linux＋PostgreSQL 16 全套 3226 項通過、222 項略過
- 登入檢查在帳號存在與不存在時的時間差：61 微秒 → 約 2 微秒（在程式內量測，沒有經過網路）
- 未驗證：macOS；沒有重新打包

### 驗證 — 更全面的實際執行測試（`3b3970a`）
- 方式：獨立的設定、資料庫與埠，以實際的服務行程執行；沒有改程式
- 免安裝版重新打包，`smoke_exe.py` 全部通過
- 完整流程（四種 key 走訪 REST 與 MCP、核准、執行、還原、並行查詢、網頁登入）：原始碼 4549 項、免安裝版 4552 項檢查都通過；免安裝版的 worker 由原始碼執行
- 永久移除、隔離區清除、`apikey connect codex`、臨時模式閒置結束：17 項通過
- 0.1.3 的資料庫升級：索引、key、網頁帳號與未完成的計畫都沿用；0.1.3 執行過的計畫可還原，移除與大檔要加 `--accept-unverified`
- 掃描與執行計畫途中強制結束：重新啟動後可繼續，索引與磁碟一致，中斷的計畫可完整還原
- WSL 的 systemd：掃描中停止 12 秒、執行計畫中停止 1 秒，沒有留下行程；強制結束後自動重新啟動
- 錯過排程：實際等待，啟動 10.2 分鐘後補掃，新增、改名與刪除都正確
- 四種語言的網頁與設定 App：沒有漏翻的代碼或版面溢出（含手機寬度）
- 10 萬個檔案、8 個並行使用者、5 分鐘：沒有錯誤，記憶體與 handle 沒有持續增加（以加上下述查詢條件的副本測試）
- 未驗證：閒置時補讀內容（測試期間一直有程式要求螢幕開啟）、電腦實際睡眠或關機、安裝版升級、計畫確認視窗、macOS、NAS

### 問題與解法（Problems & Solutions）— 更全面的實際執行測試
- 首次掃描越來越慢：`_prematch_moves` 的查詢沒有 `device` 條件，用不到索引；10 萬個檔案 5 分鐘只掃描 6 萬個。副本加上條件後 3 分鐘完成；0.1.3 就有，尚未修正
- 10 萬個檔案時重複檔與統計要 1.4～1.8 秒，8 人同時用時 5～8 秒：SQLite 快取只有 2 MB，改成 64 MB 時單一查詢快 4～8 倍；尚未修正
- 持續查詢時 WAL 檔長到 468 MB，閒置後沒有縮小；尚未修正
- 螢幕被要求保持開啟時，即使沒有人操作也不算閒置，內容最久要等 24 小時才慢慢讀；等使用者決定
- 小問題，尚未修正：`plan recover` 的輸出把換行顯示成 `<U+000A>`；資料庫比程式新時，訊息寫成「落後於」並建議 `db migrate`

### 待辦事項（TODO）— 更全面的實際執行測試
- 修正大型資料夾的掃描與查詢速度、WAL 檔大小與兩個訊息 → TODO.md
- 螢幕保持開啟時要不要補讀內容 → TODO.md

### 修改內容（Changes）— 大型資料夾的速度、兩個訊息與閒置判斷
- `surveyor/runner.py`：比對搬移的查詢加上 `device` 條件，能用到既有索引
- `store/db.py`：SQLite 每個連線的快取上限 2 MiB → 64 MiB，用完就釋放；WAL 檔寫回後縮到 64 MiB 以內
- `store/db.py`、`cli.py`、`services/factory.py`：資料庫比程式新時，說明要改用最新版的程式；`db migrate` 也顯示同樣的說明
- `cli.py`、`executor/runner.py`：`plan recover` 一步顯示一行；檔名裡的換行寫成代碼，不能冒充另一步
- `platform/activity.py`：螢幕被要求保持開啟、但 30 分鐘沒有操作時當成無法判斷，限速讀內容（使用者決定）
- 新增 `test_store_db.py` 與 3 組測試；更新 `architecture.md`／`.html`、`usage.md`

### 問題與解法（Problems & Solutions）— 大型資料夾的速度、兩個訊息與閒置判斷
- 加大快取後，常駐行程在多人查詢後一直占用約 400 MB → 連線放回連線池時釋放快取；小查詢多約 40 毫秒，掃描速度不變
- 釋放後 SQLite 自己只剩約 6 MB，但邊掃描、邊有 8 人查詢之後，行程閒置時仍占 220～370 MB（修正前約 160～200 MB）：是 Windows 還沒收回的空閒記憶體，會重複使用；只有查詢時回到約 150 MB

### 驗證 — 大型資料夾的速度、兩個訊息與閒置判斷
- 重現問題的新測試在修正前失敗、修正後通過；另有 2 項確認原本正確的行為沒有改變
- Windows 全套 2164 項通過、94 項略過；Linux＋PostgreSQL 16 全套 3240 項通過、225 項略過
- 10 萬個檔案：首次掃描 170 秒，速度不再隨數量下降（修正前 300 秒只完成約 6 萬個）；每頁 200 筆的分頁 0.5 秒 → 0.1 秒
- 同時 8 人查詢的中位數：統計 7.7 秒 → 1.0 秒，重複檔 5.3 秒 → 1.5 秒；WAL 檔結束後為 10 MB（修正前 468 MB），忙碌時仍會暫時長到數百 MB
- 電腦同時執行其他程式時，首次掃描約 7 分鐘；新舊快取設定在同樣負載下速度相同
- 未驗證：30 分鐘沒有操作後實際補讀內容（只以測試確認判斷）、macOS；沒有重新打包

### 修改內容（Changes）— 0.1.4
- 使用者要求提高版本並打包：版本改為 0.1.4（`pyproject.toml`、`__init__.py`、`uv.lock`、`package.json`、`package-lock.json`），新增 `docs/release-notes-0.1.4.md` 草稿；README 與專案頁仍是已公開的 0.1.3
- 打包 Windows 安裝版、免安裝版與 Linux 版（未公開），並產生檢查碼

### 驗證 — 0.1.4 測試版
- 兩個平台的冒煙測試通過；打包檔的介面、語言檔與 migration 和要發行的內容完全相同；安裝程式的版本資訊為 0.1.4，沒有實際安裝
- 免安裝版從 0.1.3 升級：設定、索引、key、隔離項目與未完成的計畫都保留；升級前的計畫加上 `--accept-unverified` 後可還原
- 與版本、更新檢查有關的測試 121 項通過、3 項略過；除版本號外，程式與全套測試通過的 `d3f9c36` 相同
- 未驗證：安裝版從 0.1.3 升級、開機或睡醒後自動補掃、Linux 版的升級

### 待辦事項（TODO）— 0.1.4
- 在虛擬機測試安裝版升級，通過後發行 0.1.4 → TODO.md

### 虛擬機測試包（0.1.4）
- 8 個可以雙擊的步驟：安裝程式自動測試、從公開的 0.1.3 升級、升級前後的計畫與還原、關機錯過排程後的補掃、移除；結果自動寫進檔案，在已有 FileAtlas 的電腦上會停止
- 用免安裝版模擬第 2～8 步通過；模擬中錯過的排程在服務啟動 10 分鐘後自動補掃，約 40 秒後讀完內容
- 未驗證：實際安裝版、真正關機再開機、按「檢查更新」升級（0.1.4 還沒公開）、睡眠後醒來

### 待辦事項（TODO）— 0.1.5
- 在計畫確認視窗取消部分項目，只執行勾選的步驟 → TODO.md

### 虛擬機升級測試（0.1.3 → 0.1.4）
- 安裝程式自動測試通過；升級 26 秒，設定、索引、key、隔離項目與計畫都保留；升級前提出的計畫可以核准、執行與還原
- 第 2 步有 2 項因超過腳本 10 分鐘的等候時間而失敗，計畫隨後核准並執行成功，不是產品問題
- 發現問題（還沒修正）：以 `/SILENT /REOPEN` 升級後，設定視窗沒有開啟，跳出「資料庫版本 0021 落後於 0025」；原因是 `fileatlas.iss` 的 `[Run]` 在 `ssPostInstall` 的 `db migrate` 之前執行，0.1.0～0.1.3 沒有資料庫變更所以沒出現過；資料沒有受損
- 關機錯過排程後的自動補掃沒有測，使用者決定暫緩
- 刪除已合併到 main 的遠端分支 `claude/0.1.5-stale-index`、`claude/focused-ptolemy-vrkgko`

## 2027-01-02

### 修改內容（Changes）— 0.1.5
- 核准時可以取消部分步驟（D64）：確認視窗每一步有勾選框，CLI 用 `plan approve <id> --skip <序號>`；需要已取消步驟的項目一起取消；數量、警告與確認字串依勾選重新計算；取消的步驟標成 `cancelled`，agent 用 `get_plan` 查得到（`plan_admin.py`、`runner.py`、`approvals.py`、`server.py`、`cli.py`、`ApprovalView.vue`）
- 確認視窗：計畫名稱移到最上方並標明由 AI 取；「同意執行」改成黃色（新 token `--confirm`），「拒絕」不變
- 安裝程式：`/REOPEN` 改成資料庫升級、服務啟動之後才開啟設定視窗（`fileatlas.iss`）
- 「FileAtlas 設定」新增「關於」頁：簡介、目前版本、作者與授權；專案頁由後端以固定網址開啟（`AboutView.vue`、`server.py`）
- 版本改為 0.1.5，發行說明改名為 `docs/release-notes-0.1.5.md`；0.1.4 不另外發行；README 與專案頁仍是 0.1.3，公開時才改
- 同步更新 `architecture.md`／`.html`、`ui-guidelines.md`、`usage.md`、`CLAUDE.md`；元件與流程沒有增減，架構圖不用改

### 問題與解法（Problems & Solutions）
- 升級後設定視窗顯示資料庫版本錯誤：Inno Setup 的 `[Run]` 在 `ssPostInstall`（執行 `db migrate`）之前執行；0.1.3 以前沒有新的 migration，所以沒有出現過。改在 `CurStepChanged` 的最後開啟，並加上檢查順序的測試
- 有檔案在計畫提出後變動時，原本只能整份拒絕；現在取消那一項就能執行其餘的
- Linux 全套測試有 2 項失敗：`test_sec2_net.py` 在測試程序內執行服務指令後沒有還原日誌設定，影響同一組較後面的測試；和測試檔的分組有關，產品沒有問題。還原機制移到 `conftest.py` 共用

### 驗證 — 0.1.5
- 加上「關於」頁之前，全套測試：Windows 2177 項通過、94 項略過；Linux（SQLite＋PostgreSQL 16）3264 項通過、225 項略過，2 項失敗修正後重跑通過
- 在瀏覽器以暫存資料核准部分步驟：只執行勾選的項目；深色、淺色與英文畫面正常
- 加上「關於」頁之後：前端 143 項與受影響的後端、單元、瀏覽器測試通過；已打包 Windows 安裝版、免安裝版與 Linux 版（未公開），冒煙測試通過，內容和要發行的相同
- 新的虛擬機測試包（不含關機補掃）：新增的檢查已用免安裝版模擬通過
- 未驗證：在虛擬機從 0.1.3 升級到 0.1.5、錯過排程的補掃、macOS

### 待辦事項（TODO）
- 在虛擬機重測升級，通過後發行 0.1.5 → TODO.md

### 安全掃描與修正 — 0.1.5
- 以中等強度掃描上次掃描之後的改動（7 個 commit、91 個檔案）：1 個低風險問題，已修正，都在未公開的 0.1.5
- 核准 masked 的 Plan 時，名稱有問題或會取代既有檔案的步驟不能單獨取消；由 `plan_admin.approve` 檢查，確認視窗與 CLI 都適用，並在詢問確認之前說明（`locked_steps`、`approvals.py`、`cli.py`、`ApprovalView.vue`，四種語言）
- 和名稱無關的步驟（例如來源檔案有變動）仍可單獨取消；顯示真實名稱的 key 不受影響
- 驗證：停用修正時新測試會失敗；Windows 全套 2183 項通過、94 項略過；Linux＋PostgreSQL 16 的計畫相關測試 286 項通過、6 項略過；前端 145 項通過；確認視窗畫面正常
- 重新打包 Windows 安裝版、免安裝版與 Linux 版（未公開），冒煙測試通過、內容核對相同；虛擬機測試包已換成新的安裝程式

### 虛擬機升級測試（0.1.3 → 0.1.5）
- 第 1～5 步全部通過：安裝程式自動測試 9 個階段；其餘 33 項通過、0 項失敗
- 升級 27 秒，設定、API key、隔離項目、計畫、索引與檔案都保留；設定視窗在資料庫升級後自動開啟，沒有再出現資料庫版本錯誤
- 升級前提出的計畫，升級後取消 #2 再核准：只執行勾選的步驟，agent 查得到哪一步被取消；升級前後執行的計畫都能還原
- 未驗證：關機錯過排程後的補掃（使用者決定暫緩）、按「檢查更新」升級（要等 0.1.5 公開）、睡眠後醒來、SmartScreen

### 升級按鈕改成黃色，「同意執行」恢復原本顏色
- 修正 ↑ 2027-01-01：「同意執行」改成黃色 → 恢復成一般主要按鈕；黃色改用在「版本與更新」的「下載並升級」與「開始升級」（使用者原本要改的是升級按鈕）
- 樣式由 `--confirm`／`.btn-confirm` 改名為 `--upgrade`／`.btn-upgrade`；同步更新 `docs/ui-guidelines.md`、`docs/architecture.md`、發行說明草稿；前端測試改為檢查只有升級按鈕是黃色
- 驗證：前端 145 項通過；已在淺色與深色模式看過升級按鈕，在淺色模式看過確認視窗
- 後端與瀏覽器測試：設定 App 70 項、更新 15 項、專案頁 15 項、瀏覽器 21 項、語言檔與確認視窗 38 項通過

### 準備發行 0.1.5
- 四份 README、四頁專案頁與 `docs/agent-setup.md` 改為 0.1.5；建立 GitHub 草稿，由使用者審核後發行
- 使用者已公開 0.1.5：四個檔案的檢查碼與本機相同，標籤指向 `8c50d8f`，下載與說明連結都能開啟，更新檢查的程式查得到 0.1.5
- 未驗證：在設定視窗按「檢查更新」從 0.1.3 升級到 0.1.5

### 待辦事項（TODO）
- 在實際關機的電腦確認錯過排程後的自動補掃 → TODO.md
