# CLAUDE.md — FileAtlas

本檔給進入這個專案的 AI agent 看，**內容自足，不依賴任何特定機器上的設定**。執行環境若另有全域指示，那是額外的；照本檔做就能正確參與這個專案。

## 專案目標

目錄測繪與索引系統：定時掃描指定資料夾，把目錄結構與檔案特徵存入資料庫，讓 AI agent 只透過查詢索引理解與管理檔案

一句話不夠時補在這裡：使用者要讓 agent 協助管理 NAS 共享目錄、專案資料夾等，但不讓 agent 直接存取檔案系統（安全、效率、可追溯）。因此採「掃描器負責碰檔案，agent 只碰索引」的分離架構：Surveyor 定時唯讀掃描並做增量比對與變更歷史，Extractors 以 plugin 擷取特徵，資料存 SQLite（預設）或 PostgreSQL（進階），再由 FastAPI 與 FastMCP 共用同一套 service layer 提供查詢，所有查詢寫入 audit log。agent 的檔案變更只能提交 Plan，由使用者自行執行或經核准後由 Executor 執行。

## 專案性質與技術棧

- 類型：`software`（純軟體）
- 技術棧：Python 3.12+ / FastAPI / FastMCP / SQLite + PostgreSQL 16 (SQLAlchemy 2 + Alembic) / APScheduler；Docker compose 為 Linux 的預設部署（不支援 Docker Swarm）；網頁前端為 Vue 3 + Vite + TypeScript（M9，D31：原始碼在 `src/web/`，建置產物 commit 在 `src/fileatlas/ui/static/`，安裝與執行不需要 Node；改前端後要 `npm run build` 並把原始碼與產物放在同一個 commit；`node_modules` 不進 git，專案在 Nextcloud 時要在用戶端忽略 `node_modules`）
- 平台：Windows、Linux 必須支援，且**整個專案都要能不靠 Docker 原生執行**；macOS 原生執行已於 M14 實作（實機驗收未完成），寫程式時不要做出只能在 Windows/Linux 跑的假設
- 部署矩陣（D32，最終版本）：NAS 共享由使用者自行掛載到個人電腦（權限由掛載用的 NAS 帳號決定；Docker CIFS 直連與 M11 已於 2026-12-13 取消）；Linux 本機用 Docker compose＋bind mount，或 x64 免安裝版（`src/scripts/build_linux.sh`，2026-12-24）；macOS 原生執行；Windows 安裝程式（Inno Setup，`deploy/inno/`）與免安裝 exe。不做程式碼簽章與 Apple 公證；SMB 帳密不寫進 `config/`
- 跨平台套件選型與理由見 `docs/package-research.html`；Windows 上不擷取檔案擁有者（owner 欄位為 NULL）
- **動手實作前必讀 `docs/architecture.md`**：它是架構、部件職責、設計決策（D1~D64；D37～D42 已於 M15a 實作，D43 已於 M15b 實作，D44 已於 M16 實作，D45 已於 M17 實作）與工作流程的正式依據。修改架構時，`architecture.md`、`architecture.html`、`architecture.drawio` 三者必須同步；改了 `architecture.drawio` 要一起改 `docs/architecture.i18n.json`，再執行 `src/scripts/export_architecture.py`

## 資料夾用途

```
FileAtlas/
├── README.md        # 英文版（GitHub 首頁）；繁中、簡中、日文為 README.zh-Hant／zh-Hans／ja.md，四份要一起改
├── CLAUDE.md
├── src/             # 應用根目錄：程式碼、測試與開發指令都在這裡
│   ├── fileatlas/   # Python 套件本體（唯一進 wheel 的部分）
│   ├── web/         # 網頁前端原始碼（Vue 3 + Vite + TypeScript）
│   ├── tests/       # 測試（unit / integration / e2e）
│   ├── scripts/     # 開發輔助腳本（假資料產生、進度紀錄轉 HTML 等）
│   ├── examples/    # 範例資料：`src/scripts/make_sample_tree.py` 產生 sample-tree/，不入版控，平時不存在
│   └── sandbox/     # 臨時部署與瀏覽器驗收，不入版控
├── config/          # 設定檔範例（不放機密）
├── migrations/      # Alembic migration
├── deploy/          # Dockerfile、docker compose（選用）、PyInstaller 與 Inno Setup 打包
├── docs/            # 設計文件、使用手冊
│   └── images/      # 文件用圖
├── todo.md          # 待辦的唯一正本（project-plan 格式；FileAtlas_計畫.html 由 project-plan skill 產生；M1～M16 的舊紀錄在 docs/todo-history.md）
└── .github/         # CI（workflows/）、贊助連結（FUNDING.yml）
```

結構依 project-init 的 `software` 類型：測試與開發腳本放在 `src/` 底下，不要放回根目錄。`config/`、`migrations/`、`deploy/` 是本專案額外的頂層目錄（M1 時確認；Alembic 與 Docker 的慣例位置）。

寫東西前先確認要寫進哪個目錄。不確定就問，不要自己開新的頂層目錄。

## 版控

本專案以 git 版控，託管於 GitHub（公開 repo，2026-12-27 起；改寫前的歷史與舊 PR 在私人的 `FileAtlas-private`，不要推送到公開 repo）。可以 commit；push 前先做機密檢查，確認 `.gitignore` 涵蓋 `.env` 與本機設定；`DEVLOG.md` 納入版控，推送前確認其中沒有機密。不要 force push。

- **直接 commit 並 push 到 `main`**，不開分支、不開 PR（使用者 2026-12-15 決定）
- 改動 `docs/site/` 並 push 後，`Pages` workflow 會自動更新專案頁 https://hodzadkiel.github.io/FileAtlas/。專案頁有四種語言（英文為 `docs/site/index.html`，其他在 `zh-Hant/`、`zh-Hans/`、`ja/`），四頁要一起改，由 `test_site_pages.py` 檢查
- **GitHub Actions 的檢查與發行已停用**（免費方案的額度不夠支援開發；`CI`、`Release` 兩個 workflow 以 `gh workflow disable` 停用，檔案保留在 `.github/workflows/`）：push 不會跑任何檢查，不要等或查 CI；push 前在本機跑 `src/` 底下的 pytest，改了前端還要 `npm run build` 並確認產物已一起 commit。只有使用者要求時才用 `gh workflow enable` 恢復

## 禁止事項

- Surveyor / Extractor 只能唯讀開檔；**對被管理目錄的寫入只能由 Executor 執行**，且只能執行已通過模式檢查與核准的 Plan（見 `docs/architecture.md` D16~D19）
- 不得新增任何讓 agent 繞過 Plan 直接改動檔案的路徑；不得新增讓 API key 核准 Plan 的端點（核准只能在 CLI 或計畫確認視窗，D54）
- 網頁介面（`/ui`）只能唯讀：不得新增提出／核准／還原 Plan、觸發掃描、purge 或任何寫入功能；網頁帳號只能用 CLI 建立（唯一例外是下一項的 `local`），網頁上不得有註冊或改權限的功能
- 從設定 App 開啟網頁（D60，使用者 2026-12-27 決定）：只有設定 App 能建立一次性登入連結（只能用一次、60 秒內有效），登入內建的 `local` 帳號。不得改成對 127.0.0.1 免登入（agent 也在這台電腦上），連結不得寫進紀錄或由 REST、MCP、`/ui` 取得
- 由 agent 安裝與連線（D61，使用者 2026-12-30 決定）：`apikey connect` 建立的 key 固定 observe、必須指定 target，不得加入放寬權限的選項；key 不得顯示或寫進紀錄；不得覆蓋 agent 既有的設定。`docs/agent-setup.md` 必須先讓使用者在對話中同意免責說明全文，才能用安靜模式安裝
- 資料時間與過期警告（D62，使用者 2026-12-31 決定）：只能讀資料庫，查詢不得觸發掃描；`index` 只能放時間、代碼與固定文字，不得放路徑、名稱、掃描備註或錯誤訊息；新增查詢工具時要一起附上（`INDEXED_TOOLS`）
- 只列清單與補讀內容（D63，使用者 2026-12-31 決定）：使用者沒有要求的掃描（補掃、agent 觸發）不得在電腦有人使用時全速讀檔；無法判斷時當成有人在用、限速讀
- 核准時取消部分步驟（D64，使用者 2027-01-01 決定）：只能在計畫確認視窗與 CLI，不得加到設定 App、REST、MCP、`/ui`；數量與連帶取消的步驟由後端計算並顯示後才能核准，後端不得自行多取消或少取消；取消的步驟必須讓 agent 查得到，不能回報成全部完成；masked 的 Plan 中，名稱有問題或會取代檔案的步驟不能單獨取消（`locked_steps`），由 `plan_admin.approve` 檢查，不能只靠畫面
- 計畫確認視窗（D54，使用者 2026-12-26 決定）：`serve` 在 agent 提出計畫後跳出，由使用者按「同意執行」。核准端點只能存在於這個視窗（`create_admin_app(approvals=True)`），不得加到設定 App、REST、MCP、`/ui`；含永久移除的 Plan 不能在視窗核准；不得做成由 agent 轉達使用者同意；鍵盤觸發要先勾選，不能讓 Enter 直接核准。`plan watch`（終端機版）只接受終端機輸入，不得加入 `--yes` 之類略過詢問的選項；永久移除仍要輸入 `DELETE <數量>`
- 執行前是否先詢問（D55，使用者 2026-12-26 決定）：`ask_before_run: false` 時權限內的 Plan 直接執行。預設必須是 `true`，只能由使用者在設定 App（後端要求確認）或 YAML 關閉，REST、MCP、`/ui` 不得修改；永久移除與 masked 的 mkdir／rename 不受影響，一律要核准
- 本機設定 App（`fileatlas app`，D43）是唯一能改 API key 權限、白名單與服務模式的圖形介面：管理端點只能綁 127.0.0.1、檢查 Host 標頭、用一次性 token 換 cookie，REST／MCP／`/ui` 都不能呼叫它；不得加入 Plan 核准、purge、立即全量掃描、檔案內容；每個寫入都要寫 audit_log（`interface=app`）
  - 掃描設定（D45、M17，使用者 2026-12-24 同意）：App 可新增、修改、停用掃描資料夾，設定排程、顯示模式、權限上限與搬移改名的自動核准（生效前後端必須要求再次確認），以及「立即掃描」（增量，只排進佇列），以及修改服務使用的埠（使用者 2026-12-24 要求）；永久移除（`max_remove: permanent`、`allow_permanent_remove`）仍只能改設定檔，端點不得接受。YAML 仍是唯一來源，只能改到動過的值，不得整份重新輸出
  - 其他設定（D53，使用者 2026-12-26 決定）：可修改的項目固定列在 `app/server.py` 的 `SettingsIn` 與 `TargetOptions`（全量掃描只能設定排程）；資料庫、假名密鑰、`profile`、`run_mode`、`exec_root`、`quarantine_dir` 不得加入；內建敏感檔樣式不能從 App 移除；開啟文字摘要、減少敏感檔樣式、縮短紀錄保留天數，以及放寬保護（可取代的檔案、移除與大量刪除的門檻、`min_idle_minutes`、跟隨連結），後端必須要求再次確認
  - 檢查更新與直接升級（D58，使用者 2026-12-27 要求）：只能由使用者按按鈕觸發，不得自動檢查或自動安裝；只能執行這個 repo 發行、且與 `SHA256SUMS.txt` 相符的安裝程式；後端必須要求確認，有計畫執行中時拒絕；REST、MCP、`/ui` 不得呼叫
  - 開放區域網路（D48，使用者 2026-12-25 決定）：App 可開關 `lan_access`，開啟前後端必須要求確認；其他電腦只能用 `/mcp`，不得放寬到 REST、`/ui`、`/metrics` 或區域網路以外的來源
- 一般 `remove` 只能移入安全移除目錄（`.fileatlasdelete`，D41）；真正刪除只有兩條路徑，不得新增其他刪除方式：
  - 人工 `quarantine purge`
  - 永久移除（D42，使用者 2026-12-12 決定）：key 的 remove 權限為 `permanent`、target 設 `max_remove: permanent` 且 `allow_permanent_remove: true`、每份 Plan 都在 CLI 人工核准並輸入 `DELETE <數量>`（`plan_admin.approve` 本身就檢查，不能只靠 CLI）。Executor 刪除前要比對 hash、資料夾底下不能有索引以外的項目；不得讓它被自動核准、不得用 API key 核准、undo 只能回報不可還原
- masked 顯示模式下，任何回傳都不得出現真實檔名、路徑、標題、作者、摘要
- 不得讓 API / MCP 回傳檔案內容或提供下載、預覽
- REST／MCP 不得回傳 target 的實際位置（D46，clear 也一樣）；新增會帶系統錯誤訊息的欄位時要經過 `TargetAccess.public_text`
- 敏感檔（如 `.env`、`*.key`、`id_rsa`）只記錄存在，不擷取任何內容特徵（含 hash），也不能成為 Plan 的操作對象
- 每個 API / MCP 查詢都必須經過 API key 驗證與 audit log，不得新增繞過 service layer 的查詢路徑
- 不要把 `.venv` 建在專案目錄內（專案位於 Nextcloud 同步目錄）；`src/web/node_modules` 同理，不要讓 Nextcloud 同步
- 網頁前端禁止 `v-html`、`innerHTML`、`eval`、`new Function`，不得載入外部資源或放寬 CSP（ESLint 會擋）
- 介面文字（`/ui`、設定 App）放在 `src/fileatlas/locales/<語言>/`，程式只寫 key，不得寫死文字（D49）；新增或修改文字時四種語言一起改，改文字不需要重新建置前端
- **修改網頁介面前必讀 `docs/ui-guidelines.md`**（設計 token、元件、狀態詞彙、文案、masked、無障礙與檢查清單）；改了 token、元件或規則要在同一個 commit 更新該檔
- 機密（DB 密碼、API key）走環境變數，不寫進 `config/` 的 YAML
- 依里程碑推進，不要跨里程碑一次做完；每完成一個里程碑停下來讓使用者檢查

## 變更紀錄

每次涉及檔案修改、除錯或決策的對話結束前，把工作記錄追加到專案根目錄的 `DEVLOG.md`（不存在就建立）。純唯讀的問答可略過。

格式如下 —— 用當天日期當標題，當天已有記錄就往其下追加，不重複建標題：

```markdown
## YYYY-MM-DD

### 修改內容（Changes）
- 改了哪些檔案、做了什麼

### 問題與解法（Problems & Solutions）
- 遇到的障礙與最終採用的解法

### 待辦事項（TODO）
- 未完成或需要後續跟進的事項
```

只寫條列，不寫段落。
