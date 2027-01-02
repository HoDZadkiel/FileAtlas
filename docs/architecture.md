# FileAtlas 架構與工作流程

> 本檔是 FileAtlas 架構的**正式依據**，供 agent 實作時讀取。人看的版本是 `docs/architecture.html`（內容相同，另附圖）。
> 圖檔：`docs/architecture.drawio`（四頁：系統架構 / 掃描流程 / 查詢流程 / 變更計畫流程），匯出於 `docs/images/*.svg`。四頁都有四種語言，其他語言的文字在 `docs/architecture.i18n.json`；改圖後執行 `src/scripts/export_architecture.py` 重新匯出。
> 套件選型與理由：`docs/package-research.html`。
> 最後更新：2026-12-31。修改架構時，md、html、drawio 三者必須同步。

## 1. 核心原則（不可違反）

1. Agent 永遠不直接存取被管理的檔案系統，只能透過 Service 層（REST / MCP）查詢索引與提交變更計畫。
2. **讀寫分離**：Surveyor（含 Extractor）只能唯讀，包括唯讀開檔與有界讀取。**唯一能寫入的是 Executor**，而且只能執行已通過模式檢查與核准的 Plan。
3. Agent 的每個變更都必須先寫成結構化的 **Plan**，不能直接下指令。可用的操作由 key 與 target 的權限決定：`rename`、`remove`（none／safe／permanent）可分別設定，observe / organize / full 是預設組合（D16、D38）。
4. 所有查詢與操作都要經過驗證（agent 用 API key；人看的唯讀網頁用 CLI 建立的帳號，D30）並寫入 `audit_log`，包含本機 stdio MCP。
5. 「核准」只能由人在主機的計畫確認視窗（D54）或 CLI 執行，任何 API key 都不能核准 Plan。不需逐份核准的只有兩種，都要由使用者先開啟：target 設定 `auto_approve_organize: true` 時只含 mkdir、move、rename 的 Plan（D18），以及全域設定 `ask_before_run: false` 時權限內的 Plan（D55）。兩者預設都要核准；永久移除一律要核准。
6. 不提供檔案內容下載或預覽。
7. 一般的「移除」不是真正刪除，而是移到隔離區（`.fileatlasdelete`，D41）。真正刪除只有兩條路徑：人工 `quarantine purge`，以及預設關閉、每份 Plan 都由人在 CLI 核准的永久移除（D42）。
8. Windows、Linux 必須能**不靠 Docker 原生執行全部元件**（各用途的預設部署方式見 D32，Docker 不是必要條件）；macOS 同樣原生執行（M14 已實作，實機驗收未完成），程式不得做出排除 macOS 的假設。

## 2. 已確定的設計決策

| # | 主題 | 決策 |
|---|------|------|
| D1 | 執行型態 | `fileatlas serve` 單一行程內含 Scheduler + Surveyor + Executor + REST + MCP(HTTP)；`serve --only worker,api,mcp` 的任意組合可拆分部署（worker 包含 Scheduler、Surveyor、Executor；api 與 mcp 共用同一個埠） |
| D2 | MCP 傳輸 | 同時支援 stdio（由 client 以子行程啟動、直接連 DB；服務執行中才能查詢，D52）與 streamable HTTP |
| D3 | 安裝 | `uv tool install` / `pipx install`；各用途的預設部署方式見 D32（Windows 安裝程式與免安裝 exe 見 D36、D44，macOS 打包見 D36） |
| D4 | 設定來源 | 掃描目標、規則、模式上限以 YAML 為真實來源，機密走環境變數；API key 由 CLI 或本機設定 App（D43）發行，只把 hash 存在 DB 的 `api_keys` 表 |
| D5 | DB 後端 | 雙後端：SQLite（預設，零安裝）與 PostgreSQL（進階）。核心 schema 只用兩者共通的功能 |
| D6 | 刪除安全閥 | 單次 run 的刪除比例超過 30%（可依 target 覆寫）時，暫不套用刪除，run 標記為 `suspicious`，需 `fileatlas runs approve <id>` 人工放行。根目錄不存在、無法列舉或為空時，run 直接標為 `failed`，不做任何刪除（§6.1 第 3 步） |
| D7 | 雲端佔位檔 | Windows 的 `RECALL_ON_DATA_ACCESS`、`RECALL_ON_OPEN`、`OFFLINE` 與 macOS 的 `SF_DATALESS` 只記 metadata，標 `is_placeholder`，不讀內容、不算 hash |
| D8 | Hash | 預設 xxh3-128。超過 256 MiB（可設定）的檔案改算部分 hash：頭、中、尾各 4 MiB 再加上檔案大小，標 `hash_partial`。SHA-256 依 target 選擇開啟（只對完整 hash 的檔案計算，部分 hash 的大檔不算）。xxh3 不是密碼學雜湊：「內容相同」不能防刻意製作的檔案，移除前要再確認（或開啟 SHA-256）。回傳給呼叫者時，masked 與 64 bytes 以內的檔案改為 `hmac:` 開頭的代替值；找重複檔時有 SHA-256 就以它為準，結果的 `verified` 表示已核對 |
| D9 | 擷取並行 | 執行緒池，預設 4（可設定；NAS 建議調低，`nas` profile 預設較低，D34） |
| D10 | 歷史保留 | `entry_history` 依 target 的 `history_days` 保留（預設 365 天，0 代表永久）。worker 啟動後與之後每天一次清除超過期限的紀錄（分批刪除、逐批 commit）；`fileatlas history prune [target] [--dry-run]` 可手動執行。只動索引，不碰檔案；Plan 的 undo 依 `plan_ops`，不受影響。查詢依目前的排除規則過濾，紀錄本身不刪 |
| D11 | 文字摘要 | 預設關閉，依 target 開啟；預設 200 字元（`text_snippet_chars`，最多 2000）；敏感檔與雲端檔一律不擷取；masked 模式下一律不回傳 |
| D12 | 權限模型 | API key 綁定：可存取的 target 清單、操作權限、顯示模式、`can_trigger_scan`，以及選用的目錄白名單。key 的權限不能超過 target 的上限（見 D16、D17；M15a 起權限細分見 D38、白名單見 D39） |
| D13 | Windows owner | 不擷取，owner 欄位為 NULL |
| D14 | 敏感檔 | 只記錄存在與基本 metadata，不擷取任何內容特徵（含 hash）；**也不能成為 Plan 的操作對象**，含有敏感檔的資料夾也不能整個搬移、改名或移除（提出、核准時依索引檢查，Executor 執行前再依磁碟上的名稱檢查；被 `exclude` 排除的項目不檢查）。預設規則：`.env*`、`*.key`、`*.pem`、`id_rsa*`、`id_ed25519*`、`*.kdbx`、`*.pfx`、`*.p12`。樣式一律不分大小寫；上層資料夾符合樣式時，底下全部算敏感；沒有列入 `include` 的敏感檔也會擋下所在資料夾的操作。2026-12-29 起預設再加上 `id_ecdsa*`、`id_dsa*`、`*.ppk`、`*.jks`、`*.keystore`、`.netrc`、`.pgpass`、`.git-credentials`、`.npmrc`、`.pypirc`、`credentials.json` 等憑證檔。新的敏感檔與排除規則在下一次掃描前就對查詢生效；跟隨連結時，開檔後再以實際位置比對一次敏感規則 |
| D15 | Symlink | 預設不跟隨 symlink 與 junction（可依 target 開啟，並防止迴圈） |
| D16 | 操作模式 | `observe`：只能提交 Plan 當作建議，由使用者匯出成腳本自行執行。`organize`：Executor 可執行 `mkdir`、`move`、`rename`。`full`：再加上 `remove`。target 在 YAML 設定 `max_mode`（預設 observe），生效的權限不超過上限。M15a 起三種模式是 `rename`／`remove` 權限的預設組合，可分別覆寫（D38） |
| D17 | 顯示模式 | `clear`：完整顯示。`masked`：檔名與資料夾名換成穩定假名，**保留副檔名**；標題、作者、文字摘要、路徑規則產生的標籤一併隱藏。target 在 YAML 設定 `min_display`（預設 clear），key 只能指定同等或更嚴格的模式。副檔名只有 1～8 個英數字時才顯示，否則視為沒有副檔名（檔名最後一個點之後的文字可能是真名的一部分）。masked 隱藏的項目包含內容 hash |
| D18 | 核准 | `remove` 需要人工核准，除非使用者關閉 `ask_before_run`（D55）（計畫確認視窗，D54；或 `fileatlas plan approve`）。`mkdir`、`move`、`rename` 依 target 的 `auto_approve_organize` 設定（預設 false，也就是需要核准）；masked 的 key 含 mkdir、move 或 rename 時一律需要核准：狀態與執行成敗都會透露有沒有同名的項目，這些問題不在提出時回報，只告訴使用者 |
| D19 | 移除語意 | 移到 target 內的隔離區 `<root>/.fileatlasdelete/<plan_id>/`（原為 `.fileatlas-quarantine`，由 D41 取代；同磁碟搬移，瞬間完成），保留 30 天（可設定）可還原；隔離區的清除只能由人執行 `fileatlas quarantine purge`（永久移除是另一條路徑，見 D42）。隔離區永遠排除在掃描之外 |
| D20 | 掃描模式 | 增量與全量混合。兩者都會走完整棵目錄樹比對 metadata；**增量**（`cron`，預設每天）只重讀新增、大小或 mtime 有變、或擷取設定改過的檔案；**全量**（`full_cron`，預設不排程；或 `fileatlas scan --full`）重讀所有檔案內容，hash 改變但大小與 mtime 沒變的檔案記為 modified，並記一筆 `content_changed` 錯誤（被保留 mtime 的工具改寫，或位元損壞）。擷取設定改變時 hash 不可比較，不做此判定。全量涵蓋增量：要求全量時，排隊中的增量直接升級。**觸發只負責排程，執行與否由 worker 依 target 的 `full_policy` 決定**（agent 的 `trigger_scan(full=true)` 與 `full_cron` 都適用）：距上次成功的全量未滿 `min_interval_hours`（預設 24）時改做增量；不在 `window`（如 `01:00-06:00`，worker 當地時間，可跨午夜）內時狀態改為 `deferred`，時段開始後才執行，期間增量照常進行。人工 `fileatlas scan --full` 不受策略限制。Pillow 讀不了的 SVG、HEIC／HEIF 不送進 `image` 擷取器。策略在掃描輪到它時，於鎖住 target 的同一個交易內再判斷一次，不符合就延後或改成增量 |
| D21 | 搜尋後端（M6） | 不使用 Elasticsearch／OpenSearch。全文與檔名搜尋用 DB 內建：SQLite 用 FTS5 trigram tokenizer，PG 用 `pg_trgm`（GIN）；兩者都以 trigram 做子字串比對，中日韓文字不需斷詞。查詢少於 3 個字時退回 `LIKE`。向量搜尋見 D24。內文搜尋每把 key、每個網頁帳號（設定 App 開啟的 `local` 除外）限 10 分鐘 30 次、一天 300 次（依 audit_log 計算，搜尋前先寫入紀錄，同時送出也不能超過；執行後出錯的也算），減少以反覆搜尋推測內容的可能；**無法完全防止**，不能接受時請不要開啟 `content_index`。每個資料夾的 `content_index` 就是內文搜尋的開關（預設關閉，在設定 App 的資料夾選項）：關閉時依內文搜尋一律回錯誤，不是回 0 筆，關閉後立即生效；`list_targets` 以 `text_search` 告訴 agent 能不能用（masked 一律為 false） |
| D22 | 內文擷取（M6） | 新增 `content` 擷取器，把 txt／md／PDF／Office 的內文轉成純文字，存在獨立的 `entry_text` 表（每檔最多 65,536 字元，超過標 `truncated`），**只供全文索引、LLM、embedding 使用，任何 API／MCP 都不回傳**；全文搜尋只回傳命中的項目，不回傳片段。依 target 的 `content_index`（預設 false）開啟；敏感檔、雲端佔位檔一律不擷取。MVP 用既有的 pypdf 與 zipfile，不新增重量級相依。上限：每個部件解壓後 16 MiB、每檔合計 64 MiB、投影片 2000 張、PDF 5000 頁、CPU 時間 30 秒，超過時保留已擷取的部分並標 `truncated`；含 DOCTYPE 的 XML 拒絕解析 |
| D23 | LLM 摘要與標籤（M6） | 可插拔的 provider：OpenAI 相容端點（Ollama、LM Studio、vLLM 等本機或內網服務）與 Claude API；API key 只走環境變數。依 target 的 `llm.provider` 開啟（預設關閉）；**使用雲端 provider 的 target 必須另外設定 `llm.allow_cloud: true`**，避免內文在未經同意下離開本機。由 worker 在掃描後排程，只處理內容 hash 或 prompt 版本改變的檔案，並有每輪上限。輸出：摘要（≤ 200 字）與最多 5 個標籤（寫入 `entry_tags`，source=llm）。LLM 不能呼叫任何工具，輸出只當資料存放；檔案內文可能含有指令，回傳給 agent 時標示為「由檔案內容產生」 |
| D24 | Embedding（M6） | provider 只支援 OpenAI 相容的 `/v1/embeddings`（Claude API 沒有 embedding 端點）。向量存在 SQLite 的 `sqlite-vec`（vec0 虛擬表）或 PG 的 `pgvector`；每個 target 固定一個模型與維度，換模型就重建。內文切塊（每檔最多 N 塊）後各自嵌入，查詢時取每檔最高分。新增 MCP tool `semantic_search` |
| D25 | 目的地衝突與取代（M7） | 預設仍不覆寫。move／rename 的目的地已有檔案時，只有操作明確帶 `replace: true`、且既有檔案符合 target 的 `replaceable` 規則（ext／mime／glob，語法同 `tag_rules`；或 `replace_identical: true` 且兩者 hash 相同）才允許，否則提出 Plan 時整份拒絕。取代＝先把既有檔案移入隔離區，再放入新檔；因為等同移除，需要 `full` 模式且一律人工核准。undo 逆序還原：新檔移回原處，舊檔從隔離區還原。資料夾與敏感檔永遠不可被取代。`replace_identical` 要兩邊都是完整 hash（部分 hash 相同不算），有 SHA-256 時也要相同；執行前（observe 為匯出時）再逐位元組比對。「同一個檔名」依 target 是否區分大小寫判斷；隔離與還原使用舊檔原本的寫法 |
| D26 | 中斷復原（M7） | Executor 在每一步動檔案之前，先把該步標為 `running` 並 commit。行程中斷後，worker 每次 tick（含啟動後第一次）與 `fileatlas plan recover <id>` 會檢查心跳超過 10 分鐘的 `executing` Plan：`running` 那一步依檔案系統判斷——來源不在、目的地在且大小與 hash 相符就視為已完成並補記索引（只改大小寫的改名看磁碟上實際的名稱；停在 `<名稱>.fa-tmp` 時改回原名）；來源在、目的地不在就視為未執行；其他情況標為失敗、需要人工處理。之後 Plan 轉為 `partially_done` 或 `failed` 並解除鎖定，可以照常 undo。任何例外都只讓那一份 Plan 失敗並釋放 target，不影響掃描與其他 Plan；檔案已移動但索引更新失敗時放回原位，放不回去就寫明檔案在哪裡。自動放回舊檔前比對大小與 hash。心跳由背景執行緒每 30 秒更新，一步做多久都不會過期；執行的行程與復原的行程各以 `plans.holder` 的識別碼持有這份 Plan，動檔案與寫入結果之前都要確認仍持有，被接手的行程立即停止。開始執行前先鎖住 target 再檢查有沒有掃描或其他 Plan。資料夾與連結以搬動前記下的參考值（`plan_ops.seal`）判斷是不是同一個，不同時標為需要人工確認 |
| D27 | 移除門檻（M7） | 移除與取代合計的項目數（資料夾以底下的檔案數計）不得超過 target 的 `max_remove_per_plan`（預設 200），超過時提出 Plan 就拒絕。核准畫面一律列出移除數量、總大小與最大的幾個項目；超過 `remove_confirm_files`（預設 20）或 `remove_confirm_bytes`（預設 1 GiB）時，必須輸入確認字串（例如 `REMOVE 37`）才能核准。數量直接由索引計算，核准時再檢查一次上限；資料夾內沒有索引的檔案不計入，但會在核准畫面列出數量。每把 key 另有提出計畫的上限：50 份等待核准、10 分鐘 60 份、1 天 500 份或 10 萬個操作、同時處理 4 份、目的地 4096 字元與 256 層 |
| D28 | hash 驗證與 purge 加強（M7） | Executor 對檔案做 move／rename／remove／取代之前，依 target 的 hash 設定重算 hash（大檔用部分 hash），與提出時記錄的 hash 不同就讓該步失敗；資料夾比對內容指紋（見本列最後）。部分 hash 連同當時每段的大小（`hash_chunk`）一起記錄，之後改了 `partial_hash_chunk_mib` 仍以原本的大小比對。移入隔離區時記錄 hash，purge 前重算比對，不同就拒絕刪除。purge 不再有 `--yes`，必須輸入要刪除的項目數。還原與 undo 前做同樣的比對，在隔離區被改過的項目不能還原。資料夾操作在提出時記下索引中的內容指紋，核准與執行前不同就拒絕。移入隔離區之前另記整個檔案的 SHA-256、連結指向與資料夾逐項內容（一個操作最多讀 8 GiB、20,000 個檔案），還原前比對；沒有完整紀錄時由使用者加 `--accept-unverified` 還原。move／rename 同樣在搬動前記下 SHA-256，undo 只和它比對；為了不讓搬大檔變慢，超過 `partial_hash_threshold_mib` 的檔案（或含有這種檔案的資料夾）不記，undo 時由使用者確認。資料夾操作前也比對磁碟與索引 |
| D29 | 操作紀錄與人工稽核（M7） | 人工 CLI 操作（核准、拒絕、匯出、執行、undo、recover、隔離區還原與 purge、runs approve／reject、history prune、apikey create／revoke、user 帳號管理）寫入 `audit_log`（interface=`cli`，caller=作業系統使用者）。新增 `fileatlas oplog`，依時間列出所有已執行的檔案操作；`fileatlas plan undo <id> --op <seq>` 可只還原單一步（與整份 undo 相同的前置檢查，不符合就拒絕） |
| D30 | 唯讀網頁介面（M8） | `serve` 在 `/ui` 提供靜態網頁（不載入外部 CDN，Windows／Linux 原生可用；M8 不需建置工具，M9 起前端改用 Vue 3，見 D31）。以**帳號密碼**登入：帳號只能用 CLI `fileatlas user` 建立，設定可看的 target 與 clear／masked，不分角色；密碼以 scrypt 雜湊，連續失敗會暫停登入；登入後發 HttpOnly、SameSite=Strict 的 session cookie（資料庫只存 token 的 SHA-256），閒置或超過最長時間就失效。網頁帳號只能登入網頁、不能呼叫 REST／MCP，API key 也不能登入網頁。所有資料都經 AtlasService（interface=`web`），一樣經過 masking 與 audit；service 只允許唯讀 tool。只讀：不提供提出 Plan、核准、還原、purge，也不提供檔案內容、下載或預覽。登入：同時處理最多 8 個（超過回 429）、同時計算密碼雜湊最多 2 個，計算時不佔資料庫連線；各種失敗都算一次雜湊，時間相近。`serve` 檢查 Host 標頭：接受 IP、localhost 與這台電腦的名稱（含 `.local`）；其他名稱（包括 `nas.lan`、Docker 的服務名稱）要列在 `web.allowed_hosts`，或帶有效的 key 連線。不提供 `/docs`、`/redoc`。登出要伺服器確認才算完成；名稱與 agent 文字中看不見的字元顯示成代碼。登入失敗先限制**來源位址**（IPv6 以 /64 計，記在記憶體，重新啟動就清除；細節見 §10.2），帳號累計到 4 倍才暫停，免得別人故意輸錯就讓本人不能登入；來源無法分辨時（隔著不受信任的代理）只看帳號、維持原本的次數 |
| D31 | 網頁前端框架（M9） | `/ui` 前端改用 **Vue 3 + Vite + TypeScript**，取代 D30 的「不需建置工具」。原始碼在 `src/web/`（不進 wheel），**建置產物 commit 到 `src/fileatlas/ui/static/`**，所以安裝、執行、wheel 與 Docker 都不需要 Node；Node（LTS）只在修改前端時需要。執行期相依只用 `vue` 與 `vue-router`（hash 模式），不用 UI 元件庫、狀態管理套件或 CSS-in-JS；仍不載入外部資源，CSP 不放寬（不加 `unsafe-inline`／`unsafe-eval`）。禁止 `v-html`，伺服器資料一律以文字插值顯示。D30 的登入、session、唯讀限制與 `/ui/api/*` 都不變，安全邊界仍在後端 |
| D32 | 部署矩陣（最終版本） | 依用途有不同的預設部署方式，**任何用途都必須仍能不靠 Docker 原生執行**：① **NAS 共享**：由使用者自行把 SMB 共享掛載到個人電腦（Windows 磁碟機代號或 UNC、macOS Finder、Linux `mount`），FileAtlas 依該電腦的部署方式執行（②～④），把掛載點當一般路徑掃描；權限由掛載時使用的 NAS 帳號決定，掛載與帳號都在使用者手上，權限相對可控（2026-12-13 決定，取代原本「在 NAS／Docker 主機以 CIFS volume 直連」的做法，M11 因此取消）；② **Linux 本機**：Docker compose，主機目錄 bind 進容器（要掃 NAS 就由使用者自行在主機掛載）；不用 Docker 時可用 x64 免安裝版（2026-12-24，D36）；③ **macOS**：原生執行（不用 Docker，因為 VirtioFS 看不到 `SF_DATALESS` 等 macOS metadata，D7 會失效）；④ **Windows**：安裝程式或免安裝 exe（D44）。不採用：NFS（以用戶端 uid／IP 控管，權限不一定與 NAS 帳號一致）、WebDAV／SFTP、容器內自行 `mount.cifs`（需要 `CAP_SYS_ADMIN`，權限放大）、在 NAS 或 Docker 主機以 CIFS volume 直連（帳密存在 Docker volume 設定中，2026-12-13 取消） |
| D33 | 讀寫分離掛載（`exec_root`） | target 新增選用的 `exec_root`：Surveyor 只用 `root`，Executor 只用 `exec_root`（未設定時等於 `root`）。典型用法是同一份資料的兩個掛載：`root` 為唯讀掛載（NAS 用只有讀取權限的帳號，例如 `fileatlas-ro`），`exec_root` 只有使用 organize／full 時才掛，且為可寫（例如 `fileatlas-rw`）。讓「Surveyor 只能讀」在作業系統／NAS 層級成立。Executor 執行前先確認兩個掛載指向同一份資料（比對根目錄與 Plan 涉及項目的 size、mtime、inode），不一致就拒絕執行。`exec_root` 存在 target 設定（`scan_targets.config`）中，不另設欄位；undo、中斷復原與隔離區的還原／purge 也都經過同一個檢查，檢查失敗時不取得鎖、不改變 Plan 狀態（execute 則標為 failed「未執行」） |
| D34 | 部署 profile | 設定新增頂層 `profile`：`nas`、`linux-docker`、`macos`、`windows-portable`。未設定時：攜帶模式 → `windows-portable`；macOS → `macos`；其他不套用 profile。profile 只提供預設值，設定明確寫出時以設定為準：`nas`（掃描掛載到本機的 NAS 共享時使用）大小寫一律不分（SMB 存取不分大小寫）、`extract_workers` 預設 2；其餘 profile 目前沒有額外預設值（M12 起 `nas` 加上網路檔案系統的預設）。**大小寫**的生效值依序為：target 設定 > profile > 掃描時唯讀實測（把根目錄多個名稱的 ASCII 大小寫反轉後 lstat，依多數決定；無法判斷時看前 20 個子資料夾，至少兩個一致才採用）> 平台推定；生效值與來源存在 `scan_targets.case_sensitive`／`case_source`，重新同步 YAML 時保留實測值。**內建排除**（`builtin_exclude`，預設開啟，所有 profile 相同）：回收桶、快照目錄、NAS 縮圖與中繼資料、macOS／Windows 暫存檔、Office 鎖定檔（清單見 `config.BUILTIN_EXCLUDE`），再加上 target 的 `exclude`。**攜帶模式**：打包後的執行檔旁有 `portable` 標記檔時，設定檔在執行檔旁、DB 與 `mask_secret` 在 `data/`，否則照 platformdirs |
| D35 | 網路檔案系統 | 每次 run 偵測並記錄 target 的檔案系統類型（Linux 讀 mountinfo、macOS 用 statfs、Windows 判斷網路磁碟）。是網路檔案系統（cifs／smb）時：錯誤分類新增 `network`，網路錯誤連續超過門檻就中止 run 且不做刪除；單一目錄列舉逾時視為網路錯誤；`needs_recheck` 的時間窗口加上可設定的 `clock_skew_seconds`；擷取可設定讀取節流（MiB/s）；Windows 上不逐檔 lstat 取 inode（`inode_stable: false` 時）。**DB（SQLite）放在網路檔案系統上就拒絕啟動**。SMB 帳密不由 FileAtlas 管理，由使用者在作業系統掛載時提供。列舉逾時是「連續 `list_timeout_seconds` 沒有進展」，仍在讀取的大資料夾不算 |
| D36 | 背景常駐與打包 | 新增 `fileatlas service install／uninstall／status`，讓原生執行的 `serve` 常駐：Windows 用工作排程器（登入時啟動，不需系統管理員）、macOS 用 launchd LaunchAgent、原生 Linux 用 systemd `--user`。Windows、macOS 與 Linux（x64，使用者 2026-12-24 決定）用 PyInstaller **onedir** 打包（不用 onefile：啟動慢且容易被防毒誤判），Windows 為 zip 免安裝、macOS 為執行檔或 `.app`、Linux 為 tar.gz。**不做程式碼簽章與 Apple 公證**：文件說明如何手動放行（Windows 免安裝版用 `Unblock-File`、安裝程式在 SmartScreen 選「仍要執行」、macOS「系統設定 → 隱私權與安全性 → 強制打開」或移除 quarantine 屬性）。macOS 的「完整磁碟取用權限」等 TCC 授權綁定在程式身分上，未簽章或以 uv 安裝時，升級後可能需要重新授權。從原始碼啟動時使用 `python -P`，系統工具用系統目錄的絕對路徑，不會執行目前資料夾裡的同名檔案；日誌在執行中也限制大小；程式資料夾可被其他帳號修改時，安裝常駐與「服務」頁會警告。打包要求 Python 3.12.16 以上，並檢查打包檔沒有本機路徑 |
| D37 | 執行模式：常駐／臨時（M15a 已實作） | `serve --run-mode resident`／`ephemeral`（設定 `run_mode`）。**常駐**＝現行行為，配合 D36 常駐。**臨時**：由本機設定 App（D43）或指令開啟，`ephemeral_idle_minutes`（預設 5）內沒有任何通過 API key 驗證的 REST／MCP 呼叫或網頁操作就自行結束；有掃描或 Executor 正在執行時不結束，等它完成再重新計時。臨時模式不跑 `cron` 排程（只處理 agent 觸發的掃描與已核准的 Plan）。stdio MCP 由 agent 啟動、隨 agent 結束（stdin 關閉），不套用閒置逾時：Codex 不會重新啟動已結束的 MCP，之後的呼叫全部是 `Transport closed`（2026-12-26 修正；能否查詢由 D52 控制）。只開 api／mcp 時，掃描與 Plan 由另一個 worker 處理，該行程也只看呼叫 |
| D38 | 權限細分（M15a 已實作） | API key 的操作模式（D16）拆成可分別開關的權限：`rename`（mkdir、move、rename 一起開關，使用者 2026-12-15 確認）、`remove`：`none`／`safe`（移入 `.fileatlasdelete`，D41）／`permanent`（真正刪除，D42）、顯示 `clear`／`masked`（D17 不變）。`observe`／`organize`／`full` 保留為預設組合（observe＝全關、organize＝rename、full＝rename＋remove safe）；既有 key 依原模式換算，行為不變。每項權限都不能超過 target 上限（`max_rename`、`max_remove`），observe 仍代表「只能提出建議」 |
| D39 | 目錄白名單（M15a 已實作） | API key 可設定 `scope`：target 內允許的相對目錄清單（勾選的目錄含其底下全部）。白名單外的項目對該 key **完全不存在**：tree、搜尋、檔案資訊、重複檔、變更歷史、統計都只計算白名單內，查詢白名單外的 id 或路徑一律回 not_found（不回 forbidden，避免洩漏存在），訊息與真的不存在時完全相同；從白名單外移入的項目，變更歷史（含檔案資訊的 `recent_changes`）不附原本的路徑，也不列在外面時的變更；Plan 的來源或目的地在白名單外整份拒絕；Plan 的錯誤訊息同樣不能透露白名單外的資料夾或名稱是否存在（白名單外的目的資料夾視同不存在，目的地先檢查白名單再檢查是否已存在）。重複檔只列白名單內的副本，數量也只算白名單內。未設定 `scope`＝整個 target（現行行為）。建立或修改 key 時 target 不存在就拒絕；既有 key 的白名單含不存在的 target 時，只能存取列到的 target。上層資料夾不回傳時間。比對區分大小寫；不分大小寫的資料夾先換成索引中的寫法，有多個只差大小寫的就不算。執行時經由連結到達的實際位置也要在白名單內 |
| D40 | Agent 行為紀錄（M15a 已實作） | 沿用 `audit_log`（SQLite 預設；用 PostgreSQL 時在 PG）。補齊：驗證失敗也記（無 key／錯 key，記來源介面，不記 key 明文）、Plan 的提出與 Executor 每一步連到提出的 key、臨時模式的啟動與閒置結束。`params` 依 key 的顯示模式記錄（masked key 的紀錄不含真實路徑）。新增 `fileatlas audit list`（依時間、key、tool、狀態篩選）與保留天數 `audit_days`（預設 365，0＝永久）；本機設定 App 提供檢視。沒有通過驗證的呼叫，同一種每小時合併成一筆，`attempts` 是至少的次數 |
| D41 | 安全移除目錄 `.fileatlasdelete`（M15a 已實作；取代 D19 的目錄名） | 安全移除改為移到 `<root>/.fileatlasdelete/<plan_id>/<原相對路徑>`，目錄結構與原位置相同；有 `exec_root` 時建在 `exec_root` 下。保留天數、還原、purge 規則不變（D19、D28）。既有 `.fileatlas-quarantine` 的項目照舊記錄路徑、照舊可還原與 purge，不搬移；兩個目錄名都永遠排除在掃描之外 |
| D42 | 永久移除（M15a 已實作；放寬 D19「刪除只有 purge」） | 使用者 2026-12-12 決定：允許 agent 提出真正刪除。條件全部成立才可執行：key 有 `remove: permanent`、target 設 `allow_permanent_remove: true`（預設 false）、**每份 Plan 一律人工 CLI 核准**（不受 `auto_approve_organize` 影響），核准時顯示「無法復原」並要求輸入 `DELETE <數量>`。Executor 刪除前依 D28 重算 hash，不符就停止；索引中沒有 hash 的檔案（尚未擷取或擷取失敗）不能永久移除，提出時與執行時都拒絕；資料夾在提出時把底下所有項目的指紋（路徑、類型、大小、mtime、hash；`store/tree.py`）記在 `plan_ops.expect_hash`，核准與執行時索引都要與它相同、磁碟也要與索引相同，所以提出後的任何變動即使已掃描進索引也會停止；敏感檔（D14）仍不可操作；`max_remove_per_plan` 照算；每一步寫入操作紀錄，undo 對這類步驟回報「不可還原」。observe 模式匯出的腳本仍只產生安全移除。實作：先移入 `.fileatlasdelete` 再立即刪除；中斷於兩者之間時項目留在 `.fileatlasdelete`，`plan recover` 不自動刪除，由人 purge；移入後刪不掉（被鎖住、唯讀）時該步標為 failed，並建立 `quarantine_items`（`reason=delete`），由人 purge 或 restore。`plan_admin.approve` 本身檢查確認字串，CLI 以外的呼叫者也繞不過；核准後 target 關閉永久移除時 Executor 拒絕執行。移入暫存位置後再比對一次資料夾指紋才刪除 |
| D43 | 本機設定 App（M15b 已實作） | 只在本機使用的設定介面，隨 M13／M14 的免安裝版提供（系統匣圖示＋設定視窗）：切換常駐／臨時與開關服務（D37）、建立與編輯 API key 的權限（D38）、以目錄樹勾選白名單（D39）、檢視 agent 紀錄（D40）。只綁 127.0.0.1、以啟動時產生的一次性 token 驗證，網頁 `/ui` 仍唯讀（D30），REST／MCP 不能呼叫它。**Plan 核准仍只在 CLI**。技術選型（使用者 2026-12-15 決定）：pywebview 包現有 Vue 前端（Windows WebView2、macOS WKWebView）＋本機管理端點，系統匣用 pystray。實作決定（使用者 2026-12-15）：**常駐**交給 M13／M14 的系統服務（App 負責註冊、移除與看狀態，關掉 App 不影響服務）；**臨時**由 App 啟動 `serve --run-mode ephemeral` 子行程，閒置後自行結束；兩者互斥（同一個 DB 只有一個 worker）。Linux 不開原生視窗，以預設瀏覽器開同一個本機頁面、沒有系統匣。系統匣放在獨立的小行程（pywebview 與 pystray 都要主執行緒），以 stdout 傳「開啟／結束」。管理端點除了 cookie，還要求只發一次、存在分頁中的標頭值（cookie 會送到同一台電腦的其他埠）；CSV 匯出用單次票證；Linux 以只有本人能讀的暫存轉址檔開啟，連結不出現在命令列。一次性 token 由頁面以 POST 換成 cookie 與標頭值，網址本身不能登入。服務是不是自己的，以資料庫中的票證證明，不只看 `/healthz`；埠被無法確認的程式占用時警告並拒絕修改設定（可以換埠），也不建立 key |
| D44 | Windows 安裝與移除（M16 已實作） | 使用者 2026-12-16 決定：**Inno Setup 安裝程式，免安裝 zip 保留**（攜帶模式照舊）。單一使用者安裝、不需要系統管理員，程式預設放 `%LOCALAPPDATA%\Programs\FileAtlas`（第一次安裝可選其他位置），不放 `portable` 標記：設定、DB、`mask_secret`、日誌都在 `%LOCALAPPDATA%\fileatlas`，升級不會動到。**安裝時建立**：程式檔、開始功能表「FileAtlas 設定」捷徑（`fileatlasw.exe app`）、「應用程式與功能」的移除項目（Inno 寫入 `HKCU\…\Uninstall`）、第一次安裝時的起始設定（沒有 target）；選擇「登入 Windows 時啟動」時執行 `service install`（D36 的排程工作）。FileAtlas 本身不寫其他登錄檔。**移除時清除**：排程工作（含圖示的，D56；只限指向安裝資料夾的）、安裝資料夾裡執行中的行程、程式檔、捷徑、移除項目、Windows 為系統匣圖示記下的設定（`HKCU\Control Panel\NotifyIconSettings` 中指向安裝資料夾的項目）；**資料詢問後才刪、預設保留**（只刪預設位置；`database_url` 指向別處或 PG 時不動）。不處理：被管理目錄裡的 `.fileatlasdelete`（使用者的資料）、Claude Desktop 的 MCP 設定（使用者的檔案，結束頁提醒）、防火牆規則（需要系統管理員，文件說明手動指令）。不簽章（D36）。安裝到自訂資料夾時先收緊權限，只有本人、Administrators 與 SYSTEM 可以寫入；由排程或行程找回的舊位置要先確認擁有者。上層資料夾可以被其他帳號改名或換掉時，不能新安裝在底下；已經裝在那裡的可以升級，但會警告 |
| D45 | 在設定 App 管理掃描設定（M17 已實作；放寬 D43「不修改 target 設定、不觸發掃描」） | 使用者 2026-12-24 決定：App 可以新增、修改、停用要掃描的資料夾，並設定排程、顯示模式、權限上限（observe／organize／full、改名、安全移除）與搬移改名的自動核准（開啟時警告並再次確認）。同日同意加入「立即掃描」（增量，只排進佇列；全量仍只在 CLI）。**永久移除只能改設定檔，Plan 核准與 purge 仍只在 CLI**。YAML 仍是唯一來源（D4）：App 用 PyYAML 的節點位置 直接修改同一份檔案並保留註解，不另存一份設定。REST、MCP、`/ui` 都不能修改。2026-12-24 另加入服務使用的埠（設定檔 `port`，預設 8765；`--port` 可覆寫）。細節見 §15。掃描期間每 `poll_seconds` 也檢查一次設定檔並同步進資料庫；進行中的掃描沿用開始時的規則 |
| D46 | 不告訴 agent 實際位置（已實作） | 使用者 2026-12-25 決定：能執行指令的 agent 拿到實際路徑，就可能不經過 Plan 直接改檔案。REST 與 MCP 一律不回傳 target 的實際位置，clear 也一樣：`list_targets` 沒有 `root`，掃描備註、掃描錯誤與 Plan 操作的錯誤訊息把 `root`／`exec_root` 換成 `<資料夾>`（`TargetAccess.public_text`），MCP 未預期的例外不回傳細節。網頁帳號與設定 App 是使用者本人，照常顯示；`audit_log` 保留原文。**這只減少線索，不是存取控制**：agent 仍可能讀設定檔、索引資料庫或搜尋磁碟；要擋住直接存取，須讓 agent 以沒有權限的另一個作業系統帳號執行（`docs/usage.md`「避免 agent 繞過 FileAtlas」）。訊息中其他的絕對路徑換成「<路徑>」。路徑過長只在相對路徑本身超過時告訴 agent。Executor 的錯誤只說明 Plan 指名的項目，細節寫在 `plans.notes`，由 `plan show` 與計畫確認視窗顯示 |
| D47 | MCP 只提供兩個工具（已實作） | 使用者 2026-12-25 決定：agent 連上後，工具清單每個對話都會載入，沒用到也佔用上下文；回傳內容則維持不變。12 個工具收成 `fileatlas_query`（查詢，readOnly）與 `fileatlas_request`（提出 Plan、觸發掃描），以 `action` 選擇動作、`params` 帶參數；詳細用法由 `action="help"` 列出，參數錯誤時的訊息也附上用法。工具清單加使用說明約 4,560 → 520 估計 token。查詢與提出變更分開，使用者才能只允許查詢自動執行。REST 不變，`audit_log` 照舊記錄實際的動作名稱。`help` 只回傳固定說明、不碰資料，因此不需要 key、不寫 audit（與 MCP 的 `tools/list` 相同） |
| D48 | 開放區域網路連線（已實作） | 使用者 2026-12-25 決定：只需要這台電腦與區域網路，不做 VPN 或 HTTPS。設定 `lan_access`（預設 `false`）；開啟後 `serve` 改聽 `0.0.0.0`，由 `web.LanGuard` 依連線來源限制：這台電腦照常，私有 IPv4 位址只能用 `/mcp`，其他來源與路徑（REST、`/ui`、`/metrics`、`/healthz`）一律 403。連線沒有加密，因此在設定 App 開啟時後端必須要求確認（428）。明確指定 `--host`（例如 Docker）時不套用，維持原本行為。Host 檢查見 D30。Windows 以獨占方式監聽；埠的任一位址已被其他程式使用時不啟動 |
| D49 | 介面多語言，文字與網頁分開（已實作） | 使用者 2026-12-25 決定：繁體中文、簡體中文、英文、日文，並要求文字與網頁開發分離。文字放在 `src/fileatlas/locales/<語言>/*.json`，前端在開啟頁面時才載入，Python 也讀同一份；改文字或新增語言不必重新建置前端。範圍是 `/ui`、設定 App 與安裝程式；CLI、MCP、REST、日誌與 audit_log 維持繁體中文。前端用 vue-i18n（執行時編譯不使用 `eval`，CSP 不必放寬）；沒有採用 Paraglide，因為它把文字編進 JS，每次改文字都要重新建置。推翻 D31 的「不引入 i18n 套件」。見 §15.9 |
| D51 | 只在登入時自動啟動，不提供開機時啟動 | 使用者 2026-12-25 決定，實測後放棄開機啟動。程式放在使用者可寫的資料夾，開機啟動的行程只要有較高權限，換掉程式就能提升權限。實測（Windows 11、帳號屬於系統管理員群組）：① 工作排程器 `BootTrigger`＋`S4U`，即使設 `LeastPrivilege`，行程仍有系統管理員權限；② 先經 `runas /trustlevel:0x20000`，系統管理員群組停用，但完整性層級仍是 High，工作也停不掉 FileAtlas，停用、升級、移除都會失敗。Windows 服務用 SYSTEM 執行有同樣問題，用使用者帳號要儲存密碼。確實需要未登入也能連線時，再設計低權限專用帳號的服務（掃描資料夾與資料庫要逐一授權） |
| D52 | 服務開關控制所有 MCP 連線 | 使用者 2026-12-26 決定。`fileatlas mcp`（stdio 與它的 HTTP）由 agent 或使用者另外啟動、直接連 DB，原本服務停了仍可查詢。現在每次呼叫在驗證 key 之後檢查 worker 租約（`surveyor/lease.py` `worker_running`）：沒有有效租約就以 `forbidden` 拒絕並寫入 audit_log；行程照常啟動，服務打開後不用重新啟動 agent。強制結束而沒釋放的租約不算執行中。臨時服務（D37）把通過驗證的 stdio 呼叫也算活動（查 audit_log），agent 還在查詢時不會結束。只啟動 `serve --only api`／`mcp` 而沒有 worker 時，stdio 不能查詢 |
| D53 | 設定 App 可以修改更多設定（放寬 D45「其他進階設定只能改設定檔」） | 使用者 2026-12-26 決定，已實作。「設定」頁加上「登入時自動啟動」（與「服務」頁的常駐是同一個狀態）、臨時服務閒置時間、agent 紀錄保留天數、網頁登入、日誌與效能；資料夾加上掃描範圍、全量掃描的排程、檔案內容、保留天數、標籤與取代規則、移除門檻等安全限制、網路磁碟與相容性。**仍只能改設定檔**：永久移除、名稱與位置、`quarantine_dir`、`exec_root`、`profile`、`run_mode`；資料庫與假名密鑰走環境變數。App 仍沒有「立即全量掃描」。後端以固定欄位的模型接收，超出清單的一律拒絕；內建敏感檔樣式不能從 App 移除。細節見 §15.10 |
| D54 | 計畫確認視窗（已實作；放寬 D18、D27、D43「核准只在 CLI」） | 使用者 2026-12-26 決定：計畫提出後跳出視窗，按「同意執行」就執行，不用輸入指令；永久移除（D42）仍只能在 CLI。`serve` 的 worker 行程每 3 秒檢查待核准的 Plan（`app/approvals.py` `ApprovalPrompter`），有還沒問過的就啟動 `fileatlas app --approvals`：獨立行程、置頂的 pywebview 視窗，同時只有一個。視窗列出全部操作、移入隔離區的數量與大小、與索引的差異；按下按鈕取代輸入 `REMOVE <數量>`，後端比對畫面上的數量與現在相同才核准，仍由 `plan_admin.approve` 檢查，並寫 audit_log（`plan.approve`，interface=`app`）。核准端點只存在於這個視窗自己的本機管理端點（一次性 token、Host 檢查，同 D43）；設定 App、REST、MCP、`/ui` 都沒有。不由 agent 在聊天中代為核准，因為 FileAtlas 無法分辨使用者是否真的同意過。視窗會顯示 agent 寫的說明（MCP 的 `rationale` 必填；控制字元與改變書寫方向的字元會寫成代碼）。鍵盤觸發的按鈕要先勾選「我看過了」，而且視窗出現 1 秒內按鈕無效，避免正在別處打字的 Enter 變成核准。執行成功後 5 秒自動關閉，失敗時留著；按「拒絕」就直接關閉，還有別份時換下一份（使用者 2026-12-27 決定）。視窗大小固定（`resizable=False`，螢幕放不下時縮小）、沒有標題列（D57）；含永久移除的 Plan 要到 CLI 核准，所以保留「關閉」。用 Alt+F4 或「關閉」離開時 Plan 維持待核准，下次啟動服務或有新的 Plan 時再列出；視窗開著時臨時服務（D37）不算閒置。沒有原生視窗的環境（Linux、Docker）用 CLI：`fileatlas plan watch` 在終端機等待計畫，逐份顯示說明與清單後由使用者輸入 y／n。它只接受終端機輸入（管線會拒絕）、丟棄計畫出現前就打的字、Enter 不算回答；一般移除以 y 取代 `REMOVE <數量>`，核准前比對畫面上的數量，永久移除仍要再輸入 `DELETE <數量>`；離開時計畫維持待核准。限制：能操作桌面的 agent 也可能按到按鈕，和它能執行 CLI 的風險相同。視窗最上方是計畫編號與名稱（標明由 AI 取、最多兩行），接著是系統計算的操作摘要與警告，agent 寫的理由放在限高的框內；「同意執行」是黃色，和其他按鈕不同（使用者 2027-01-01 決定）；移除資料夾時列出其中沒有索引的檔案數，並說明會一起移動。連續 3 次沒有決定就關掉後，新的 Plan 延後再跳出 |
| D55 | 執行前是否先詢問（已實作；放寬 D18「remove 一律人工核准」） | 使用者 2026-12-26 決定：不在意逐份核准、或已自行管理 AI 可見範圍的使用者，可以關閉詢問，讓 agent 的計畫直接執行；沒有桌面的主機也適用。全域設定 `ask_before_run`（預設 `true`），在設定 App 的「設定」切換（關閉時後端必須要求確認，audit `app.config.ask`），或直接改 YAML。關閉後，權限內的 Plan（含移入隔離區）提出時就是 `approved`。仍走同一條路：權限上限、`max_remove_per_plan`、Executor 的執行前檢查、操作紀錄與 undo 都不變；observe 仍只能建議。不受影響、一律要核准的：永久移除（D42）、masked 的 mkdir／move／rename（執行成敗會透露真名）。值隨 target 同步到 `scan_targets.config`，所以 stdio MCP 等其他行程不用重新啟動就生效；資料庫沒有這個值時視為要詢問。關閉前已在等待的 Plan 不會自動核准。要直接執行的資料夾移除，若其中有索引以外的檔案（系統自動產生的不算）或無法在 2 秒內確認，改為等待核准，不告訴 agent 原因。沒有人核准過的 Plan 在執行前以目前的設定與 key 狀態重新確認，不符時退回待核准 |
| D56 | 登入時顯示系統匣圖示（已實作，只有 Windows） | 使用者 2026-12-26 決定。常駐的 `serve` 沒有介面，登入後右下角什麼都沒有，看起來像沒有啟動。啟用常駐時另外建立排程工作「FileAtlas Icon」，登入時執行 `fileatlasw.exe app --background`：只放圖示，點了才啟動管理端點並載入設定視窗。不由 `serve` 啟動，是因為結束排程工作時可能連同子行程一起結束，在設定視窗關閉常駐或改埠會關掉使用者正在用的視窗；停用常駐時也只刪除這個工作，不結束它。同一份設定檔只開一個設定 App（具名 mutex／event）：再開一次會叫出原本的視窗。從圖示選「結束」只關閉設定 App，服務照常，下次登入再出現。升級時安裝程式會為舊版開啟的常駐補上（`service install --icon-only`）。macOS 沒有實作。單一執行個體以設定檔旁的鎖定檔判斷 |
| D57 | 設定視窗與計畫確認視窗不顯示 Windows 標題列（已實作，只有 Windows） | 使用者 2026-12-27 要求。設定視窗由頂列代替標題列：可以拖曳視窗，右側有最小化、最大化、關閉（`POST /api/window`，只影響視窗、不寫 audit）。不用 pywebview 的 frameless（會失去邊緣縮放、貼齊與陰影）：`app/frame.py` 保留原本的視窗框，只在 `WM_NCCALCSIZE` 去掉標題列；拖曳用 WebView2 的 `app-region`。舊版 WebView2 不支援時保留原本的標題列。因為視窗訊息由 Python 處理，其他執行緒不能用不放開 GIL 的方式操作視窗（例如 pywebview 的 `on_top`），否則會卡死。計畫確認視窗（D54）由最上面那一列拖曳，沒有視窗按鈕 |
| D58 | 檢查更新與直接升級（已實作，只有 Windows 安裝版能直接升級） | 使用者 2026-12-27 要求。設定 App 的「設定」頁按「檢查更新」才連線到 GitHub Releases，**不自動檢查**，不傳送使用者的資料；確認後下載安裝程式，與發行的 `SHA256SUMS.txt` 相符才以安靜模式執行，安裝到目前的位置，完成後重新開啟設定視窗（`app/update.py`）。只接受這個 repo、同一個版本的檔案；有計畫正在執行時拒絕。沒有程式碼簽章，檢查碼與安裝程式放在同一個地方，只能擋下載損壞，擋不了 GitHub 帳號被盜用。免安裝版、Linux、macOS 只開啟下載頁。檢查、安裝與開啟下載頁都寫 audit；REST、MCP、`/ui` 不能呼叫。安裝檔本身也避免一台電腦出現多份，見 §14.2 |
| D59 | 安裝時加入 `fileatlas` 指令（已實作） | 使用者 2026-12-27 要求，取代原本「安裝程式不改 PATH」。只改目前使用者的 PATH，不需要系統管理員；第一次安裝預設勾選。升級時已經在 PATH 就不顯示，否則顯示但不勾選，所以設定 App 的安靜升級（D58）不會改到使用者沒有選擇的 PATH。只加入與移除安裝資料夾這一項，其他內容原樣保留；讀不到原本的值就不寫入 |
| D60 | 從設定 App 開啟網頁並自動登入（已實作） | 使用者 2026-12-27 決定。不對 127.0.0.1 免登入：同一台電腦上的 agent 也是從 127.0.0.1 連線，免登入等於不用 API key 就能看到全部索引，白名單與 masked 都失效。改由設定 App「服務」頁或右下角圖示右鍵選單的「開啟網頁」建立一次性連結（`/ui/open?t=`）：隨機 token、只能用一次、60 秒內有效，資料庫只存 SHA-256（`web_sessions.ticket`，migration 0020），用過就換成 session cookie 與頁面的 key。登入的是內建帳號 `local`：可看全部 target、真實名稱（target 的 `min_display` 照常生效）、沒有密碼所以不能從登入頁登入，可用 CLI `fileatlas user disable local` 關閉。連結不回傳給前端、不寫進 audit；開啟與登入都寫 audit（`app.web.open`、`web.open`）。REST、MCP、`/ui` 不能建立連結。開啟前服務要以資料庫中的票證與連線到達的位址、埠算出回應，不符就不開啟（避免把連結交給佔用同一個埠的其他程式） |
| D61 | agent 替使用者完成安裝與連線（已實作） | 使用者 2026-12-30 決定。使用者在對話中同意免責說明全文、指定資料夾並同意建立 key 後，agent 可以用安靜模式安裝、寫入資料夾設定、掃描並連線。`fileatlas apikey connect <agent> --targets …` 建立 key 並直接寫進 agent 的 MCP 設定（`connect.py`）：權限固定 observe、必須指定 target、不能觸發掃描；key 不顯示、不寫進紀錄，寫入失敗就刪掉，已有同名設定時拒絕；埠上有程式而無法確認是自己的服務時不建立 key。支援 Codex（接在 `config.toml` 檔尾）與 Claude Code（呼叫 `claude mcp add`；只限 Windows，因為 key 會出現在指令參數，Linux、macOS 的其他帳號看得到）。**代價**：能執行指令的 agent 仍讀得到自己的設定檔，因此 key 只給最低權限；放寬權限與核准 Plan 仍由使用者在設定 App 或 CLI 執行。連線後由 agent 自己把 skill 複製到它的 skills 資料夾（使用者 2026-12-31 決定，不由安裝程式或 `connect` 加入）；skill 只是引導，不是存取控制 |
| D62 | 查詢結果附上資料時間與過期警告（已實作） | 使用者 2026-12-31 決定。所有查詢結果的第一個欄位是 `index`：`as_of` 是最近一次走完的掃描**開始**的時間，有狀況時加上 `codes`（給程式）與 `warning`（給 agent 的一段文字）；沒有狀況只有時間。過期與否看該 target 自己的 `cron`：從掃描結束起算的下一次排程已過 1 小時還沒更新，才算錯過，所以每週掃描的資料夾放三天不會警告。代碼：`never_scanned`、`first_scan_running`、`scan_failed`、`overdue`、`deletions_pending`（suspicious 未處理）、`scan_running`、`path_unread`（查詢的資料夾或上層在該次掃描讀不到）、`content_pending`（結果會用到還沒讀內容的檔案，D63）。`not_found` 也附上同一段警告，否則 agent 會把「還沒掃到」當成「沒有這個檔案」；不存在與沒有權限的 target 不附，兩者仍無法分辨（D39）。判斷只讀資料庫、不碰檔案系統，**查詢永遠不會觸發掃描**。內容只有時間、代碼與固定文字，masked 與 clear 相同；`path_unread`、`content_pending` 只看該 key 看得到的範圍。`/ui` 與計畫確認視窗依 `codes` 以介面語言顯示。沒有警告只代表掃描照預定進行，掃描之後的變更仍然看不到。實作在 `services/freshness.py` |
| D63 | 只列清單的掃描、錯過時補掃、閒置才讀內容（已實作；完成 [兩階段掃描草案](two-stage-scan-design.md) 的一部分） | 使用者 2026-12-31 決定：FileAtlas 會裝在個人電腦，白天掃描不能影響使用，而掃描的時間主要花在讀檔案內容。① 新增掃描模式 `list`：走完整棵樹更新名稱、大小、時間與結構，不讀檔案內容；新增與變更的檔案清掉舊的 hash、特徵與內文，標成待讀（`entries.extract_sig = "pending"`；migration 0025 加上只含待讀檔案的索引，查詢與 worker 才能很快知道還有沒有）。② `trigger_scan` 加上 `mode`：`list`（**新的預設值**）、`incremental`、`full`，由 agent 依需求選；`full=true` 照舊可用。③ 常駐服務啟動或從睡眠醒來 10 分鐘後，若錯過了排程就補掃一次（trigger `catchup`、模式 `list`）；同一次排程只補一次，失敗也等下一次；從來沒掃完過的 target 不自動開始。④ 待讀的內容由 worker 分批補讀（`surveyor/content.py`）：電腦閒置時全速；有人在用時不讀，但待讀超過 24 小時就限速讀；**無法判斷有沒有人在用時限速讀**。「閒置」的判斷（`platform/activity.py`，只讀狀態）：Linux 桌面用 systemd-logind；Windows 是登入的使用者 5 分鐘沒有操作，而且沒有程式要求螢幕保持開啟（播放影片、會議），切換到別的使用者或遠端桌面中斷時無法判斷；螢幕被要求保持開啟、但 30 分鐘沒有操作時也當成無法判斷，所以限速讀（使用者 2027-01-01 決定：可能在看影片，也可能只是某個程式忘了放開，不該等到 24 小時）。使用電池時都不算閒置；macOS 與沒有桌面的主機一律當成無法判斷。補讀前會以目前的設定再確認一次：已排除、已列為敏感檔、變成只在雲端的檔案不讀，留給下一次掃描處理；根目錄的實際位置改變時暫停補讀。限速是所有執行緒合計每秒 5 MiB（`BUSY_BYTES_PER_S`）。⑤ agent 觸發與補掃的增量掃描同樣限速；排程、設定 App 的「立即掃描」與 CLI 不受影響，全量掃描也不限速。⑥ systemd 使用者服務設 `Nice=10`；Windows 的排程工作原本就以低於一般程式的優先順序執行。⑦ 清單掃描的排除與敏感檔規則改成一次比對所有名稱樣式：Windows 上 2 萬個沒有變動的項目約快一成（交錯量測 8 次的中位數，5.6 秒降到 5.0 秒）。列舉時附帶的大小與時間可能是舊的（例如硬連結），所以仍逐一查詢。臨時模式（D37）不補掃也不補讀 |
| D64 | 核准時取消部分步驟（已實作） | 使用者 2027-01-01 決定：以前只能整份同意或拒絕。確認視窗的每一步前面有勾選框，預設全選；CLI 用 `plan approve <id> --skip <序號>`（可重複指定）。REST、MCP、`/ui` 都沒有這項功能，含永久移除的 Plan 仍不能在視窗核准（D42、D54），只能在 CLI 取消部分步驟。① **連帶取消**（`plan_admin.without`）：目的地在沒有建立的資料夾底下，或要用的名稱沒有由前面的搬移、改名騰出來的步驟，一起取消；畫面標示是因為哪一步，CLI 也會列出。`plan_admin.approve` 只接受已經包含連帶步驟的選擇，不自行多取消，使用者看到的就是會執行的。② 移入隔離區的數量、警告、與索引的差異與確認字串（`REMOVE`／`DELETE <數量>`）都由後端依勾選重新計算；還沒收到新的數量時不能按同意，核准時再比對一次。所以有檔案在提出後變動時，可以只取消那一步，不必整份重來。③ 取消的步驟在核准時標為 `cancelled`：從來沒有執行，Executor 的檢查、執行、復原與還原都不處理，也不影響 Plan 的狀態（其餘都完成就是 `succeeded`）；`get_plan` 的 `next_step` 會寫明取消了幾個、不要自行重新提出，避免 agent 以為全部完成。④ 全部取消不算核准，要按「拒絕」。audit_log 記下取消了哪幾步（`skip`）。⑤ **masked 的 Plan**：agent 看得到哪幾步被取消，所以目的地名稱有問題、或會取代既有檔案的步驟不能單獨取消（`plan_admin.locked_steps`），否則等於告訴它那個名稱存在；名稱有問題時只能整份拒絕。來源變動等和名稱無關的步驟仍可取消 |

## 3. 分層與部件職責

```
介面層    REST API │ MCP(stdio) │ MCP(HTTP) │ 唯讀網頁 │ CLI │ 設定 App   ← 薄轉接，不含業務邏輯
服務層    Auth → Masking → QueryService / PlanService / AdminService → ResponseShaper → AuditService
核心層    Scheduler → Surveyor(Runner→Walker→Rules→Reconciler→SafetyValve) → Extractor Pipeline   ← 唯讀
          Executor(Validator→Runner→Journal→Quarantine)                                       ← 唯一可寫
儲存層    SQLAlchemy 共用 models（SQLite │ PostgreSQL）＋ store/search.py 全文索引 FTS5／pg_trgm（M6c 向量索引 sqlite-vec／pgvector 規劃中，皆在同一個 DB 內）
橫切      Config │ Observability │ Platform 適配
```

### 3.1 介面層

| 部件 | 職責 | 不可做 |
|------|------|--------|
| REST API (FastAPI) | 把 HTTP 請求轉成 Service 呼叫；提供 `/healthz`、`/metrics` | 直接查 DB、含業務邏輯、提供核准端點 |
| MCP stdio | 給本機 Claude Desktop / Code 使用；key 讀環境變數 `FILEATLAS_API_KEY` | 繞過 Auth |
| MCP HTTP | 給遠端 agent 使用；key 以 `Authorization: Bearer` 傳入 | 同上 |
| 唯讀網頁（M8；M9 改 Vue 3） | `/ui`：靜態頁面（M9 起為 Vue 3 建置產物，D31；`/ui/assets/*` 檔名含 hash、長期快取）＋`/ui/api/*`（帳密登入、session cookie），轉給 AtlasService（interface=`web`） | 寫入任何東西、提出／核准 Plan、回傳檔案內容、接受 API key |
| CLI (typer) | 使用者與管理指令：`serve`、`api`、`mcp`、`scan`、`runs`（list / show / approve / reject）、`plan`（list / show / approve / reject / export / execute / undo / recover）、`oplog`、`quarantine`（list / restore / purge）、`history prune`、`audit list`、`apikey`（create / connect / edit / list / revoke）、`user`（網頁帳號）、`index rebuild`、`db migrate`、`targets`（sync / list）、`service`（install / uninstall / status，D36）、`app`（開啟設定 App，D43） | 查詢指令同樣要走 Service 層 |
| 本機設定 App（M15b，D43） | `fileatlas app`：切換服務與修改埠、管理掃描資料夾與立即掃描（D45）、管理 API key 與白名單、檢視 agent 紀錄、使用教學與 agent 連線設定、關於（版本與授權）；管理端點只綁 127.0.0.1、一次性 token 換 cookie，寫入都記 audit（interface=`app`） | 核准 Plan、purge、全量掃描、回傳檔案內容、開啟永久移除 |
| 計畫確認視窗（D54） | `fileatlas app --approvals`（由 `serve` 啟動）：列出待核准 Plan 的內容，核准或拒絕 | 核准永久移除、提出 Plan、直接改動檔案 |

### 3.2 服務層

| 部件 | 職責 |
|------|------|
| Auth | 驗證 API key（比對 hash、檢查是否停用或撤銷），建立 `AuthContext{key_id, caller, interface, allowed_targets, perms, display_mode, can_trigger_scan, web_user_id, scope}`（操作模式的名稱由 `perms` 推得）。每次請求都把 key 與 target 上限的權限**逐項取較嚴者**（`Perms.cap`，D38），並套用目錄白名單（`services/scope.py`，D39） |
| Masking | display=masked 時，在**出口**把真實名稱換成假名，在**入口**把假名解析回 entry id。假名 = `d_`/`f_` + base32(HMAC-SHA256(mask_secret, target_id:entry_id))[:8] + 原副檔名。同一個檔案的假名穩定，搬移後也不變。masked 模式下拒絕依檔名或路徑字串搜尋 |
| QueryService | 8 個查詢：`list_targets`、`get_tree`、`search_files`、`get_file_info`、`find_duplicates`、`get_changes`、`get_stats`、`get_scan_status`。只做唯讀查詢 |
| PlanService | 接收 agent 提交的 Plan：檢查格式、檢查模式是否允許該操作、檢查目標存在與衝突、把假名與樣板解析成真實路徑、記錄前置條件（預期的 size、mtime、hash）、決定狀態是 `pending_approval` 還是 `approved`。提供查詢 Plan 狀態的功能。目的地會被掃描略過（排除規則、隔離區名稱、`max_depth`），或搬移後會改變底下項目是否被排除時拒絕；樣板的寬度與精確度最多三位數；masked 的樣板在最後一個點之後不能有真名依位置的敏感檔規則也檢查；資料夾從 `max_depth` 上限搬到較淺的位置時拒絕（原本看不到的內容會變成可見） |
| AdminService | 手動觸發掃描（寫入 `queued` run）、核准或拒絕 Plan（**僅限 CLI 與計畫確認視窗呼叫**，D54）與 suspicious run（**僅限 CLI 呼叫**）、管理 API key 與隔離區 |
| ResponseShaper | cursor 分頁（`search_files`／`get_changes` 為 keyset，`find_duplicates` 為 offset；`search_files` 預設每頁 50 筆，上限 200）；`get_tree` 預設深度 2、每個目錄最多 30 個子項，超出部分折疊成 `+N more (size)`；回傳 `estimated_tokens`（JSON 中 ASCII 約 4 字元 1 token、非 ASCII 1 字元 1 token）與 `truncated`；整棵樹一次最多 2000 個節點，超過標 `truncated`；搜尋條件每項最長 255 字 |
| AuditService | 每次呼叫都寫入 `audit_log`：caller、interface、tool、params（masked 時記錄假名）、result_count、est_tokens、duration、status。拒絕的請求也要寫。參數有大小上限，超過的部分以「…」省略（計畫的完整內容在 `plan_ops`）；沒有有效 API key 的呼叫只記工具與 target。保留 `audit_days` 天（預設 365，0 代表永久），由 worker 每天清除（D40） |

### 3.3 核心層

| 部件 | 職責 |
|------|------|
| Scheduler / Job Dispatcher | APScheduler 3.x 依各 target 的 cron 建立 run；輪詢 `queued` run 與 `approved` Plan；有新工作時立即喚醒：worker 自己排入的掃描直接喚醒，PG 上其他行程排入掃描或核准 Plan 時送出 `NOTIFY fileatlas_work`，worker 以獨立連線 LISTEN（`store/notify.py`；斷線自動重連，漏掉的由輪詢補上）；同一個 target 同時只能有一個 run 或 Plan 在執行。常駐時補掃錯過的排程、分批補讀檔案內容（D63） |
| Surveyor：Runner | 管理一次 run 的生命週期：取得鎖、檢查根目錄、建立 `scan_run`、統計、收尾 |
| Surveyor：Walker | 逐目錄列舉（BFS）。POSIX 一律從根目錄逐層 openat（不跟隨連結），以目錄 fd 列舉與 stat，擷取特徵時同樣以上層資料夾的 fd 開檔（`platform/fs.py`）；Windows 以已確認的資料夾 handle 列舉（`platform/winfs.py`，一律支援長路徑），本機磁碟以 handle 回報的實際位置確認沒有經過連結，網路共享與虛擬磁碟逐層檢查並持有每一層；Executor 以完整路徑操作、不支援這類路徑，所以提出 Plan 時就拒絕（`services/plans.py`：來源、目的地、移入隔離區後的路徑；永久移除資料夾時含底下最長的路徑；上限 Linux 4096、macOS 1024 位元組）。負責深度限制與 symlink、junction 處理（跟隨時以 (device, inode) 防止迴圈） |
| Surveyor：Rules | 用 wcmatch 套用 include / exclude / 敏感規則；以 `st_file_attributes`、`st_flags` 判斷雲端佔位檔；永遠排除隔離區 |
| Surveyor：Reconciler | 和 DB 中同一目錄的子項比對，判定新增、修改、只改 metadata、未變或刪除候選；run 結束時執行移動配對。可以接受 scope（指定目錄）做局部掃描 |
| Surveyor：ContentReader | 補讀 `list` 掃描留下的待讀檔案（`surveyor/content.py`，D63）。每次 tick 最多約 20 秒，每批最多 64 個檔案、64 MiB，批次之間有新的掃描或 Plan 就先讓出；待讀狀態在資料庫，重新啟動後接著讀。讀檔時不占寫入鎖，寫入前重新確認那一筆的路徑、大小與時間都沒變；讀到時已經改過的檔案標 `needs_recheck`，等下次掃描。根目錄讀不到時保留待讀，10 分鐘後再試 |
| Surveyor：SafetyValve | 剔除 unknown 子樹下的刪除候選；超過門檻就把 run 標成 suspicious，不套用刪除 |
| Extractor Pipeline | Registry 依序執行 plugin（mime 最先、hash 其次，後續 plugin 以 mime / 副檔名判斷是否適用）；第三方 plugin 以 entry point 群組 `fileatlas.extractors` 註冊。BoundedReader 由 pipeline 唯讀開檔並限制每個 plugin 的讀取量，**plugin 不得自行開檔**；plugin 只能寫回白名單欄位（mime、hash_xx、hash_sha256、hash_partial），其餘存 features。輸出與錯誤訊息先轉成資料庫一定能存的內容，不能轉的只算該檔案的錯誤，不影響整次掃描。Windows 以 `CreateFileW` + `FILE_SHARE_DELETE` 開檔，掃描期間不妨礙使用者改名、刪除；Linux 盡量 `O_NOATIME`。檔案 I/O 在執行緒池，DB 寫入只在主執行緒 |
| Extractor：重新擷取判斷 | `entries.extract_sig` 存「所有 extractor 名稱:版本 + 擷取選項」的簽章。檔案新增 / 修改，或簽章與目前不同（新增 plugin、升版、改選項）時才重新擷取；沒變的檔案不重讀。不變式：`extract_sig` 為 NULL 或 `pending`（待讀，D63）時沒有 features、內文與 hash |
| Executor：Validator | 以**檔案系統實況**逐一重新檢查：索引中的來源仍在原路徑、磁碟上的來源存在且 kind / size / mtime（及 hash，D28）與 Plan 建立時相同、目的地不存在（**不覆寫**；帶 `replace` 的取代例外，見 D25）、來源與目的地（含隔離區）的上層資料夾解析 symlink / junction 後仍在 target 根目錄內、不是敏感檔、模式仍然允許。模式以「提交時的模式」與「目前 target 上限」中較嚴格者為準，所以核准後調低上限會讓 Plan 無法執行。上層資料夾不得有任何連結，指向 target 內也不行（`follow_symlinks` 掃描過且未變的除外），並固定到操作結束；目的地在索引中也必須是空的、不能是掃描會略過的位置，資料夾底下的項目是否被排除也不能因此改變；不能操作隔離目錄的上層與 FileAtlas 自己的檔案。搬移後以檢查時的狀態再確認目的地，不符就搬回；Windows 的操作相對於已開啟的上層資料夾。沒有 inode 可比、或搬移後 inode 會變的檔案系統改為比對內容 |
| Executor：Runner | 依序執行操作，遇到第一個失敗就停止；已完成的部分照常記錄。檔案系統寫入集中在 `executor/fsops.py`，這是整個專案中唯一會改動被管理目錄的模組 |
| Executor：Journal | 每個操作完成後立即 commit `plan_ops` 的狀態，行程中斷也知道做到哪裡；undo 依此逆序反向執行 |
| Executor：Quarantine | `remove` 時把檔案搬到 `<root>/<quarantine_dir>/<plan_id>/<原路徑>`（預設 `.fileatlasdelete`，D41；舊的 `.fileatlas-quarantine` 照舊可還原與 purge） 並寫入 `quarantine_items`；restore 搬回原路徑後重新掃描。purge 只由 CLI 觸發，且只允許刪除隔離區底下的路徑；從被管理的目錄到該項目之間有任何連結（symlink／junction）就拒絕，永久移除（D42）相同。POSIX 上隔離區各層必須屬於執行帳號且為 0700；檔案系統回報固定擁有者或不支援權限時（NAS 掛載）略過 |
| Executor → 索引 | 執行時**直接改寫索引**，不重新掃描：Executor 確切知道每個項目從哪裡到哪裡，所以 move / rename 沿用原 entry id、整棵子樹改寫路徑與深度，歷史記為 moved（`move_method=executor`、`plan_id`）；mkdir 新增 entry；remove 自索引移除並記為 quarantined。之後的定期掃描會發現任何不一致 |
| Executor：互斥 | 以條件更新把 Plan 由 approved 改為 executing 取得鎖；target 有掃描執行中時不開始。掃描開始前若發現有 Plan 在 executing，就記為 skipped |

Extractor plugin（MVP；基本 metadata 由 Walker 直接寫入 entries，不另設 plugin）：`mime`（puremagic，容器格式或低信心時改用副檔名）、`hash`（xxhash／hashlib）、`text`（charset-normalizer：編碼、行數、選用摘要）、`image`（Pillow：解析度、EXIF 拍攝時間）、`pdf`（pypdf：頁數、標題、作者）、`office`（zipfile 讀 docProps，舊格式用 olefile）。M6 新增（見 §9）：`content`（內文擷取，M6a）、LLM 摘要與標籤（M6b）、embedding（M6c）；後兩者不在掃描的執行緒池內執行，而是掃描後由 worker 另外排程。PDF 從開檔起每檔最多 30 秒 CPU，單一資料流解壓後最多 16 MiB、物件串流 4 MiB；處理超過 5 秒的 PDF 一次只處理一個。PDF（頁數、標題、作者與內文）在另一個程序解析（`extractors/pdf_process.py`，使用者 2027-01-01 決定）：檔案仍由主程序開啟、限速並計算讀取量，子程序收不到路徑與 `FILEATLAS_*` 環境變數，只能透過標準輸出入要求內容；記憶體上限 1 GiB（Windows 用 Job Object，Linux 用 `RLIMIT_AS`，macOS 沒有可用的限制），等它回應合計超過 120 秒就強制結束（電腦睡眠的時間不算）。同時最多 2 個，記憶體不足過的不再使用，閒置 30 秒或主程序結束時跟著結束；systemd 停止服務時送來的 SIGTERM 由子程序忽略，等主程序收尾。子程序當掉、逾時或記憶體不足，只記成該檔的擷取錯誤；無法啟動時寫警告、改在主程序解析，10 分鐘後再試。超過上限時記成該檔的擷取錯誤（`content` 標 `truncated`），檔案沒變就不再重試。

Extractor 的選用以內容為準：`mime` 由 magic bytes 判定（`source=magic`）時，`text`／`image`／`pdf`／`office` 只看 mime，不看副檔名（例如內容是 mp4 的 `.jpg` 不會跑 `image`）；內容判斷不出或信心不足時才退回副檔名。

### 3.4 儲存層

- 實作上沒有獨立的 Repository 類別：`store/models.py`（SQLAlchemy models）、`store/db.py`（連線與 migration）、`store/search.py`（全文索引）、`store/targets.py`（YAML 目標同步），查詢直接在服務層以 SQLAlchemy session 進行（見下方「不預先建立空殼抽象層」）。
- 核心 schema 禁止使用 PG 專屬型別：不用陣列（tags 用獨立的 `entry_tags` 表）、用 JSON 不用 JSONB 語法、不用分割資料表、不依賴 advisory lock。
- PG 專屬的優化只放在 PG adapter 與 PG 專用的 migration：GIN（pg_trgm，已實作）、LISTEN/NOTIFY（已實作）。`entry_history` 依月分割評估後不做：保留天數依 target 各自設定，分區無法整個丟棄，仍要逐筆刪除；D10 的分批刪除已有 `(target_id, changed_at)` 索引，分割只會增加遷移與維護成本。
- SQLite：WAL 模式，WAL 檔寫回資料庫後縮到 64 MiB 以內。每個連線的快取上限 64 MiB（預設的 2 MiB 裝不下大型索引，10 萬個檔案的統計慢 4～8 倍），用完放回連線池時就釋放，常駐行程不會一直占用。檔名與內文搜尋用 FTS5（trigram）全文索引（D21）。
- 全文索引（SQLite 的 `entry_fts` 虛擬表與觸發器、PG 的 `pg_trgm` GIN 索引）不寫在 migration 裡，而是由 `store/search.py` 的 `ensure_search_index()` 在每次 `db migrate` 結束時建立或補齊（冪等）：SQLite 的 batch migration 會重建資料表並丟掉觸發器。建不起來時（SQLite 沒有 FTS5 trigram、PG 沒有建立擴充的權限）搜尋退回 `LIKE`，結果相同只是比較慢。預設路徑為 `platformdirs.user_data_dir("fileatlas")/fileatlas.db`。
- 互斥（M1 實作）：以 `scan_runs.status='running'` 判斷同一 target 是否有 run 在執行。run 記下執行它的行程（`holder`）與心跳（`heartbeat_at`，每 30 秒；migration 0018）：行程在同一台電腦、同一個 PID 命名空間且已不存在時立即視為中斷（PID 與自己相同但行程代號不同，也就是重新啟動的同一個容器裡前一個 PID 1，同樣視為已結束），其他情況（別台電腦、重建的容器）心跳停止 2 分鐘後視為中斷，改標 failed 以釋放（`surveyor/lease.py`；worker 每次 tick、排入掃描、開始掃描、執行 Plan 前都會檢查）。中斷的掃描不會自動重跑，由下一次排程或觸發補上。掃描每次 commit 前先確認 run 仍是自己的，被放行給別人後（例如電腦睡眠很久）就停止、不再寫入；run 的計數也在這時一次寫入，掃描交易只在 commit 前短暫鎖住 `scan_runs` 那一列，所以 PostgreSQL 上心跳在一批（`batch_dirs` 個資料夾）掃到一半時照常寫入，worker 的中斷檢查等那一列的鎖最多 3 秒就跳過、下次再判斷，不會卡住 tick。升級前留下、沒有心跳的 run 仍以開始後 24 小時判斷。同一個資料庫只能有一個 worker，由 `worker_lease` 租約保證：worker 啟動時以條件更新取得租約（另一個 worker 的心跳在 2 分鐘內就拒絕啟動），執行中每 30 秒續約，正常停止時釋放；持有者在同一台電腦、同一個 PID 命名空間且行程已不存在時（Windows 以 `schtasks /End` 停止常駐、行程當掉、`docker kill` 後重新啟動同一個容器）不必等 2 分鐘就接手，別台電腦、重建的容器或舊版格式的持有者照舊等心跳逾時，其中心跳已超過 1 分鐘（錯過兩次續約）的租約由新 worker 等到逾時後接手、不結束，免得 Docker／systemd 一直重新啟動。持有者代號為「主機名稱:PID:行程代號.隨機碼.啟動時間:PID 命名空間」（啟動時間只在 Linux，取自 `/proc/<pid>/stat`）；命名空間編號是 inode，舊命名空間結束後會被重用，PID 也會在重新開機或容器重啟後被別的行程用掉，所以相同編號只代表 PID 可以比較：PID 與自己相同時看行程代號，其他 PID 在 Linux 上比對啟動時間，不同就是已結束；租約被接手（例如本行程停頓過久）的 worker 停止處理佇列。SQLite 與 PG 行為相同，不依賴 advisory lock。
- M1 起兩個後端共用同一份 SQLAlchemy 實作（`store/models.py` 只用共通型別）；需要 PG 專屬優化時才拆出 adapter，不預先建立空殼抽象層。
- Alembic：SQLite 使用 batch mode；兩個後端共用同一條 migration 線；表格的方言差異在 migration 內分支處理，全文索引則由 `ensure_search_index()` 處理（見上）。

### 3.5 橫切關注點

| 部件 | 職責 |
|------|------|
| Config | pydantic-settings：預設值 < YAML < 環境變數（`FILEATLAS_*`）。DB 密碼、`FILEATLAS_MASK_SECRET` 等機密只能放環境變數（mask_secret 未設定時自動產生並存到使用者資料目錄） |
| Observability | 每個服務都提供 `/healthz` 與 `/metrics`（prometheus-client：掃描耗時、檔案數、錯誤數、各 run 與 Plan 狀態數）；日誌寫到 stderr，`log.format` 選純文字（預設）或 JSON（一行一筆、固定 UTF-8；uvicorn 與 FastMCP 的日誌也改成同一格式；log 的 `extra`（如 target、run_id、plan_id）成為獨立欄位，access log 拆出 client、method、path、status），`log.level` 預設 INFO。只用標準庫 `logging`（`fileatlas/logs.py`）。`/metrics` 只有帶著不受 target 與白名單限制的 API key 時才列出各 target 的統計 |
| Platform 適配 | Walker 實作、雲端佔位檔偵測、長路徑、大小寫是否敏感（依 target，預設自動偵測）、檔名 Unicode 一律正規化成 NFC 存放（原始位元組另存）、跨平台的安全 rename / move（同磁碟用 rename，跨磁碟一律拒絕） |

## 4. 資料表（核心 schema）

| 表 | 用途 | 重點欄位 |
|----|------|----------|
| `scan_targets` | YAML 同步進 DB 的掃描目標 | name, root_path, cron, config(JSON), case_sensitive, case_source（M10：target／profile／detected／platform）, inode_stable, max_mode, min_display, auto_approve_organize, enabled |
| `scan_runs` | 每次掃描 | target_id, trigger(cron/manual/executor/agent/catchup), mode(list/incremental/full), scope, status(queued/deferred/running/succeeded/failed/suspicious/skipped), 時間、各類計數, fs_type／fs_network（掃描時的檔案系統，D35）, holder／heartbeat_at（執行的行程與心跳，用來判斷是否中斷） |
| `scan_pending_deletions` | 被安全閥擋下、等待 `runs approve` 的刪除候選（只存最上層項目） | run_id, entry_id, rel_path |
| `scan_errors` | 單檔或單目錄錯誤 | run_id, rel_path, error_type(permission/encoding/vanished/io/network/too_long/extractor/content_changed), message。只保留最近幾次有錯誤的 run，每次最多 10,000 筆（`errors` 仍是實際總數） |
| `entries` | 目前狀態 | target_id, parent_id, kind, rel_path(`/` 分隔、NFC), name, name_raw, ext, depth, size, mtime_ns, ctime_ns, birthtime, inode, device, owner(NULL on Win), mode, win_attrs, mime, hash_xx, hash_sha256, hash_partial, hash_chunk, is_sensitive, is_placeholder, needs_recheck, extract_sig（擷取簽章；`pending`＝待讀，D63）, subtree_size/files/dirs；PG 的路徑唯一性用 `(target_id, sha256(rel_path))`，另有 `rel_path` 的 hash 索引（btree 有列長度上限） |
| `entry_tags` | 標籤：規則產生（M6a）、LLM 產生（M6b） | entry_id, tag, source（`type`：依副檔名或 mime，masked 可回傳；`path`：依路徑，masked 不回傳；`llm`） |
| `entry_text` | 內文純文字（D22），只供索引與 LLM 使用，任何 API／MCP 都不回傳 | entry_id, text, chars, truncated, extracted_at |
| `entry_vectors` | embedding（D24）——**M6c 建立**；SQLite 為 vec0 虛擬表，PG 為 `vector` 欄位 | entry_id, chunk, model, embedding |
| `entry_history` | 變動歷史 | entry_id, run_id, plan_id, change_type(added/modified/deleted/moved/meta_changed/quarantined), old/new path、size、mtime、hash, move_method(inode/hash/parent/executor), via_parent_move；依 target 的 `history_days` 清除（D10） |
| `features` | extractor 產出 | entry_id, extractor, extractor_version, data(JSON), error |
| `plans` | 變更計畫 | target_id, api_key_id, caller, mode_at_submit, rename_at_submit／remove_at_submit（D38）, display_at_submit, title, rationale, status(suggested/pending_approval/approved/rejected/executing/succeeded/failed/partially_done/undone), decided_at, decided_by, exported_at, executed_at, heartbeat_at, holder（執行中的行程，D26）, notes |
| `plan_ops` | 計畫中的操作 | plan_id, seq, op(mkdir/move/rename/remove), entry_id, kind, src_rel_path, src_name_raw（改名前的原始名稱，NFD 或非 UTF-8 時才有）, dst_rel_path, rename_template, expect_size, expect_mtime_ns, expect_hash（永久移除資料夾時為內容指紋，D42）, permanent（D42）, replace_entry_id, replace_size, replace_mtime_ns, replace_hash, status(pending/running/done/failed/skipped/undone/cancelled；cancelled 是核准時取消，D64), error, executed_at, undone_at，seal、replace_seal（搬動前記下的參考值，D26、D28） |
| `quarantine_items` | 隔離區 | target_id, plan_id, plan_op_id, entry_id, kind, original_rel_path, name_raw（原始名稱）, quarantine_rel_path, size, removed_at, expires_at（依 target 的 `quarantine_days`，預設 30 天）, restored_at, purged_at, hash, hash_partial, hash_chunk, reason(remove/replace/delete；delete＝永久移除，D42：刪除成功時 purged_at 已填，刪不掉時留待人工處理)，seal（移入時的完整內容紀錄，還原前比對，D28） |
| `api_keys` | API key | name, key_prefix, key_hash, allowed_targets(JSON；NULL 代表全部), scope(JSON 目錄白名單，D39), op_mode, can_rename, remove_level(none/safe/permanent，D38), display_mode, can_trigger_scan, disabled_at, revoked_at |
| `web_users` | 網頁帳號（M8） | name, password_hash(scrypt), allowed_targets(JSON；NULL 代表全部), display_mode, failed_logins, locked_until, last_login_at, disabled_at |
| `web_sessions` | 網頁登入 session | token_hash(SHA-256), user_id, created_at, last_seen_at, revoked_at, ticket（還沒用的一次性連結，D60） |
| `worker_lease` | 單一 worker 租約（只有一列） | holder（主機名:pid:行程代號.隨機碼.啟動時間:PID 命名空間）, started_at, heartbeat_at |
| `audit_log` | 稽核 | ts, api_key_id, caller, interface(rest/mcp-*/cli/web/app/executor), tool, params(JSON), result_count, est_tokens, duration_ms, status, error |

- 路徑一律存相對於 target 根目錄的相對路徑；時間一律存 UTC。
- 刪除檔案時，把該列從 `entries` 移除，刪除前的快照寫入 `entry_history`。移動時沿用原本的 `entries.id`。
- 假名不入庫，每次由 HMAC 即時計算。
- embedding 表在 M6c 才建（PG 用 pgvector，SQLite 用 sqlite-vec，D24）。

## 5. MCP tools

agent 看到的是 `fileatlas_query(action, params)` 與 `fileatlas_request(action, params)` 兩個工具（D47）；下表是 `action` 可用的動作，`propose_plan`、`trigger_scan` 用 `fileatlas_request`，其餘用 `fileatlas_query`。動作的參數定義在 `mcp/server.py` 的 `create_actions`。

| 動作 | 需要的模式 | 說明 |
|------|-----------|------|
| `list_targets` | 任何 | 列出這把 key 可存取的 target，以及生效的操作模式與顯示模式 |
| `get_tree` / `search_files` / `get_file_info` / `find_duplicates` / `get_changes` / `get_stats` / `get_scan_status` | 任何 | 查詢；masked 時回傳假名，並且不能依檔名字串搜尋 |
| `propose_plan` | 任何 | 提交 Plan（操作清單、標題、理由）。observe 模式下存成建議（suggested）；超出生效權限（D38）或白名單（D39）的操作整份拒絕 |
| `get_plan` | 任何 | 查詢 Plan 狀態與各操作的結果（只能看自己這把 key 提交的） |
| `list_plans` | 任何 | 列出自己提交過的 Plan |
| `trigger_scan` | `can_trigger_scan` | 把掃描放入佇列。`mode`：`list`（預設）只更新清單；`incremental` 另外讀新增與變更的檔案；`full` 重讀全部，依 `full_policy` 執行、延後或改做增量（D20、D63） |

M3 實作細節：
- 入口統一為 `AtlasService.invoke(tool, api_key, interface, **params)`：驗證 → 參數綁定檢查 → 執行 → 估 token → 寫 audit（拒絕的請求也寫）。REST、MCP 只做轉接。
- interface 值：`rest` / `mcp-stdio` / `mcp-http`，另有 CLI 人工操作的 `cli`、唯讀網頁的 `web`（M7、M8 新增）、Executor 每一步的 `executor`（M15a）與本機設定 App 的 `app`（M15b）。MCP 在有 HTTP request 時讀 `Authorization: Bearer`，否則（stdio）讀 `FILEATLAS_API_KEY`。
- API key 格式為 `fa_` 加 43 字元隨機值，DB 存前 11 字元（查找用）與 SHA-256。key 是高熵隨機值，所以不需要慢雜湊。
- 無權限的 target 與不存在的 target 一律回 NotFound，避免被用來探測有哪些 target。
- masked 額外規則：依名稱或路徑排序自動改成依 id，避免洩漏真實名稱的相對順序；`get_scan_status` 不回傳 notes 與錯誤訊息（可能含路徑）；特徵採白名單，未列出的第三方 extractor 整個不回傳；已刪除項目只回傳自己的假名。
- 假名密鑰：環境變數 `FILEATLAS_MASK_SECRET`，未設定時自動產生並存於使用者資料目錄的 `mask_secret`。換密鑰會讓所有假名改變。
- `search_files` 的 `tag` 依標籤篩選（masked 只能用 `type` 標籤）、`text` 依內文篩選（masked 不可用，結果不含內文片段）；`get_file_info` 回傳 `tags`（masked 只有 `type` 標籤）。
- 查詢結果的第一個欄位是 `index`（D62）；`list_targets` 是每個 target 各一份。`get_scan_status` 另有 `pending_content`（待讀的檔案數，只算白名單內）。
- `trigger_scan` 只把 run 放進佇列（`queued`），由 worker 的 Scheduler 接手；要立即掃描請用 CLI `fileatlas scan`。
- REST 端點：`GET /healthz`、`GET /targets`、`GET /targets/{t}/tree|files|file|duplicates|changes|stats|scan-status`、`POST /targets/{t}/scan`、`POST /targets/{t}/plans`、`GET /targets/{t}/plans`、`GET /targets/{t}/plans/{plan_id}`。

Plan 的操作格式與規則（M4 實作）：
- 操作：`{"op":"mkdir","dest_dir","name"}`、`{"op":"move","source"|"source_id","dest_dir"}`、`{"op":"rename","source"|"source_id","name"|"template"}`、`{"op":"remove","source"|"source_id"}`（加 `"permanent": true` 為永久移除，需要 `permanent` 權限，D42）。move／rename 可加 `"replace": true` 取代目的地的既有檔案（D25）。
- 路徑一律指「Plan 執行前」的狀態；只有 `dest_dir` 可以指向同一份 Plan 前面 `mkdir` 的資料夾。
- 同一個項目只能出現在一個操作中；同一份 Plan 不能同時操作某資料夾與它底下的項目（包括把它當目的地）。這樣腳本與 Executor 依序執行時，每一步的路徑都是確定的。
- 依序模擬命名空間：目的地已存在、或已被前面的操作佔用，就拒絕；被前面操作騰出的名稱可以重用（核准與匯出前的比對也依同樣的順序判斷；被移除的項目不算騰出，要用 `replace`）。target 不分大小寫時，比對也不分大小寫；只改大小寫的改名是允許的。
- 新名稱必須三平台都合法：不得含 `<>:"/\|?*` 與控制字元、不能是 `.`、`..`、Windows 保留名（CON、NUL、COM1 等），不能以 `.` 或空白結尾，UTF-8 長度不超過 255 bytes。
- rename：clear 模式可以直接給新名稱；masked 模式只能用樣板。樣板變數有 `{name}`（原檔名，不含副檔名）、`{ext}`（含點）、`{seq}`（同一份 Plan 內第幾個用樣板的改名，可寫 `{seq:03d}`）、`{mtime:%Y-%m-%d}`、`{exif_date:...}`、`{parent}`，由伺服器代入真實值。缺少資料（例如沒有 EXIF）時拒絕。masked 模式的回應與錯誤訊息中都不會出現樣板代入後的結果。格式中不能再放欄位（例如 `{seq:{name}}`）。
- masked 的 mkdir、rename（以及搬進同一份 Plan 新建的資料夾）：撞名、名稱沒有改變、代入真名後不合法，提出時一律不回報，不論有沒有猜中，回應都相同；否則 agent 可以用自訂名稱逐一猜出真名。這些問題改由 `plan show`／`plan approve`／`plan export` 告訴使用者，有問題就不能核准或匯出。masked 的 rename 不能帶 `replace`。
- 任何一個操作不合法，整份 Plan 都不會建立，錯誤訊息會指出是第幾個操作。
- 腳本匯出（`fileatlas plan export`，只限 suggested）：PowerShell 使用 .NET 的 File / Directory API；sh 使用 POSIX 指令（支援 GNU 與 BSD stat）。每一步都會先確認來源與目的地：檔案比對大小與 mtime（shell 無法計算 xxh3），資料夾只檢查存在；目的地已存在就停止。只改大小寫的改名以暫存名稱分兩步完成。路徑一律以單引號字串輸出並跳脫；agent 提供的標題與理由只出現在已移除換行的單行註解中。ps1 以 UTF-8 BOM 輸出，讓 Windows PowerShell 5.1 能正確讀取。`--root <路徑>` 以指定路徑取代 target 根目錄（例如在容器內匯出、到主機上執行）：必須是該腳本格式的絕對路徑（ps1 為含磁碟機或 UNC 的 Windows 路徑，sh 為 POSIX 路徑），腳本開頭會註明已取代。 路徑相對於腳本開頭的根目錄，一行一個，看不見的字元寫成代碼；上層資料夾有連結就停止（雲端虛擬檔案不算）；ps1 的根目錄加 `\\?\` 前綴，且必須是 Windows 路徑，名稱含 Windows 不允許的字元就拒絕匯出。匯出時以目前的規則與磁碟重新檢查敏感檔。匯出時另外執行與 Executor 相同的檢查：不能搬動隔離目錄或它的上層，資料夾底下的項目是否被排除也不能改變（看磁碟）。ps1 逐層持有上層資料夾的 handle，並以 handle 改名；sh 逐層進入資料夾後用相對名稱操作，Linux 以開啟的描述元固定目的資料夾。macOS 只能固定目的地，Git Bash 兩邊都不能固定，多人共用的資料夾請用 ps1。取代與只改大小寫的步驟，第二次搬移失敗時放回原位。
- 核准（計畫確認視窗或 `fileatlas plan approve`，只限 pending_approval）：先與目前索引比對前置條件，不一致就拒絕核准。

Plan 中的 `rename` 在 clear 模式下可以直接給新名稱；masked 模式下只能用樣板（細節見上）。

## 6. 工作流程

### 6.1 掃描流程（scan run）

1. Scheduler 依 `cron`（增量）或 `full_cron`（全量）觸發，或輪詢到 `queued` run（模式記在 `scan_runs.mode`，見 D20）。
2. 取得 target 鎖。如果已有 run 或 Plan 在執行，記錄為 `skipped` 後結束。
3. 檢查根目錄是否存在且非空，以及實際位置是否與啟用時相同（根目錄或上層的連結改指向別處時停止，停用再啟用該資料夾才接受新位置；Executor 也檢查）。失敗時 run 記為 `failed`，**不做任何刪除**。（因此空的資料夾無法作為 target 掃描，這是刻意的取捨。）
4. 建立 `scan_run`，狀態設為 `running`。
5. Walker 逐目錄執行 scandir（局部掃描時只走 scope 內的目錄）。列舉失敗時記錄 `scan_error`，並把該子樹標為 unknown，然後跳過。
6. Rules 判定 exclude、敏感檔、雲端佔位檔、深度、symlink 與隔離區。`follow_symlinks: true` 時，經由連結的資料夾等真正的資料夾都掃完才掃，指向已掃過的資料夾（含根目錄）就略過；敏感規則、排除規則與安全移除目錄也套用在連結指向的真正位置與它的每一層上層；include 只看連結本身的路徑。讀不到又符合排除規則的項目只記數量，不記名稱。
7. Reconciler 和 DB 中同一目錄的子項比對：
   - path 不存在於 DB：**新增**。
   - size 或 mtime_ns 不同，或 `needs_recheck` 為真：**修改**。
   - 只有 mode、owner、屬性（忽略 Windows ARCHIVE、PINNED 等易變位元）、敏感旗標、佔位旗標改變：**只改 metadata**，不重算 hash。
   - 資料夾只有 mtime 改變（子項增減造成）：只更新欄位，不記歷史。
   - 兩個原始名稱正規化成同一個 NFC 名稱：保留第一個，其餘記 `encoding` 錯誤。
   - 完全相同：**未變**，只記入 seen，不寫 DB。
   - DB 有但磁碟上沒有：**刪除候選**（先暫存）。
   - kind 改變：視為刪除加新增。
   - lstat 時檔案已消失：計入 vanished，不算錯誤。
   路徑超過 8192 位元組，或在沒有設定 `max_depth` 時超過 256 層，記為 `too_long` 錯誤並保留既有索引；正規化後同名的兩個項目，優先沿用索引中原本的那一個，另一個記為 `encoding` 錯誤。
8. 新增與修改的檔案送進 Extractor Pipeline（`list` 模式不送，改標成待讀，D63）（MIME → hash → 依類型的 plugin）。例外是**搬移預配對**：`inode_stable` 的 target 做增量掃描時，新出現的檔案若與索引中某個檔案的 (device, inode)、大小、mtime、副檔名都相同，就沿用它的 hash 與 features，不開檔（每個目錄一次查詢，用 `ix_entries_target_inode` 索引）；全量掃描時所有檔案都送進去，hash 改變但大小與 mtime 沒變的記為 modified。敏感檔與雲端檔只記 metadata。
9. 每 N 個目錄、或連續寫入超過 2 秒就 commit，並停 0.15 秒讓等寫入鎖的人先寫；一個資料夾也分段寫入（刪除留到最後）。列舉資料夾與讀檔之前都先 commit：SQLite 只有一把寫入鎖，讀檔時占著它會讓要寫 audit_log 的查詢逾時。內容有變、還沒重讀的檔案先清掉舊的 hash 與擷取結果，中斷後下次掃描會讀。由 worker 執行時，讀檔累計 30 分鐘後若有其他 target 或已核准的 Plan 在等，就不再讀，剩下的排入下一次掃描。
10. mtime 落在「掃描開始時間減時間精度」之後的檔案，標記 `needs_recheck`，下一輪強制重新擷取。mtime 比現在晚超過 1 小時的不算（否則每次都會重讀）。
11. 全部目錄走完、待擷取的檔案都處理完後，進行移動配對（`surveyor/moves.py`，純邏輯）。配對在安全閥之前執行，所以「大規模整理資料夾」不會被誤判成大量刪除：
    1. inode 配對（僅限 `inode_stable` 的 target，僅限檔案）：同一個 (device, inode)，**且內容證據一致**（hash 相同，或 size 與 mtime 都相同）。只看 inode 不夠，因為 ext4 等檔案系統會很快重用剛釋放的 inode。
    2. 內容配對：size 與 hash_xx 相同且一對一，判定為 moved。多個候選時只配「檔名在兩邊都唯一」的那組；仍無法唯一決定就不猜，維持新增加刪除。
    3. 目錄移動：新目錄底下已配對的檔案有 80% 以上指向同一個舊目錄，判定為目錄搬移。沒有 hash 又沒配到的檔案（敏感檔、雲端檔）不計入分母；待讀的檔案（D63）要計入，否則比例會被高估。
    4. 跟著父目錄：父目錄已配對，且舊父目錄下有同名、同 kind 的項目，一起判定為搬移（涵蓋空目錄、沒有 hash 的檔案、搬移同時被修改的檔案）。
    5. 配對成功時，新列併入舊列：沿用原本的 entry id 與 first_seen，features 一併轉移，本輪的 added 歷史改寫成 moved（記錄 move_method；父目錄同為搬移時標 `via_parent_move`）；內容也不同時，另記一筆 modified。
    6. 預配對（第 8 步）的檔案併入的正是來源那一列時，features 直接留在舊列上；沒有併入來源（硬連結，或以 hash 配到另一筆舊列）時，從來源複製 features 與內文。搬移同時被修改、改了副檔名、全量掃描、`inode_stable: false` 的 target，仍照常重新擷取。
    7. `list` 模式沒有 hash 可比：inode 認不出來時，只讀「大小和某個消失的檔案相同」的新檔案（合計最多 512 MiB），其餘照新增加刪除處理（D63）。
12. SafetyValve 先剔除 unknown 子樹下的刪除候選。刪除比例超過門檻時，run 標 `suspicious`，刪除暫存，等待 approve。暫存的項目若原本位在已搬走的資料夾裡，路徑改為跟著該資料夾（記一筆 moved、`via_parent_move`），維持「路徑＝父目錄的路徑＋名稱」；新位置已被別的項目佔用時直接移除。每次掃描開始時也先檢查並修復這個關係。
13. 套用刪除並寫入 `entry_history`。搬移與刪除依舊路徑由深到淺分段套用，每次 commit 都符合「路徑＝父目錄的路徑＋名稱」。中斷後，下次掃描把先前未收尾的 run 新增的項目一起配對，已套用的搬移一起計票。還有未讀的新檔案和消失的檔案大小相同時，刪除先保留（`scan_pending_deletions`），讀完再判斷。
14. 由下而上重算目錄的 subtree 彙總。
15. run 標為 `succeeded`，寫入統計與 metrics。

### 6.2 查詢流程（REST / MCP）

1. Agent 呼叫 MCP tool 或 REST endpoint。
2. Auth 驗證 key：無效、已停用或已撤銷時回 401；MCP 與 REST 的 POST 在讀取內容之前就驗證（停用中的 key 可以建立 MCP 連線，查詢時才說明已停用）。MCP 不保留連線狀態，服務重新啟動後 agent 不用重新連線。agent 呼叫合計使用 24 個執行緒、每把 key 最多 8 個。
3. 建立 AuthContext。target 不在允許清單內時回 404（與不存在的 target 相同，見 §5）。以 key 和 target 上限計算生效的操作模式與顯示模式。
4. masked 模式下，Masking 把輸入中的假名解析回 entry id；若使用檔名或路徑字串條件，回 400。
5. Service 以 SQLAlchemy session 唯讀查詢。
6. masked 模式下，Masking 把輸出的名稱換成假名，並移除標題、作者、摘要、路徑規則產生的標籤。
7. ResponseShaper 處理分頁、摘要化、截斷，並估算 token。
8. AuditService 寫入 `audit_log`（第 2～4 步的拒絕也要寫）。
9. 回傳結果，開頭是資料時間與過期警告（`index`，D62；not_found 的錯誤訊息也附上警告），並包含 `next_cursor`、`truncated`、`estimated_tokens`、生效的模式。

### 6.3 變更計畫流程（Plan）

1. Agent 呼叫 `propose_plan`，提交操作清單（以 entry id 或假名指定對象）、標題與理由。
2. PlanService 驗證：
   - 每個操作都必須在生效權限（D38）與目錄白名單（D39）的範圍內，否則整份拒絕。
   - 對象存在，且不是敏感檔、不是隔離區。
   - 目的地在 target 內，且不與既有檔案或同一份 Plan 內的其他操作衝突；目的地已有檔案時，只有帶 `replace` 且舊檔可被取代才允許（D25）。
   - 操作數不超過上限（預設 1000）；移除與取代合計不超過 `max_remove_per_plan`（D27）。
3. 把假名與樣板解析成真實路徑；以目前索引中的 size、mtime、hash 記錄為前置條件。
4. 依生效模式決定後續：
   - **observe**：狀態設為 `suggested`（建議）。使用者執行 `fileatlas plan export <id> --format ps1|sh` 產生腳本。腳本使用真實路徑，每一步都先檢查前置條件，不符合就停止。使用者自行檢查並執行，FileAtlas 不會代為執行。
   - **organize / full**：含 `remove` 或取代時一律 `pending_approval`；只有 mkdir、move、rename 時，若 target 設定 `auto_approve_organize=true` 就直接 `approved`，否則 `pending_approval`。masked 的 key 提出的 Plan 只要含 mkdir 或 rename，就一律 `pending_approval`：自動執行的成敗同樣會透露有沒有猜中。
5. 人工核准：Windows／macOS 由服務跳出計畫確認視窗（D54）；也可以用 CLI：`fileatlas plan watch` 在終端機逐份詢問，或 `fileatlas plan show <id>`（以真實路徑顯示、列出移入隔離區的數量與總大小，並與目前索引比對差異）→ `plan approve <id>` 或 `plan reject <id>`。兩種方式都可以取消部分步驟，只執行其餘的（D64）。移除量超過 `remove_confirm_files`／`remove_confirm_bytes` 時，必須輸入 `REMOVE <數量>` 才能核准，`--yes` 也不能略過（D27）。含永久移除時一律要輸入 `DELETE <數量>`（D42）。兩種情況都有時要一起輸入，例如 `DELETE 1 REMOVE 25`（2026-12-24）。都由 `plan_admin.approve` 本身檢查，不只靠 CLI。核准、拒絕等人工操作都寫入 `audit_log`（D29）。
6. Scheduler 輪詢到 `approved` 的 Plan 後，取得 target 鎖，交給 Executor。
7. Executor 逐一執行操作：把這一步標為 `running` 後 commit（心跳由背景執行緒更新，D26） → Validator 重新檢查前置條件（大小、修改時間，以及依 target hash 設定重算的 hash，D28）→ 執行 → Journal 記錄為 `done`。`remove` 是把檔案搬進隔離區並寫入 `quarantine_items`（含 hash）；取代是先把舊檔搬進隔離區（`reason=replace`）再搬入新檔，搬入失敗就把舊檔放回原位。永久移除是先搬進隔離區再立即刪除（D42）。遇到第一個失敗就停止，Plan 狀態設為 `partially_done` 或 `failed`。
8. 每一步完成時直接改寫索引：搬移沿用原 entry id 並記為 `move_method=executor`，移除記為 `quarantined`，最後重算目錄彙總。
9. Plan 狀態更新為 `succeeded`；agent 可以用 `get_plan` 查看結果。不想等 worker 時，可用 `fileatlas plan execute <id>` 立即執行。
10. 復原：`fileatlas plan undo <id>` 以逆序反向執行已完成的操作（move 與 rename 移回原處，remove 與被取代的舊檔從隔離區還原並重新掃描），一樣會先檢查前置條件；`--op <序號>` 只還原單一步。已用 `quarantine restore` 個別還原的項目視為已還原，已清除的標為 `skipped`，都不擋住其他步驟；target 停用時照樣還原，但不重新掃描。`fileatlas oplog` 依時間列出所有執行過的檔案操作（D29）。
    中斷復原：行程在某一步 `running` 時中斷，worker 啟動後每次輪詢、或 `fileatlas plan recover`，會處理心跳超過 10 分鐘的 `executing` Plan——依檔案系統判斷那一步是否完成並補記索引（取代只做到一半時把舊檔放回原位），其餘未執行的步驟標為 `skipped`，再重新掃描該 target（D26）。**mkdir 建立的資料夾不會被刪除**（undo 不刪除任何東西），標記為 skipped，由使用者自行處理。
11. 已知限制：
    - 不覆寫的 rename：POSIX 的 `os.rename` 會直接覆寫既有檔案，所以 Executor 在 Linux 用 `renameat2(RENAME_NOREPLACE)`、macOS 用 `renamex_np(RENAME_EXCL)`，Windows 的 rename 本身不會覆寫——目的地已存在時都是原子地失敗。檔案系統不支援時（部分 SMB／NFS），檔案改用 `link` + `unlink`；只有資料夾或不支援硬連結的檔案系統才退回「先檢查再 rename」，這時仍有極短的競態窗口（`executor/fsops.py`）。
    - 不支援跨磁碟 / 掛載點搬移（不會退回成「複製 + 刪除」）。
    - 隔離區內的路徑以 NFC 名稱建立；原始名稱為 NFD 或不是 UTF-8 的檔案，還原時改回原始名稱。0.1.3 以前移入或改名的沒有這份紀錄，還原後是 NFC 名稱。

### 6.4 手動觸發掃描

1. 透過 CLI `fileatlas scan <target>`、REST `POST /targets/{name}/scan`，或 MCP `trigger_scan`（需要 `can_trigger_scan`）。
2. 在 `scan_runs` 插入一筆 `queued`（REST／MCP 的 trigger 是 `agent`，設定 App 是 `manual`）並寫 audit；已有可涵蓋的排程就回傳那筆（full 涵蓋 incremental，incremental 涵蓋 list），排隊中較輕的直接升級；執行中的 `list` 不能升級，另外排一筆。全量時回應附上 `policy` 說明。
3. Scheduler 每次輪詢先處理全量請求的策略（D20）：符合就維持 `queued`；不在時段內改為 `deferred`；距上次全量太近則改做增量（若已有增量排隊，這筆標為 `skipped`）。
4. 接手 `queued` 的 run，進入 6.1 的第 2 步。CLI `fileatlas scan` 則是立即同步執行，不經佇列也不受策略限制。
5. 拆分部署時，API 與 worker 只透過 DB 佇列溝通，彼此不直接呼叫。

### 6.5 放行 suspicious run

1. `fileatlas runs show <id>`：列出被擋下的刪除候選摘要（數量與前 N 筆路徑）。
2. 人工確認：根目錄掛載正常，而且真的刪除了這些檔案。
3. `fileatlas runs approve <id>`：套用暫存的刪除並寫 history。`runs reject <id>` 則丟棄暫存的刪除。兩者完成後 run 狀態都改為 `succeeded`，處理結果寫在 notes。
4. 只能處理該 target 最新的一筆 run；之後已有新的 run 時，舊的刪除候選視為過時，拒絕處理。

### 6.6 隔離區管理（僅限人工）

1. `fileatlas quarantine list [--target t]`：列出隔離中的項目與到期日。
2. `fileatlas quarantine restore <id>`：還原到原路徑（原路徑已有檔案時中止），然後重新掃描該 target，讓它回到索引（會是新的 entry id）。
3. `fileatlas quarantine purge [--expired | <id>]`：真正刪除，無法復原；除了經核准的永久移除（D42），這是 FileAtlas 中唯一會真正刪除檔案的動作。沒有略過確認的選項，必須輸入要刪除的項目數；檔案刪除前重算 hash，與移入時不同（隔離區中的檔案被換過）就拒絕（D28）。資料夾比對底下所有項目的路徑、類型、大小與修改時間（`executor/paths.py` 的 `folder_digest`，移入時記下；不讀內容，略過系統自動產生的檔案），不同就拒絕；刪到一半失敗時，只把剩下的、原本就有的項目記為新的參考值。舊版移入的資料夾沒有這份紀錄，仍可 purge，但確認畫面會註明無法比對。連結只刪除連結本身。磁碟上已經沒有的項目（例如手動刪除）只把紀錄標為已清除。
4. 到期項目只會出現在日誌與 metrics 的提醒中，不會自動刪除。

### 6.7 API key 發行

1. `fileatlas apikey create --name <n> --targets a,b --mode observe|organize|full --display clear|masked [--rename|--no-rename] [--remove none|safe|permanent] [--scope <目錄,…>] [--can-trigger-scan]`；`--mode` 是預設組合，`--rename`／`--remove` 覆寫其中一項（D38）
2. 權限超過 target 的上限時，建立仍會成功，但要警告「實際會被降級」。生效權限一律在請求時與 target 上限逐項取較嚴者。
3. 產生隨機 key，明文只顯示這一次；DB 只存 prefix 與 hash。
4. `fileatlas apikey edit <name>` 修改模式、權限、顯示模式與白名單（明文不變；`--clear-scope` 取消白名單；target 清單與可否觸發掃描不能改），`fileatlas apikey list` 查看，`fileatlas apikey revoke <name>` 撤銷。
5. `fileatlas apikey rotate <name>` 重新產生明文：只換 prefix 與 hash，舊的立即失效，名稱、設定與提出過的 Plan 不變。`apikey disable`／`enable` 暫時停用與恢復（`disabled_at`）。撤銷不可逆，撤銷後不能重新產生或啟用。停用或撤銷只擋新的連線，使用者核准過的 Plan 照常執行（使用者 2026-12-25 同意）；沒有人核准過、排隊中的 Plan 退回待核准（D55）。
6. 本機設定 App（D43）也可以建立、修改、重新產生、停用、撤銷 key，並標示哪些資料夾的上限讓 key 的實際權限變低。agent 在 `list_targets` 也會看到 `limited_by` 說明。

### 6.7.1 網頁帳號（M8）

1. `fileatlas user add <name> [--targets a,b] [--display clear|masked]`，互動輸入兩次密碼（腳本可用 `--password-stdin`）；密碼至少 8 字元。
2. `user list` 查看狀態；`user passwd` 重設密碼、`user disable` 停用，兩者都會立即登出該帳號所有 session；`user enable`、`user unlock`（解除登入失敗造成的暫停）。
3. 帳號一律唯讀（observe）、不能觸發掃描；不分角色。這些 CLI 動作都寫入 `audit_log`（interface=`cli`），密碼不會出現在 audit。
4. 網頁登入、登出也寫 audit（`web.login`／`web.open`／`web.logout`，失敗也記）；登入失敗一律回同一個訊息，不透露帳號是否存在或是否被暫停。

### 6.8 啟動流程（`fileatlas serve`）

1. 載入設定（預設值 < YAML < 環境變數）並驗證。
2. 連接 DB，檢查 migration 版本。版本落後時提示執行 `fileatlas db migrate`，不自動升級。
3. 把 YAML 中的掃描目標同步進 `scan_targets`（新增或更新；YAML 已移除的目標設為 `enabled=false`，不刪除資料）。
4. 檢查 mask_secret；若不存在就產生一組並存檔。
5. 依 `--only`（預設 `worker,api,mcp`）啟動對應元件。含 worker 時先取得 `worker_lease` 租約，已有其他 worker 在執行就結束（exit 2）；持有者已錯過兩次續約（心跳超過 1 分鐘）時改為等租約逾時後接手。api / mcp 共用同一個埠：REST 在 `/`、唯讀網頁在 `/ui`（隨 api 提供）、MCP 在 `/mcp`，另有 `/healthz` 與 `/metrics`。只啟動 worker 時，`/metrics` 改在 `--metrics-port`（預設 9108）。
6. worker 依各 target 的 cron 把掃描放進佇列（只寫 DB）；錯過的排程在啟動或睡醒 10 分鐘後補掃一次（D63），並每 `--poll-seconds`（預設 10 秒）、或有新工作被喚醒時（見 §3.3 Scheduler）執行一次 tick：依序處理排隊中的掃描、已核准的 Plan，最後補讀檔案內容。所有實際工作都在同一個 tick 內依序執行。單一 target 出錯只記錄，不會讓 worker 停擺。target 正在掃描時，Plan 留到下次 tick。啟動後第一次 tick 與之後每 24 小時，依各 target 的 `history_days` 清除過期的變更歷史（D10），並依 `audit_days` 清除過期的 `audit_log`（D40）。

### 6.9 Metrics（Prometheus）

| metric | 說明 |
|--------|------|
| `fileatlas_target_files{target}` / `fileatlas_target_bytes{target}` | 索引中的檔案數與總大小 |
| `fileatlas_last_scan_timestamp_seconds{target}` / `fileatlas_last_scan_succeeded{target,status}` / `fileatlas_last_scan_errors{target}` | 最近一次掃描 |
| `fileatlas_plans{status}` | 各狀態的 Plan 數（可對 pending_approval 設告警） |
| `fileatlas_quarantine_items{state=active\|expired}` | 隔離區項目數（expired 表示可以考慮 purge） |
| `fileatlas_scan_duration_seconds{target}` | 掃描耗時（worker 行程） |
| `fileatlas_tool_calls_total{tool,interface,status}` | API / MCP 呼叫次數（web 行程） |
| `fileatlas_plan_executions_total{status}` | Executor 執行結果（worker 行程） |
| `fileatlas_history_pruned_total{target}` | 依保留天數清除的變更歷史筆數（worker 行程） |

狀態類的 metric 每次 scrape 時從 DB 讀取，所以拆分部署時每個行程的數字一致；事件類只在發生的行程累計。

### 6.10 部署（選用）

`deploy/` 提供 Dockerfile 與 docker-compose（PostgreSQL）。不支援 Docker Swarm。原則：
- worker 只能有 1 個 replica；web 不碰檔案系統，可以水平擴充。
- 被管理目錄預設唯讀掛載；只有 target 使用 organize / full 時，才把 **worker** 的掛載改為可寫。web 不掛載任何被管理目錄。
- 機密：放在 `deploy/.env`（不提交），由 compose 帶入環境變數。
- 已在 Linux（Docker 29）實測映像建置與 compose 啟動。

## 7. 專案目錄

```
FileAtlas/
├─ src/web/              # M9：Vue 3 前端原始碼（Vite + TypeScript；不進 wheel，建置輸出到 src/fileatlas/ui/static/）
├─ src/fileatlas/
│  ├─ config.py  cli.py  worker.py（Scheduler 與佇列輪詢）  web.py（serve 的 HTTP 入口）  metrics.py  logs.py
│  ├─ perms.py（權限，D38）  idle.py（臨時模式閒置結束，D37）
│  ├─ platform/          # fs（唯讀列目錄、metadata、唯讀開檔）、names（檔名正規化）、service（系統服務，D36）
│  ├─ surveyor/          # runner, reconcile, rules, moves, safety, queue, runs, tags, lease（worker 租約、掃描是否中斷）
│  ├─ extractors/        # base, registry, reader, pipeline, pdf_process（PDF 子程序）, plugins/（mime, hashing, text, image, pdf, office, content）
│  ├─ executor/          # runner, fsops（唯一可寫）, paths, quarantine, export(ps1/sh)
│  ├─ store/             # db, models, search（FTS5／pg_trgm）, targets, tree（內容指紋）, history, audit, notify, paths
│  ├─ services/          # atlas（AtlasService 單一入口）, auth, masking, scope（白名單）, plans, plan_admin, shaping, webauth, factory, errors
│  ├─ api/               # FastAPI
│  ├─ app/               # 本機設定 App（M15b，D43）：server, control, targets, launcher, tray + static/（Vite 建置產物）
│  ├─ ui/                # 唯讀網頁（M8／M9）：app.py + static/（Vite 建置產物：index.html、assets/）
│  └─ mcp/               # FastMCP
├─ migrations/           # Alembic
├─ config/               # fileatlas.example.yaml
├─ deploy/               # Dockerfile, docker-compose, pyinstaller/, inno/（Windows 安裝程式）
├─ src/tests/  src/scripts/  src/examples/（產生的範例資料）  src/sandbox/（不入版控）
├─ docs/
```

§3 的部件是概念劃分，與模組的對應：QueryService／AdminService 的查詢與觸發掃描在 `services/atlas.py`，PlanService 在 `services/plans.py`，人工核准在 `services/plan_admin.py`，ResponseShaper 在 `services/shaping.py`，AuditService 在 `AtlasService.invoke` 內；Executor 的 Validator／Runner／Journal 都在 `executor/runner.py`。

## 8. 里程碑

| 里程碑 | 範圍 |
|--------|------|
| M1 | 骨架、設定、核心 schema（SQLite + PG）、migration、Walker（Win / Posix）、基本 metadata、增量判斷、安全閥 |
| M2 | Extractor plugin 架構與 MVP 特徵、變更歷史、移動偵測 |
| M3 | Service 層、REST、MCP（stdio + HTTP）、Auth、Masking（masked 顯示）、Audit、ResponseShaper |
| M4 | Plan（observe）：`propose_plan`、驗證、樣板解析、CLI 核准流程、腳本匯出（ps1 / sh） |
| M5 | Executor（organize / full）：Validator、Journal、直接更新索引、undo、隔離區；Worker 與 `serve`、metrics、Docker compose（選用）、三平台整合測試 |
| M6a | 標籤（規則產生）、內文擷取、全文搜尋（FTS5／pg_trgm） |
| M6b | LLM 摘要與標籤（本機或 Claude API）——**暫緩**，最後再視情況進行 |
| M6c | Embedding 語意搜尋（sqlite-vec／pgvector）——**暫緩** |
| M7 | 安全強化：目的地取代、中斷復原、移除門檻、hash 驗證、purge 加強、操作紀錄與人工稽核、單步 undo（D25～D29） |
| M8 | 唯讀網頁瀏覽介面（D30）：帳密登入、瀏覽、搜尋、檔案詳情、重複檔、變更歷史、統計與掃描、Plan（唯讀） |
| M9 | 網頁前端改用 Vue 3 + Vite + TypeScript（D31）：功能與 M8 相同、後端 API 不變；建置產物 commit、CI 檢查產物與原始碼一致、瀏覽器 E2E 測試——**已實作** |
| M10 | 部署共通基礎（D33、D34）：`exec_root`、部署 profile、資料目錄與攜帶模式、預設排除、大小寫偵測、DB 位置檢查；CI 加入 macOS——**已實作** |
| M11 | ~~NAS 管理~~——**已取消**（2026-12-13）：改由使用者自行把 NAS 掛載到個人電腦（D32）；網路檔案系統穩健性併入 M12 |
| M12 | 共享儲存的穩健性與 Executor 安全（D35）：網路檔案系統偵測與穩健性、Samba 整合測試、`min_idle_minutes`、兩個掛載的一致性檢查、隔離區可見性、斷線中止後的復原——**已實作並合併（2026-12-15）**，實機驗收未完成（§12.4） |
| M13 | Windows 免安裝 exe（D36）：PyInstaller onedir、攜帶模式、工作排程器常駐（另含 Linux systemd --user）、CI 建置與冒煙測試——**已實作並合併（2026-12-15）**，實機驗收未完成（§12.5） |
| M14 | macOS 原生（D32、D36）：launchd 常駐、TCC 權限指南、PyInstaller onedir（Apple Silicon，tar.gz）——**已實作並合併（2026-12-15）**；D7 與 TCC 尚未實機驗證（§12.6） |
| M15 | Agent 權限與本機設定（D37～D43）——**M15a 已實作並合併（2026-12-15），手動驗收完成（2026-12-23）；M15b 已實作（2026-12-15），使用者檢查通過（2026-12-23），macOS 實機驗收未完成**。M15a：權限細分、目錄白名單、`.fileatlasdelete`、永久移除、agent 紀錄補齊與 `audit list`、臨時模式（CLI）。M15b：本機設定 App（依賴 M13／M14 打包） |
| M16 | Windows 安裝與移除（D44）：Inno Setup 單一使用者安裝程式、移除時清除排程工作與系統匣設定、資料詢問後才刪；免安裝 zip 保留——**已實作，待使用者檢查**（§14） |
| M17 | 在設定 App 管理掃描設定（D45）：新增／修改／停用資料夾、排程、權限上限與顯示模式，服務自動套用新設定、立即掃描——**已實作（2026-12-24），待使用者檢查**（§15） |
| Roadmap | 內嵌 PG 啟動器（pixeltable-pgserver）、事件驅動掃描（watchdog）、程式碼簽章與 Apple 公證 |

每完成一個里程碑都要停下來讓使用者檢查（M6 的三個子階段各自算一個里程碑）。M7、M8 已實作；M9 已實作（§11）；M10 已實作，M11 已取消，M12、M13、M14 已實作並合併（實機驗收未完成，§12）；M15a 已實作並合併、驗收完成，M15b 已實作並經使用者檢查（macOS 實機驗收未完成，§13）；M16 已實作（待檢查，§14）；M6b、M6c 暫緩。

## 9. M6 規劃

設計決策見 D21～D24。三個子階段依序進行，每段都能單獨使用。

### 9.1 共通規則

- **masked 模式**：不得依內文或語意搜尋（搜尋結果本身就會洩漏內容）；不回傳摘要；標籤只回傳、也只能搜尋 `type` 來源（依副檔名或 mime 產生，副檔名本來就保留），`path` 與 `llm` 來源不回傳（D17）。
- **敏感檔**：不擷取內文、不送 LLM、不建 embedding，也不能被內文搜尋命中；變成敏感檔時一併清除既有內文。
- **雲端佔位檔**：不讀取內容；檔案仍在本機時擷取的內文與其他特徵一樣保留（D7）；大小或時間改變後，舊的 hash、特徵與內文一併清除，下載回本機後的掃描再擷取。
- **不回傳內容**：`entry_text` 只供內部使用；全文與語意搜尋只回傳命中的項目與分數，不回傳片段。
- **費用與負載**：LLM 與 embedding 都在掃描後由 worker 排程，有每輪處理上限，只處理內容 hash 或設定改變的檔案；全量掃描（D20）不會讓它們重跑。
- **可觀測性**：metrics 加上 LLM／embedding 的呼叫數、失敗數、token 數；每次呼叫寫入 log，不寫內文。

### 9.2 M6a：標籤、內文擷取、全文搜尋（已實作）

- `entry_tags`：target 的 `tag_rules`，每條規則有 `tag` 與 `ext`／`mime`（可用 `*`）／`glob` 其中至少一項；欄位之間為「且」，同一欄位的多個值為「或」。含 `glob` 的規則產生 `path` 標籤，其餘產生 `type` 標籤。每次掃描、Executor 執行或 undo、`index rebuild` 之後重算（不動 `llm` 標籤），所以規則改變會在下一次掃描生效。
- `content` 擷取器 → `entry_text`：txt／md 等文字檔（沿用 charset-normalizer）、PDF（`pypdf.extract_text`）、OOXML（解析 document／sheet／slide 的 XML）；舊版 OLE 格式不支援。PDF 內容過大的頁略過，並標 `truncated`。
- 全文索引：SQLite 為 FTS5 trigram 虛擬表（同時索引檔名），PG 為 `pg_trgm` GIN 索引；不寫在 migration 裡，由 `ensure_search_index()` 在每次 `db migrate` 後建立或補齊（§3.4）。
- `search_files` 新增參數：`tag`、`text`（內文，只限 clear 模式）；`name_contains` 改走索引。
- `get_file_info` 回傳標籤；CLI 新增 `fileatlas index rebuild [target]`：重算標籤並重建全文索引，不重讀檔案（要重新擷取內文用 `scan --full`）。
- 開關 `content_index` 會改變擷取簽章，下次掃描時全部檔案重新擷取（開啟時補上內文，關閉時清除）。
- 已知限制：charset-normalizer 可能把很短的 Big5 文字判成其他編碼，這時內文會是亂碼。

### 9.3 M6b：LLM 摘要與標籤

- 設定：全域 `llm.providers`（名稱 → 類型 `openai_compatible`／`anthropic`、`base_url`、`model`；key 走環境變數），target 的 `llm.provider`、`llm.allow_cloud`、`llm.max_files_per_run`。
- 新增 `fileatlas/llm/`：provider 介面、OpenAI 相容實作（httpx）、Claude 實作（`anthropic` SDK），都放在選用的 extra（`fileatlas[llm]`）。
- worker 在掃描成功後排入「LLM 工作」：輸入是 `entry_text` 的前段與檔名、mime，輸出是結構化 JSON（摘要、標籤），驗證長度與格式後才寫入。
- 結果：摘要存在 `features`（extractor=`llm`，記錄 provider、model、prompt 版本），標籤寫入 `entry_tags`（source=llm）。
- `get_file_info` 在 clear 模式回傳摘要，並標示「由檔案內容自動產生」；CLI 新增 `fileatlas llm run <target> [--limit N]`。

### 9.4 M6c：Embedding 語意搜尋

- 設定：target 的 `embedding.provider`、`model`、`dimensions`、`max_chunks`。
- `entry_vectors`：SQLite 用 `sqlite-vec`（`fileatlas[vec]`），PG 用 `pgvector`（需安裝 PG 擴充）。
- 新增 MCP tool／REST 端點 `semantic_search(target, query, limit)`：伺服器計算查詢向量，回傳項目與分數；masked 模式拒絕。
- 換模型或維度：清空該 target 的向量並重建；CLI `fileatlas embed rebuild <target>`。

### 9.5 待定事項

- Claude API 的預設模型（品質與費用的取捨）在 M6b 實作時決定。
- 掃描後的 LLM／embedding 工作要不要也開放 agent 觸發（比照 D20，只排程、由策略決定）。
- 本機 embedding 模型的建議值（例如多語模型），在 M6c 用實際檔案比較後決定。

## 10. M7／M8 規劃

設計決策見 D25～D30。目標是先把「不會誤刪、每一步都可逆」做紮實（M7），再提供給人看的唯讀瀏覽介面（M8）。

### 10.1 M7：安全強化（已實作）

- **目的地取代（D25）**：
  - Plan 操作格式新增 `replace`（預設 false）；target 設定新增 `replaceable`（規則清單，語法同 `tag_rules` 但不含 tag）與 `replace_identical`。只能以檔案取代檔案。
  - PlanService 在驗證時判斷：目的地已存在且沒有 `replace` → 拒絕（維持現狀）；有 `replace` 但既有檔案不可取代 → 拒絕；可取代 → 記錄被取代項目的 entry id 與前置條件（size、mtime、hash）。
  - Executor：先把被取代的檔案移入隔離區（`quarantine_items` 記錄 `plan_op_id`，原因為取代），再搬入新檔；任一步失敗就停止，已移入隔離區的舊檔留著讓 undo 還原。
  - 腳本匯出（observe）：取代步驟一樣先把舊檔搬進隔離區資料夾再搬入新檔。搬動舊檔之前先確認新檔沒有改變。
- **中斷復原（D26）**：`plan_ops.status` 新增 `running`；worker 每次 tick 自動復原心跳逾時的 Plan；CLI `fileatlas plan recover <id>`。
- **移除門檻（D27）**：target 設定 `max_remove_per_plan`、`remove_confirm_files`、`remove_confirm_bytes`；`plan show` 與 `plan approve` 顯示移除摘要。
- **hash 驗證與 purge（D28）**：`quarantine_items` 新增 `hash` 欄位；Executor 與 purge 前重算 hash；purge 移除 `--yes`，改為輸入項目數。
- **操作紀錄與稽核（D29）**：CLI 動作寫入 `audit_log`；新增 `fileatlas oplog [--target] [--plan] [--limit]`；`plan undo --op <seq>`。
- 測試重點：每種中斷點（每一步動檔案前後）都能正確復原；取代後 undo 能完整還原兩個檔案；hash 不符時不動任何檔案；purge 遇到被換掉的隔離檔案拒絕刪除。
- 實作細節：
  - migration 0008：`plan_ops` 新增 `replace_*`、`executed_at`、`undone_at`；`plans.heartbeat_at`；`quarantine_items` 新增 `hash`、`hash_partial`、`reason`。
  - 執行與 undo 取得鎖時都寫入心跳，worker 不會把進行中的 undo 誤判為中斷。
  - 核准門檻以 YAML（CLI 載入的設定）為準，不用 DB 中的設定副本。
  - hash 演算法抽成 `content_hash()`，掃描、Executor、purge 共用，確保結果一致。

### 10.2 M8：唯讀網頁瀏覽介面（已實作）

- 位置：`src/fileatlas/ui/`（`app.py` + `static/` 的 HTML／CSS／JS，不需建置、不載入外部資源），由 `serve` 掛在 `/ui`；只有 `--only` 包含 api 時提供。只有繁體中文介面，支援深色模式與手機寬度。
- 登入（D30）：帳號密碼，帳號由 CLI `fileatlas user` 管理（§6.7.1），不分角色。
  - 密碼：scrypt（Python 內建）；帳號不存在時也算一次 scrypt，讓回應時間一致。
  - 防暴力：同一個來源位址在 `web.lockout_minutes`（預設 15）分鐘內可失敗 `web.max_failed_logins`（預設 5）次，之後每隔 lockout／max 分鐘可再試一次（429，不計算雜湊、不寫 audit，開始限制時記一筆日誌）；登入成功不歸零。帳號在同一段時間失敗 4 倍次數才暫停。登入過的瀏覽器（`fa_browser` cookie）另外計次；這項檢查在次數限制之前，所以不論帳號是否存在都做同樣的查詢與計算。來源位址寫進 `web.login` 的 audit 參數。
  - session：隨機 token 放在 `fa_session` cookie（HttpOnly、SameSite=Strict、Path=/ui；HTTPS 時加 Secure，`web.secure_cookie: true` 可強制）；資料庫只存 SHA-256。閒置 `web.idle_minutes`（預設 30）分鐘或登入超過 `web.max_session_hours`（預設 12）小時就失效。
  - 登入／登出的 POST 必須帶 `X-FileAtlas: 1` 標頭（擋跨站請求）；其餘 API 都是 GET 且唯讀。
  - 回應一律帶 CSP（只允許同源）、`X-Frame-Options: DENY`、`nosniff`、`no-referrer`、`no-store`。
- service 層：`AtlasService.invoke(..., interface="web")` 以 session 驗證，只允許唯讀 tool（`WEB_TOOLS`）；提出 Plan、觸發掃描一律 403。網頁 session 不能當 API key 用，反之亦然。
- 頁面：瀏覽（每層最多 200 項，資料夾在前、依大小排序，其餘請用搜尋；可切換成容量圖，2026-12-30 加入，用同一個 `tree` 查詢，沒有新增端點）、搜尋（檔名、內文、副檔名、標籤、路徑、大小、日期、排序；分頁載入）、檔案詳情（基本資料、hash、特徵、標籤、近期變更）、重複檔、變更歷史、統計與掃描狀態、Plan 列表與內容。
- Plan：API key 只看得到自己提出的；網頁帳號看得到該 target 的全部（唯讀）。masked 帳號看不到標題與理由（別的 key 寫的內容可能含真實名稱），操作路徑一律是假名。
- masked 帳號：所有回傳都是假名，不能依檔名／內文搜尋、不能依名稱／路徑排序，只看得到依副檔名產生的標籤。
- 不提供任何寫入操作；隔離區與操作紀錄屬於管理功能，維持只在 CLI。
- migration 0009：`web_users`、`web_sessions`。
- 測試（`src/tests/integration/test_web_ui.py`，SQLite 與 PG 都跑）：靜態頁與安全標頭、未登入被拒、cookie 屬性、登入失敗訊息一致、暫停與解除、登出／閒置／逾時／改密碼／停用都會讓 session 失效、唯讀限制、憑證不能跨介面、target 限制、masked 不含真實名稱、Plan 可見範圍、CLI `user` 指令與 audit。

## 11. M9：網頁前端改用 Vue 3（已實作）

設計決策見 D31。只換前端的實作方式：頁面、功能、`/ui/api/*`、登入與 session、masking、audit、唯讀限制都與 M8 相同，不新增任何功能。

### 11.1 開工前要確認

- **`node_modules` 與 Nextcloud**：專案在 Nextcloud 同步目錄（和 `.venv` 不放專案內是同一個原因），`src/web/node_modules` 會被同步。建議在 Nextcloud 用戶端的「忽略的檔案」加入 `node_modules`；`.gitignore` 也會加入。若不接受，替代方案是 Yarn（PnP、全域快取），專案內不產生 `node_modules`。
- 版本：Node 用當時的 Active LTS；Vue、Vite、vue-router 用當時的穩定版，以 `package-lock.json` 鎖定，`package.json` 寫 `engines.node`。

### 11.2 目錄與建置

```
src/web/                      # 不進 wheel（hatch 只打包 src/fileatlas）
├─ package.json  package-lock.json  vite.config.ts  tsconfig*.json  eslint.config.js  index.html
└─ src/
   ├─ main.ts  App.vue  router.ts
   ├─ api/client.ts           # fetch 包裝：same-origin cookie；POST 帶 X-FileAtlas: 1；401 → 回登入頁
   ├─ api/types.ts            # /ui/api 回傳的型別
   ├─ composables/            # useSession（me、targets、目前 target）、usePaging 等
   ├─ views/                  # Login、Browse、File、Search、Dups、Changes、Stats、Plans、Plan
   ├─ components/             # TargetPicker、DataTable、Pager、Breadcrumb、Icon 等
   └─ styles/app.css          # 由 M8 的 app.css 移植（含深色模式、手機寬度）
```

- `vite.config.ts`：`base: './'`（相對路徑，放在反向代理的子路徑下也能用）、`build.outDir: '../fileatlas/ui/static'`、`emptyOutDir: true`、`assetsInlineLimit: 0`（不產生 `data:` 字型或腳本）、`modulePreload.polyfill: false`、不輸出 sourcemap。
- 輸出：`static/index.html`＋`static/assets/*.{js,css}`（檔名含 hash）。這些檔案 commit 進 git，`.gitattributes` 標為 `linguist-generated` 並固定 LF。
- npm scripts：`dev`（Vite dev server，`/ui/api` proxy 到本機 `fileatlas serve`）、`build`、`typecheck`（vue-tsc）、`lint`（ESLint＋eslint-plugin-vue）、`test`（Vitest）。
- 開發流程：`fileatlas serve` 跑後端，`npm run dev` 跑前端；改完執行 `npm run build`，原始碼與產物在同一個 commit。

### 11.3 前端規則

- 路由：vue-router 的 hash 模式，網址沿用 M8（`#/browse?path=`、`#/file?id=`、`#/search?...`、`#/dups`、`#/changes?days=`、`#/stats`、`#/plans?status=`、`#/plan?id=`），舊書籤仍可用；伺服器只需提供 `/ui/` 一個頁面。
- 狀態：用 composable（`reactive`／`ref`）保存 me、targets、目前 target，不加 Pinia。
- 安全：ESLint 把 `vue/no-v-html` 設為 error；不用 `innerHTML`、`eval`、`new Function`；不使用 Vue 的執行期模板編譯（只用 runtime build，SFC 預先編譯），所以 CSP 不需 `unsafe-eval`。
- API client 只提供 GET 與 login／logout 兩個 POST；寫入限制仍由後端（`WEB_TOOLS`）保證。
- masked 帳號：前端不做任何「還原名稱」的處理，直接顯示後端給的假名；依 `me.display_mode` 隱藏不可用的搜尋與排序選項（後端仍會拒絕）。
- 介面文字不寫在程式裡，見 §15.9（D49）。

### 11.4 後端調整（`src/fileatlas/ui/app.py`）

- `/ui/` 回傳 `static/index.html`；把 `StaticFiles` 掛在 `/ui/assets`（取代 `/ui/static`）。
- 快取：`/ui/assets/*` 檔名含 hash，回 `Cache-Control: public, max-age=31536000, immutable`；`index.html` 與 `/ui/api/*` 維持 `no-store`。
- CSP 與其他安全標頭維持 M8 的設定；`/ui/api/*`、登入、session 不改。
- 移除 M8 的 `static/app.js`、`static/app.css`（由建置產物取代）。

### 11.5 CI 與測試

> **2026-12-15 起 GitHub Actions 已停用**（使用者決定；`CI` 與 `Release` workflow 以 `gh workflow disable` 停用，`.github/workflows/` 的檔案保留，`gh workflow enable` 可恢復）。之後直接 push 到 `main`、不開 PR；本節與其他章節描述的 CI job 目前都不會自動執行，改為 push 前在本機跑測試（改了前端另外 `npm run build` 並確認產物已 commit）。

- CI 新增 `web` job（ubuntu）：`npm ci` → `lint` → `typecheck` → `test` → `build` → `git diff --exit-code src/fileatlas/ui/static`（產物必須與原始碼一致）。Python 的 job 不需要 Node，維持不變。
- `src/tests/integration/test_web_ui.py`：改為檢查 `index.html` 引用的 `assets/*` 都能取得、安全標頭與快取標頭正確、產物中沒有外部網址；其餘既有測試（登入、session、唯讀、masked、target 限制、audit）照舊。
- Vitest：格式化工具（大小、時間）、API client（401 處理、POST 帶 `X-FileAtlas`）。
- 瀏覽器 E2E（新增 `src/tests/e2e/`，Playwright＋Chromium，dev 相依，CI 在 Linux 執行；pytest marker `e2e`，未安裝瀏覽器時略過）：
  - 登入、瀏覽、搜尋、檔案詳情、重複檔、變更歷史、統計、Plan 各頁可正常顯示
  - 整個操作過程沒有任何 CSP 違規與 console error
  - masked 帳號的 DOM 中不出現任何真實檔名或路徑
  - 頁面上沒有任何寫入操作的按鈕或表單（登入、登出除外）
- 手動驗收：Windows、Linux 各以 `uv run fileatlas serve` 原生執行（不裝 Node）打開 `/ui`；深色模式、手機寬度。

### 11.6 文件

- README：開發約定加入前端開發方式（Node 只在改前端時需要）；目前階段與里程碑清單。
- CLAUDE.md：技術棧加入 Vue 3／Vite；說明 `src/web/` 的用途與 `node_modules` 的處理方式。
- `docs/architecture.html`、`architecture.drawio`（及 `docs/images/architecture.svg`）同步。

### 11.7 完成條件

- 所有 M8 頁面在 Vue 版功能相同，舊網址可用。
- 不裝 Node 也能安裝、執行、打包 wheel 與建置 Docker 映像。
- CSP 未放寬；E2E 無 CSP 違規；masked 檢查通過。
- CI：Python（Windows、Linux、PG）與 `web` job 全部通過。

### 11.8 實作紀錄（2026-10-24）

- 版本：Node 22 LTS（`.nvmrc`、`engines.node >=22.12`）；vue 3.5、vue-router 5（hash 模式）、Vite 8、TypeScript 5.9（vue-tsc 3）、Vitest 5、ESLint 10＋eslint-plugin-vue，全部以 `package-lock.json` 精確鎖定。
- `node_modules`：採 §11.1 的建議（`.gitignore` 排除；Nextcloud 用戶端需另外忽略），沒有改用 Yarn PnP。
- 介面重新設計（功能不變）：左側選單＋頂列的版型保留；側邊欄內含 target 切換卡（檔案數、容量、最近一次掃描狀態），手機寬度改為抽屜選單、表格轉成卡片列。設計 token（色彩、字級、圓角、陰影）集中在 `src/web/src/styles/app.css`，淺色／深色依系統設定；只用系統字型。狀態一律「文字＋色調」並列，不只靠顏色區分。
- 元件：`AppShell`、`TargetPicker`、`DataTable`（欄位＋scoped slot，手機轉卡片）、`Pager`（cursor 式「載入更多」）、`Breadcrumb`、`EntryLink`、`StatusChip`、`EmptyState`／`LoadingBlock`（骨架畫面）／`ErrorState`（可重試）、`CommandBox`（可複製的 CLI 指令，只用剪貼簿、不送出請求）、`Icon`（線條圖示寫在程式內）。狀態詞彙集中在 `utils/labels.ts`，並補上 M8 未翻譯的掃描狀態與觸發來源。
- Plan 內容頁依狀態列出對應的 CLI 指令（`plan export`／`approve`／`reject`／`undo`）供複製；remove 操作以警示色與圖示區分，並顯示「會移入隔離區」提示。
- 後端：`/ui/` 回傳 `static/index.html`；`StaticFiles` 掛在 `/ui/assets`（成功回應帶 `Cache-Control: public, max-age=31536000, immutable`，其餘維持 `no-store`）；移除 M8 的 `/ui/static` 與 `app.js`／`app.css`。CSP 等安全標頭不變。
- 建置產物可重現（同樣的原始碼重建 hash 相同），CI 的 `web` job 以 `git diff --exit-code` 比對。
- dev server 掛在 `/ui/`（與正式環境的 cookie Path 一致），`/ui/api` 轉給 `FILEATLAS_DEV_BACKEND`（預設 `http://127.0.0.1:8765`）。
- 介面設計準則另存於 `docs/ui-guidelines.md`（優先順序、硬性限制對設計的意義、token、元件、狀態詞彙、文案、masked、響應式、無障礙、檢查清單），之後修改 `/ui` 以該檔為依據。
- 測試：`test_web_ui.py` 改為檢查 `index.html` 引用的 assets、快取標頭、無 inline script、全部產物沒有外部網址；Vitest 15 項（格式化、API client）；`src/tests/e2e` 4 項（各頁顯示、舊書籤、masked DOM、無寫入控制項），未登入時探測 session 的 `/ui/api/me` 401 不算 console error。

## 12. 部署路線圖：M10～M14（M11 已取消，其餘已實作）

設計決策見 D32～D36。目標是讓同一套程式碼依用途有各自的預設部署方式，差別只在打包與預設設定，核心原則（讀寫分離、Plan、核准只在 CLI、audit）不變。

### 12.1 最終部署矩陣

| 用途 | 平台 | 部署方式 | 檔案存取 | 權限來源 |
|------|------|----------|----------|----------|
| NAS 共享 | 使用者的個人電腦（下列任一平台） | 與該平台相同 | 使用者自行掛載 SMB 共享；可分唯讀、可寫兩個掛載（D33） | 掛載時使用的 NAS 帳號 |
| Linux 本機 | Linux | Docker compose（預設）；原生 `uv` 或 x64 免安裝版（tar.gz） | 主機目錄 bind 進容器：`:ro` 給掃描，可寫掛載選用 | PUID/PGID 對應的主機使用者 |
| macOS | macOS | 原生執行（`uv` → 最終打包） | 直接存取 | 登入使用者＋TCC 授權 |
| Windows | Windows | 安裝程式（Inno Setup，D44）或免安裝 exe（zip） | 直接存取；UNC 為使用者的取捨 | 登入使用者 |

所有用途都對外提供同一組 REST／MCP（`/mcp`），API key、masking、audit 規則相同。

### 12.2 M10：部署共通基礎（已實作）

- `exec_root`（D33）：Executor（執行、undo、中斷復原、隔離區還原與 purge）只用 `exec_root`；有設定且與 `root` 不同時，動檔案前先比對兩個根目錄的子項（名稱、類型，檔案再比對大小與修改時間），不一致就拒絕。Plan 涉及項目的逐項比對留到 M12。
- 部署 profile（D34）：頂層 `profile`；`fileatlas targets list` 顯示生效的 profile，以及各 target 的大小寫（含來源：設定／profile／實測／平台推定）、`exec_root`、內建排除是否開啟。
- 內建排除（`builtin_exclude`）：回收桶（`#recycle`、`@Recycle`、`.recycle`、`$RECYCLE.BIN`、`.Trashes`）、快照（`#snapshot`、`@Recently-Snapshot`、`.snapshot`、`.zfs`）、NAS 縮圖與中繼資料（`@eaDir`、`.@__thumb`、`@SynoResource`、`@SynoEAStream`）、macOS（`._*`、`.AppleDouble`、`.DS_Store`、`.Spotlight-V100`、`.fseventsd`、`.TemporaryItems`）、Windows（`Thumbs.db`、`desktop.ini`、`System Volume Information`）、Office 鎖定檔（`~$*`）、開發工具產生的資料夾（`.git`、`.hg`、`.svn`、`node_modules`、`.venv`、`venv`、`__pycache__`、`.tox`、`.nox`、`.mypy_cache`、`.pytest_cache`、`.ruff_cache`；`build`、`dist` 可能是一般資料夾，不列入）。**升級後第一次掃描**，已在索引中的這些項目會被記為刪除（磁碟上的檔案不受影響；超過刪除比例時照 D6 需要人工放行，含開發專案的資料夾很可能超過）。
- 大小寫實測：每次掃描開始時，對根目錄（無法判斷時再試前 20 個子資料夾）的子項做唯讀實測；結果記入 `scan_targets`，下一次同步 YAML 時保留。
- DB 位置檢查（D35）：SQLite 檔在網路檔案系統上就拒絕啟動（`UnsafeDatabaseLocation`）。判斷方式：Linux 讀 `/proc/self/mountinfo`（cifs、smb3、nfs、nfs4、sshfs 等）、macOS 用 `statfs` 的 `MNT_LOCAL`、Windows 用 UNC 路徑或 `GetDriveTypeW` = 網路磁碟；無法判斷時不阻擋。
- 攜帶模式（D34）：`portable` 標記檔，供 M13 的免安裝版使用。
- Linux Docker：`deploy/docker-compose.yml` 加上 `user: ${PUID}:${PGID}`，被管理目錄維持唯讀掛載，可寫掛載與 `exec_root` 以註解提供；`deploy/fileatlas.docker.yaml` 設 `profile: linux-docker`。
- CI：測試矩陣加入 `macos-latest`。
- migration 0012：`scan_targets.case_source`。
- 測試：`src/tests/unit/test_deploy_config.py`（profile、攜帶模式、內建排除、大小寫實測、mountinfo 解析、SQLite 位置）、`src/tests/integration/test_deploy.py`（實測與來源、profile 優先、內建排除生效、經 `exec_root` 執行與 undo、掛載不一致時 execute／undo／隔離區都拒絕且不改狀態、`targets list`）。

### 12.3 M11：NAS 管理（已取消）

2026-12-13 取消。原計畫在 NAS 或其他 Docker 主機以 CIFS volume 直連 NAS；改為由使用者自行把共享掛載到個人電腦（D32），掛載與帳號都在使用者手上，權限相對可控。原內容的處理：網路檔案系統穩健性與 Samba 測試併入 M12；`deploy/nas/` compose 範本、NAS 帳號指南、對外 MCP 的 HTTPS 文件、arm64 建置實測不做；Roadmap 的 Python SMB 用戶端與 NAS 原生套件一併移除。

### 12.4 M12：共享儲存的穩健性與 Executor 安全

- 網路檔案系統（D35）：偵測、`network` 錯誤分類、連續網路錯誤中止 run、目錄列舉逾時、`clock_skew_seconds`、讀取節流。
- 掃描前確認掛載仍在且根目錄可列舉（已有「根目錄為空就中止」，再加上掛載類型與容量檢查）。
- **以上兩項已實作（2026-12-13）**：
  - 每次 run 記錄 `scan_runs.fs_type`（Linux mountinfo 的 fstype、macOS `f_fstypename`、Windows 磁碟區檔案系統名稱）與 `fs_network`（migration 0013）。
  - `network` 錯誤：`ETIMEDOUT`、`ENOTCONN`、`EHOSTDOWN`、`EHOSTUNREACH`、`ENETDOWN`、`ENETUNREACH`、`ENETRESET`、`ECONNRESET`、`ECONNABORTED`、`ECONNREFUSED`、`ESTALE`，以及 WinError 51／53／59／64／67／121／1231／1236。這些只會來自網路，所以**不論 target 是否在網路檔案系統上都這樣分類**，連續中止的規則也一律套用；`EIO` 本機磁碟也會發生，維持 `io`。
  - 連續 `network_error_limit`（預設 20）次網路錯誤就中止 run（failed、不做刪除）；成功列舉一個目錄或成功開檔就歸零。
  - 目錄列舉逾時 `list_timeout_seconds`（預設 120）：只在網路檔案系統上，以 daemon 執行緒列舉；連續這麼久沒有進展就中止整個 run（卡住的執行緒收不回來，不再往下掃）。
  - `clock_skew_seconds`（預設 0）加進 `needs_recheck` 的時間窗口，不限網路檔案系統。
  - 讀取節流 `read_limit_mib_s`（預設不限）：所有擷取執行緒共用一個上限。
  - `inode_stable: false` 時 Windows 不逐檔 lstat，直接用列舉時的 metadata（沒有 inode，建立時間與屬性仍有）。
  - 掃描前檢查：根目錄所在磁碟總容量讀不到或為 0 就中止；上一次有偵測結果的 run 是網路檔案系統、這次是本機時（共享沒掛上，看到的是底下的資料夾）也中止。
  - 中途中止時，已 commit 的批次（新增、修改）會保留，刪除與移動配對不做；下一次掃描接續搬移配對與刪除。
- 文件：使用者自行掛載 NAS 共享的指南（Windows／macOS／Linux；建議唯讀、可寫分兩個帳號搭配 `exec_root`，並開啟 NAS 的定期快照）。
  - **已撰寫（2026-12-13）**：`docs/nas-mount.md`，含實機驗收檢查清單。Windows 與 macOS 不允許同一使用者以兩組帳號連同一個伺服器名稱，兩個掛載改以主機名稱與 IP 區分。`fileatlas runs show` 新增顯示掃描時偵測到的檔案系統類型，供驗收使用。
- 測試：單元測試以假的檔案系統層注入 `ETIMEDOUT`、`ENOTCONN`、`EHOSTDOWN`、WinError 53／64 等；CI（Linux）起 Samba 容器並以 cifs 掛載跑整合測試（掃描、斷線中止、不做刪除）；`src/scripts/bench_scan.py` 量測網路掃描耗時。實機驗收由使用者依檢查清單執行。
  - **已實作（2026-12-13）**：CI 的 `samba` job 不用容器，直接在 runner 上裝 smbd（以 `systemctl stop／start smbd` 控制斷線與恢復的時間點），同一個共享掛兩次：唯讀（`root`）與可寫（`exec_root`），掛載參數 `soft`（斷線時回傳錯誤而非無限等待）、`actimeo=0`。`src/tests/integration/test_cifs.py`（marker `cifs`，設定 `FILEATLAS_TEST_CIFS_*` 才執行）涵蓋：記錄 cifs、掃描前共享消失與掃描中途斷線都中止且不記刪除、兩個掛載的逐項比對（含 inode）通過、執行中斷線後等共享恢復才復原。`bench_scan.py` 跑首次、無變更增量、全量三次掃描並印出耗時，CI 只記錄不設門檻。
- Validator 新增 `min_idle_minutes`（target 設定）：最近 N 分鐘內被修改的檔案不動，避免搬走其他使用者正在上傳或編輯的檔案。
- 兩個掛載的一致性檢查（D33）：執行前比對 Plan 涉及項目在 `root` 與 `exec_root` 的 size、mtime、inode。
- **Executor 安全已實作（2026-12-13）**：
  - `min_idle_minutes`（預設 0 = 不檢查）：提出 Plan 時以索引檢查來源與被取代的檔案，資料夾看整棵子樹的最大 mtime；執行時再以實際 stat 檢查一次（資料夾只看本身，不在共享上逐檔遞迴）。窗口加上 `clock_skew_seconds`。
  - 逐項一致性：設定 `exec_root` 時，執行前對每個來源與被取代的檔案比對兩個掛載中的存在與否、類型，檔案再比大小與 mtime；兩邊都取得到 inode 且 `inode_stable` 不是 false 時再比 inode（`noserverino` 等掛載回報的 inode 不可靠）。不一致就整份 Plan 標為 failed「未執行」。
  - 掛載存在檢查：execute、undo、中斷復原、隔離區還原與 purge 動檔案前，確認 Executor 根目錄可存取、容量不為 0，且不是「上次掃描為網路檔案系統、現在是本機」。
  - 隔離區位置 `quarantine_dir`（預設 `.fileatlasdelete`，D41；M15 以前為 `.fileatlas-quarantine`）：根目錄底下的相對路徑（不可含 `..`、絕對路徑或磁碟代號），Surveyor 排除它本身與底下所有項目；Windows 上建立時設隱藏屬性（只是檔案總管預設不顯示，其他能存取共享的人仍看得到）。purge 的安全邊界取自項目移入時的路徑，所以改過位置後舊項目仍能清除。
  - 執行中斷線：某一步遇到 `network` 類錯誤時不當一般失敗、也不繼續下一步；這一步維持 `running`、Plan 維持 `executing` 並清空心跳，讓下一次 `recover()` 立即處理。復原先做上面的掛載存在檢查，掛載還沒回來就不處理（避免把來源與目的地都「不存在」誤判為需要人工處理）。
  - undo 中斷線（2026-12-13 使用者決定比照執行）：undo 也先把正在還原的那一步標成 `running` 再動檔案（`executed_at` 已有值，以此和執行中斷區分），斷線時同樣停下待復原。`recover()` 依實況判斷：檔案已回到原位就補記索引並標為 `undone`；還在執行後的位置就回到 `done`（可再 undo）；取代操作只還原一半（新檔已搬回、舊檔還在隔離區）就補做剩下一半；其他不一致的情況維持 `done` 並註明需要人工確認。這也補上了行程在 undo 中途當掉時的復原。
- Linux 本機檔案系統改用 `renameat2(RENAME_NOREPLACE)`，不支援時（例如 cifs）退回現有做法（M7 已實作於 `executor/fsops.py`）。
- 隔離區：可設定位置（同一個共享內）；說明它對其他 NAS 使用者可見；Windows 設隱藏屬性。
- 斷線：執行中斷線時依 D26 復原；測試以 Samba 容器中途停止模擬。
- 文件：搬移後檔案保留原本的 ACL（不會繼承目的地資料夾的權限），核准畫面提示跨頂層資料夾的搬移。

### 12.5 M13：Windows 免安裝 exe

- PyInstaller onedir，打包成 zip；包含 migrations、網頁靜態檔、puremagic 等資料檔與 `psycopg`（選用 PG）。
- 攜帶模式（D34）；`fileatlas service install` 建立登入時啟動的工作排程器工作（D36）。
- Claude Desktop 的 MCP 設定範例直接指向 `fileatlas.exe mcp`。
- CI（Windows）：建置 exe 後冒煙測試：`db migrate`、`scan` 範例目錄、`serve` 的 `/healthz`、`mcp` 列出 tool。
- 發行：zip 上傳到 GitHub Releases（公開 repo）。目前尚未發行過。用本機腳本 `src/scripts/release.py` 發行（使用者 2026-12-24 決定；免費方案的 GitHub Actions 額度不夠支援開發，`CI` 與 `Release` workflow 停用中）：從 commit 的內容打包 Windows 與 Linux 版並冒煙測試，記錄 commit 與 SHA-256，驗收後加 `--upload` 上傳同一份檔案。驗收後改過會影響打包內容的檔案、或打包檔被換過時拒絕上傳。只建立草稿 Release，標籤在使用者按 Publish 時才由 GitHub 建立。
- 不簽章：README 說明下載後在 PowerShell 執行 `Unblock-File`（清除「從網際網路下載」標記）。只在 SmartScreen 選「仍要執行」時，.NET 仍拒絕載入帶標記的 DLL，設定視窗無法開啟；`fileatlas app` 會先檢查並提示解除封鎖的指令。簽章成本評估見 §12.8。
- **已實作（2026-12-13）**，使用者決定：
  - 一次 Analysis 產生兩個執行檔、共用 `_internal/`：`fileatlas.exe`（主控台；CLI 與 Claude Desktop 的 `mcp`）與 `fileatlasw.exe`（無視窗；只給排程啟動 `serve`，登入時不會跳出主控台視窗）。無主控台時 `sys.stderr` 是 `None`，`fileatlas/__main__.py` 先把輸出導到資料目錄的 `logs/fileatlas.log`（超過 10 MB 輪替一次）。`deploy/pyinstaller/fileatlas.spec` 收進 migrations（alembic 讀 .py 原始檔）、網頁靜態檔、puremagic 資料檔、psycopg；不用 UPX（容易被防毒誤判）；以 Python UTF-8 模式執行（`X utf8=1`），否則英文版 Windows（cp1252）把輸出導向檔案或管線時，印中文訊息會出錯。`src/scripts/build_exe.py` 加上 `portable` 標記檔與設定範例後打包成 `fileatlas-<版本>-windows-x64.zip`。
  - `fileatlas service install／uninstall／status`（`platform/service.py`）：Windows 以 `schtasks /Create /XML` 建立工作「FileAtlas」——登入觸發、目前使用者、`LeastPrivilege`、`ExecutionTimeLimit=PT0S`、改用電池不停止、失敗每分鐘重試 3 次；狀態以 `Get-ScheduledTask` 的 `State` 判斷（不受系統語言影響）。Linux 寫 `~/.config/systemd/user/fileatlas.service` 並 `systemctl --user enable --now`（使用者決定與 Windows 一起做；macOS launchd 見 §12.6）。設定檔以絕對路徑寫進排程。
  - 冒煙測試 `src/scripts/smoke_exe.py`（只用標準函式庫）：攜帶模式的 `db migrate`（DB 應在 `data/`）、`scan`（錯誤數須為 0，確認 extractor 的資料檔都有打包）、`serve --only api` 的 `/healthz` 與 `/ui`、`mcp` stdio 的 `tools/list`、以「沒有主控台」的方式啟動 `fileatlasw.exe serve` 並確認日誌寫進 `data/logs`；CI 另加 `--service` 真的註冊再移除。
  - CI：`exe` job（windows-latest：建置、冒煙測試、`test_service_register.py` 註冊排程工作，zip 保留為 artifact）與 `systemd` job（ubuntu：`loginctl enable-linger` 讓使用者的 systemd 執行）。發行（使用者決定）：`release.yml` 在推送 `v*` tag 時建置、檢查 tag 與 `__version__` 一致、冒煙測試，通過後把 zip 放進**草稿** Release，由使用者確認後才發布。
- **Linux x64 免安裝版（2026-12-24，使用者決定列入 0.1.0）**：
  - `src/scripts/build_linux.sh` 在 Debian 11 容器裡執行同一支 `build_exe.py` 與 `smoke_exe.py`，產出 tar.gz；Windows 上在 WSL 執行。固定用舊的發行版，是因為 PyInstaller 會帶入建置環境的 `libgcc_s`、`libstdc++`：在 Ubuntu 26.04 建置的版本無法在 Debian 11 啟動。最低需求為 glibc 2.28。
  - 內容與 macOS 版相同（一個執行檔、`portable` 標記）；常駐用 systemd `--user`；設定 App 以預設瀏覽器開啟，不含 `app` extra。
  - `deploy/pyinstaller/entry.py` 在 Linux 啟動時還原 `LD_LIBRARY_PATH`：PyInstaller 讓它指向 `_internal/`，不還原的話，開啟的瀏覽器與 `systemctl` 會誤用裡面的程式庫。
  - `release.yml` 還沒有 Linux 的建置，恢復 workflow 時要補上。
- **授權文件（2026-12-24）**：`build_exe.py` 打包時產生 `THIRD-PARTY-LICENSES.txt`（Python、打包環境裡所有套件的授權原文），並附上 `LICENSE`；安裝版相同。套件完全沒有授權資訊時中止打包。前端套件與原生程式庫無法自動取得，手動維護在 `deploy/pyinstaller/third-party-extra.txt`，原生程式庫的授權原文在 `native-licenses/`；前端新增相依、或列出的原生程式庫缺少原文時，單元測試會失敗。
- 免安裝版共同限制：以 entry point 安裝的第三方 extractor 在免安裝版不會載入。本機建置（2026-12-13）zip 約 77 MB。

### 12.6 M14：macOS 原生

- 第一階段：`uv tool install` ＋ `fileatlas service install`（launchd LaunchAgent）。
- D7 實機驗證：iCloud Drive 的 `SF_DATALESS` 檔案只記 metadata、不觸發下載；NFD 名稱與 APFS 不分大小寫。
- TCC 指南：需要「完整磁碟取用權限」或「檔案與資料夾」授權的情況、授權對象、升級後可能要重新授權。
- 最終：PyInstaller onedir（執行檔或 `.app`），與 M13 共用打包流程；CI（macOS）建置與冒煙測試；發行到 GitHub Releases。
- 不簽章、不公證：README 說明「系統設定 → 隱私權與安全性 → 強制打開」或 `xattr -d com.apple.quarantine`。
- **已實作（2026-12-14）**：
  - 使用者決定：分支疊在 M13 上；打包形式為 onedir 資料夾＋tar.gz（不做 `.app`）；只做 Apple Silicon（Intel Mac 用 `uv tool install`）；使用者沒有 Mac，實機驗證留待之後。
  - `fileatlas service` 在 macOS 寫入 `~/Library/LaunchAgents/com.github.hodzadkiel.fileatlas.plist`（`RunAtLoad`、`KeepAlive.SuccessfulExit=false`、`ThrottleInterval=10`、輸出寫到資料目錄的 `logs/fileatlas.log`），以 `launchctl bootstrap／bootout gui/<uid>` 載入與卸載，狀態取 `launchctl print` 的 `state`；`--no-start` 只寫 plist，下次登入載入。launchd 不讀 shell 設定檔，CLI 提示機密改用 `launchctl setenv`。
  - 打包：同一份 spec，macOS 只產生 `fileatlas`（無視窗版只有 Windows 需要）；以 tar.gz 保留執行權限與符號連結。
  - CI：`macos-exe` job（macos-latest）建置、解開 tar.gz 後冒煙測試，並真的由 launchd 啟動打包後的 serve（確認 `/healthz` 與日誌）、`test_service_register.py` 註冊 LaunchAgent。`release.yml` 改為 Windows 與 macOS 分別建置、冒煙測試，兩者都通過後放進同一個草稿 Release。
  - 文件：`docs/usage.md`「macOS 版」——`xattr -dr com.apple.quarantine`、TCC 授權對象（終端機 App 或 launchd 執行的程式本身）、未簽章程式升級後要重新授權。
  - 未實機驗證：TCC 授權、iCloud `SF_DATALESS` 不觸發下載（D7）、登入後自動啟動；列在 todo。

### 12.7 已確認

- 里程碑順序：先做 M10（已完成），之後依序 M12～M14；M9 已另行完成；M11 已取消（2026-12-13，§12.3）。
- 發行方式：Windows、macOS 與 Linux x64 的打包檔放 GitHub Releases；**不發行 Docker 映像**，只提供 `deploy/Dockerfile` 讓使用者自行建置。

### 12.8 Windows 程式碼簽章成本評估（2026-10）

結論：**個人使用維持不簽章**（D36）。簽章只會讓 SmartScreen 的警告隨下載量逐漸消失，不會讓程式更安全；自己下載自己的 Release 時，用 `Unblock-File` 或「內容 → 解除封鎖」即可。

| 方案 | 費用 | 能否使用 | 備註 |
|------|------|----------|------|
| Azure Artifact Signing（原 Trusted Signing） | 約 US$9.99／月（Basic，每月 5,000 次簽章） | 個人只限美國、加拿大；組織限美國、加拿大、歐盟、英國 | 可直接接 GitHub Actions，不需硬體金鑰；最便宜，但所在地不符就不能用 |
| OV 憑證（Sectigo、SSL.com、DigiCert、Certum 等） | 約 US$130～400／年；另需硬體金鑰或雲端 HSM（例如 SSL.com 的 YubiKey 約 US$379，或雲端簽章服務） | 全球 | 2023-06 起私鑰必須放在 HSM／硬體金鑰；用 USB 金鑰時 CI 無法自動簽章，要改用 CA 的雲端簽章 |
| EV 憑證 | US$400 以上／年 | 全球 | 2024 起不再能直接略過 SmartScreen，效果與 OV 相同，不建議 |
| SignPath Foundation（開源專案免費） | 免費 | 需公開、OSI 授權、無專有元件、CI 自動建置 | repo 已於 2026-12-27 公開；目前以本機腳本打包，不符合 CI 自動建置 |
| 自簽憑證 | 免費 | 只在自己匯入憑證的電腦有效 | 對其他人仍會被擋；個人電腦上與不簽章差別不大 |
| 不簽章 | 免費 | — | 免安裝版下載後需 `Unblock-File` |

不論 OV 或 Azure Artifact Signing，新發行的檔案一開始仍可能出現 SmartScreen 警告，信譽要隨下載量累積；個人自用、下載量極少時，簽章幾乎無法累積信譽。若日後要公開發行：所在地符合時選 Azure Artifact Signing；否則選含雲端簽章的 OV 憑證（每年約 US$250～600，含金鑰或雲端簽章費）；若改為公開的開源專案，可申請 SignPath Foundation。

資料來源：Microsoft Learn〈Code signing options for Windows app developers〉（2026-08 更新）、各 CA 公開價格（2026）。

## 13. M15：Agent 權限與本機設定（M15a、M15b 已實作）

需求來源：使用者 2026-12-12 提出（執行模式、權限、目錄白名單、agent 紀錄、`.fileatlasdelete`）。設計決策見 D37～D43；核心原則（agent 只碰索引、變更只能提 Plan、核准只在 CLI、每次查詢都經驗證與 audit）不變，**唯一放寬的是 D42：允許經人工核准的永久移除**。

### 13.1 與現有功能的對照

| 需求 | 現有 | M15 要補的 |
|------|------|-----------|
| 常駐／臨時模式 | 只有常駐（`serve`、D36） | D37 臨時模式與閒置結束 |
| 可否重新命名 | 綁在 organize 模式 | D38 拆成 `rename` 權限 |
| 可否真的移除 | 只能移入隔離區，刪除只有人工 purge | D41 安全移除改名、D42 永久移除（人工核准） |
| 可否看到真實檔名 | 已有（D17 `clear`／`masked`） | 只需設定介面（D43） |
| 目錄白名單 | 只能限定 target（`--targets`） | D39 target 內的目錄白名單 |
| agent 行為都進 log | 已有 `audit_log`（每次 REST／MCP 呼叫） | D40 補齊驗證失敗、Plan 與 Executor 關聯、查詢指令與保留天數 |

### 13.2 M15a：核心（不需 GUI，已實作）

- 設定與 migration：`api_keys` 新增 `can_rename`、`remove_level`、`scope`（JSON 相對路徑清單）；既有 key 依原 `op_mode` 換算。target 新增 `max_rename`、`max_remove`（none／safe／permanent）、`allow_permanent_remove`。`run_mode`、`ephemeral_idle_minutes`、`audit_days`。
- CLI：`apikey create／edit` 加 `--rename`、`--remove none|safe|permanent`、`--scope a/b,c`；`audit list`；`serve --run-mode`。
- Service layer：白名單過濾放在單一入口（`AtlasService`），所有查詢與 Plan 驗證共用，不在各端點各自實作。
- Executor：安全移除改用 `.fileatlasdelete`；新增永久刪除步驟（hash 驗證後刪除、不可 undo）。
- 測試：白名單外的項目在每個查詢都不可見且回 not_found；重複檔與統計只算白名單內；跨白名單的 Plan 被拒；三種 remove 權限與 target 上限的組合；永久刪除需要核准與輸入確認、hash 不符時停止、undo 回報不可還原；臨時模式閒置後結束、掃描中不結束；驗證失敗有 audit 紀錄；masked key 的 audit 不含真實路徑。

實作紀錄（2026-12-15，分支 `claude/m15a-permissions`）：

- 權限：`fileatlas/perms.py` 的 `Perms(rename, remove)`；key 與 target 上限逐項取較嚴者（`Perms.cap`）。migration 0014～0016：`can_rename`、`remove_level`、`scope`、`plan_ops.permanent`；Plan 記下提出時的 `rename_at_submit`／`remove_at_submit`，Executor 執行前依目前的 target 上限重新檢查。
- 白名單：`services/scope.py`；`AtlasService` 的 `_resolve`／`_under`／統計共用，白名單的上層目錄只供導覽，其統計只算白名單內。
- agent 紀錄：`store/audit.py`；Executor 每一步寫一筆 `interface=executor`、`tool=execute.<op>`／`undo.<op>`。
- 臨時模式：`fileatlas/idle.py` 的 `IdleWatcher`；`AtlasService.on_activity` 在驗證通過後呼叫（網頁登入不算）。

### 13.3 M15b：本機設定 App

- 依 D43；在 M13（Windows exe）之後進行，M14 共用。
- 畫面：服務狀態與模式切換、API key 清單與權限編輯、目錄樹勾選白名單（讀索引，不直接走訪檔案系統）、agent 紀錄（篩選與匯出 CSV）。
- 安全：只綁 127.0.0.1、一次性 token、CSP 與前端規範同 `docs/ui-guidelines.md`；不提供 Plan 核准、purge、檔案內容。
- 實作紀錄（2026-12-15）：
  - `fileatlas app`（`--browser` 強制用瀏覽器、`--port` 為服務的埠）；程式在 `src/fileatlas/app/`：`server.py`（管理端點）、`control.py`（系統服務與臨時子行程）、`launcher.py`（uvicorn＋視窗）、`tray.py`（系統匣行程）
  - 管理端點：FastAPI 綁 `127.0.0.1` 隨機埠；Host 標頭必須是 `127.0.0.1:<埠>`（擋 DNS rebinding）；視窗開 `/auth?t=<token>` 換成 HttpOnly、SameSite=Strict cookie 後 token 立即失效；POST 必須帶 `X-FileAtlas-App: 1`，有 Origin 時必須同源；CSP 與 `/ui` 相同
  - 端點：`/api/status`、`/api/service/resident`、`/api/service/ephemeral`、`/api/targets`、`/api/targets/{t}/dirs`（只讀索引）、`/api/keys`（建立／修改／重新產生／停用／啟用／撤銷，沿用 `services/auth.py`）、`/api/audit`、`/api/audit.csv`。每個寫入寫 `audit_log`（`interface=app`，caller＝作業系統使用者）；key 明文只在建立與重新產生的回應出現一次，不進紀錄
  - 不提供：Plan 核准、purge、觸發掃描、檔案內容、修改 target 設定（`max_remove`、`allow_permanent_remove` 等仍只能改 YAML）；建立後 key 的 target 與可否觸發掃描不能改（同 CLI `apikey edit`）
  - 前端：`src/web` 第二個 Vite 入口（`app.html`、`src/settings/`，`vite.app.config.ts`），與 `/ui` 共用 token 與元件，產物在 `src/fileatlas/app/static`，不經 `/ui` 提供；`npm run build` 一次建置兩份
  - 停止臨時服務：App 經 stdin 寫 `stop`（`serve --stop-on-stdin`，隱藏選項）讓它正常結束；Windows 的 terminate() 是強制終止，worker 來不及釋放租約（2 分鐘內無法再啟動）、執行中的 Plan 步驟也會中斷。30 秒內沒有結束才強制終止。stdin 關閉（App 結束）時服務照常執行。啟動失敗時回報子行程 stderr 的最後一行；埠上已有其他 FileAtlas 時拒絕啟用常駐
  - CSV 匯出：以 `= + - @`（含全形）開頭，或在開頭空白、分號、定位字元、換行之後出現這些字元的儲存格加 `'`（紀錄中有外部可控的文字，例如 `/ui` 登入失敗的帳號）
  - 套件：`pywebview`、`pystray` 放在 optional extra `app`（只裝在 Windows／macOS），免安裝版一併打包；沒裝時 `fileatlas app` 自動改用瀏覽器

### 13.4 已確認（使用者 2026-12-15）

- 里程碑順序：M12～M14 完成後，先做 M15a，再做 M15b；兩者各自是一個里程碑，完成後各停一次給使用者檢查。
- 「重新命名」權限同時涵蓋 rename、move、mkdir（D38，維持原設計）。
- 本機設定 App 的技術選型：pywebview＋現有 Vue 前端（D43）。
- 服務控制：常駐用系統服務，臨時由 App 啟動子行程；Linux 用瀏覽器開啟、沒有系統匣（D43）。

## 14. M16：Windows 安裝與移除（已實作，待使用者檢查）

需求來源：使用者 2026-12-16（「安裝時部署的服務與登錄檔，移除時要記得移除」）。設計決策見 D44；免安裝 zip（M13、攜帶模式 D34）不變，兩者並存。

### 14.1 現況盤點（免安裝 zip，2026-12-16）

| 項目 | 由誰建立 | 現在的移除方式 |
|------|----------|----------------|
| 解壓資料夾（程式、`fileatlas.yaml`、`data/` 的 DB、`mask_secret`、`logs/`） | 使用者解壓 | 手動刪資料夾 |
| 排程工作 `\FileAtlas`（工作排程器，系統內部也記在登錄檔） | `service install`、設定 App 的「常駐」開關 | `service uninstall`；**先刪資料夾會留下指向不存在程式的工作** |
| 非攜帶模式的設定與資料（都在 `%LOCALAPPDATA%\fileatlas`） | `uv tool install` 等 | 手動 |
| 系統匣圖示設定（`HKCU\Control Panel\NotifyIconSettings`） | Windows | 無 |
| 防火牆規則（只有改綁非本機位址並在提示中允許時） | Windows | 無 |
| Claude Desktop 的 MCP 設定 | 使用者 | 無 |

FileAtlas 本身不寫登錄檔；設定 App 的 WebView2 用私密模式，資料放在暫存資料夾。

### 14.2 安裝

- `deploy/inno/fileatlas.iss`（Inno Setup 6.4 以上）與自備的繁體中文文字 `ChineseTraditional.isl`（Inno 沒有內建，未翻譯的沿用英文）；`src/scripts/build_exe.py --installer` 在 onedir 建好後呼叫 `ISCC`，產出 `fileatlas-<版本>-windows-x64-setup.exe`；`--installer-only` 沿用既有的 onedir。找不到 Inno Setup 時在開始建置前就失敗
- `PrivilegesRequired=lowest`，預設安裝到 `{localappdata}\Programs\FileAtlas`，第一次安裝可以選其他位置（使用者 2026-12-24 決定）；`AppId` 固定，升級沿用原位置：同樣顯示位置頁，但不能修改，並說明換位置要先移除。不接受：設定與資料庫的資料夾及其上下層（移除時可能一起刪掉）、免安裝版的資料夾、已有其他檔案的資料夾、沒有寫入權限的位置、網路磁碟、沒有權限功能的磁碟（例如 exFAT）、經過連結的位置、上層資料夾可以被其他帳號改名或換掉的位置（已經裝在那裡的升級只警告）。頁面與 `PrepareToInstall` 都檢查，`/DIR` 也繞不過
- 第一頁是使用前須知與免責說明（`deploy/inno/disclaimer.txt`），要選同意才能繼續；安靜安裝不顯示
- 每一頁的左下角有「GitHub 專案頁面」按鈕，以瀏覽器開啟專案首頁（網址是 `fileatlas.iss` 的 `ProjectUrl`）
- 安裝內容：onedir 全部檔案（**不含** `portable` 標記，也排除在 onedir 試跑留下的 `fileatlas.yaml` 與 `data\`）；開始功能表「FileAtlas 設定」→ `fileatlasw.exe app`、「FileAtlas 命令列」→ 在安裝資料夾開啟 `cmd`；勾選時把安裝資料夾加入使用者的 PATH，移除時去掉（D59）；勾選時建立桌面捷徑；第一次安裝時建立 `%LOCALAPPDATA%\fileatlas\fileatlas.yaml`（已存在就不動，移除時也不當成程式檔刪除），完成頁可直接用記事本開啟
  - 起始設定是 `deploy/inno/fileatlas.yaml`（`targets: []`），不是設定範例：範例帶有示範用的 target 與 cron，常駐時會一直掃不存在的路徑。完整範例留在安裝資料夾
- 安裝後：`fileatlas.exe db migrate`（升級時同樣會跑）；選擇「登入 Windows 時啟動」時執行 `fileatlas.exe service install`（預設「不自動啟動」；之後也能在設定 App 切換）。失敗時顯示錯誤與可手動執行的指令，安裝照常完成
- 升級：覆蓋檔案前停止排程工作、結束安裝資料夾裡的 FileAtlas 行程（設定 App、系統匣、服務、MCP），再把舊的 `_internal\` 與兩個執行檔改名為 `*.old`：檔案全部換好才刪除，中途取消或失敗就還原（Inno 復原時只刪新檔，不還原舊檔）。服務原本在執行的話，完成後（還原後也一樣）再啟動；原本沒在執行就不啟動。已經是常駐時不再顯示勾選框，`service install` 設定的埠不會被改掉
- 避免一台電腦有多份（D58）：
  - 升級時顯示目前與這次的版本；已安裝較新的版本時拒絕安裝（舊版讀不懂新版的資料庫）
  - 安裝紀錄（登錄檔）不見但程式還在時，找回原本的位置並固定在那裡；指定 `/DIR` 時以指定的為準
  - 發現其他位置的 FileAtlas（含免安裝版）時，第一次安裝會詢問、預設「否」；準備安裝頁一律列出。不會自動刪除，因為免安裝版的設定與資料就在裡面
  - 尋找範圍（只含自己的工作與本機磁碟）：預設位置、排程工作、執行中的行程、`HKCU\Control Panel\NotifyIconSettings` 的執行檔路徑。不搜尋磁碟，所以從未執行過的免安裝版與其他 Windows 帳號的安裝找不到
  - `/REOPEN`：設定 App 直接升級時使用，安靜安裝完成（或失敗還原）後重新開啟設定視窗。一定要在 `db migrate` 之後才開啟，否則新版會因為資料庫還是舊的而只顯示錯誤；`[Run]` 在 `ssPostInstall` 之前執行，所以寫在 `CurStepChanged` 的最後（2027-01-01）
- 排程工作只有一個（名稱 `FileAtlas`）：勾選時若已存在且指向其他位置（例如免安裝 zip），先說明並詢問，同意才停止它、改指向安裝版；設定失敗而工作仍指向原本那份時，把它啟動回來

### 14.3 移除

順序（Inno 的移除程式＋Pascal script）：

1. 停止並刪除排程工作，**只限指向安裝資料夾的**（免安裝 zip 的工作不動）；服務與系統匣圖示兩個工作各自判斷。名稱已被其他帳號用掉時，工作改名為「FileAtlas (代號)」。直接用工作排程器的 COM 介面，不經 `fileatlas.exe`：程式檔損壞時也能移除。要在結束行程之前做：工作設有失敗後重試，順序相反時可能又被啟動
2. 結束安裝資料夾裡的 FileAtlas 行程（依執行檔路徑判斷；強制結束的 worker 租約由同機接手處理，見 §3 互斥）
3. Inno 刪除程式檔、捷徑、`HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\<AppId>_is1`
4. 刪除 `HKCU\Control Panel\NotifyIconSettings` 底下 `ExecutablePath` 指向安裝資料夾的項目
5. 詢問「要一併刪除索引資料庫、設定與日誌嗎？」，**預設否**；是：刪 `%LOCALAPPDATA%\fileatlas`。安靜移除（`/SILENT`）一律保留，除非帶 `/DELETEDATA`
6. 結束訊息提醒不會自動處理的項目：Claude Desktop 等的 MCP 設定、防火牆規則（手動指令見 `docs/usage.md`）、`.fileatlasdelete`

不處理：`database_url` 指向其他位置或 PostgreSQL 的資料、被管理目錄裡的 `.fileatlasdelete`、防火牆規則（需要系統管理員）。

### 14.4 驗證

- `src/scripts/smoke_installer.py <setup.exe>`：安靜安裝、加上常駐、升級中途失敗後還原、服務執行中升級、移除（保留資料）、`/DELETEDATA`、常駐設定失敗時恢復別份的服務、自訂安裝位置與擋下不安全的位置，逐項確認有建立、有清除，並確認別份 FileAtlas 的排程工作與系統匣設定沒有動到（不含降版、找回位置與 `/REOPEN`：這些要兩個版本的安裝檔，2026-12-27 在隔離資料夾實測）。已有安裝版、排程工作或 `%LOCALAPPDATA%\fileatlas` 時拒絕執行
- `src/tests/unit/test_installer.py`：安裝程式寫死的常數（工作名稱、資料夾、排除清單、AppId）與程式一致
- `src/tests/unit/test_sec2_installer.py`：以 `src/tests/pascal.py` 執行安裝腳本中的判斷函式，檢查位置、權限與排程工作的歸屬
- 互動畫面（2026-12-16 實機）：安裝精靈、完成頁、移除確認、刪除資料的詢問（預設「否」）與結束訊息
- GitHub Actions 停用中（§11.5）：在本機建置與測試；恢復時要在 `release.yml` 加上 `--installer` 並把 setup.exe 放進草稿 Release（尚未加入，無法驗證 runner 有沒有 Inno Setup）

### 14.5 已確認（使用者 2026-12-16）

- 安裝方式：Inno Setup 安裝程式，免安裝 zip 保留
- 移除時資料：詢問，預設保留
- 里程碑：新開 M16（D44），先寫設計，使用者確認後再實作

## 15. M17：在設定 App 管理掃描設定（已實作）

需求來源：使用者 2026-12-24（「windows 的本機設定內建於 app 中，而不是要使用者自己維護 yaml」「模式選擇等等也要內建到 app 中」），同日同意下面的範圍。設計決策見 D45。

### 15.1 範圍

| 項目 | App | 說明 |
|------|-----|------|
| 新增資料夾 | 可以 | 名稱、位置；其餘用預設值（`observe`、`clear`、每天 03:00） |
| 修改排程、顯示模式 | 可以 | 增量 `cron` 以「每天／每週＋時間」選擇，其他寫法顯示原文並可直接編輯；`min_display` |
| 修改權限上限 | 可以 | `max_mode`、`max_rename`、`max_remove`（只有 none／safe） |
| 搬移與改名的自動核准 | 可以 | 開啟時說明後果並再次確認；後端也要求 `confirm_auto_approve` |
| 立即掃描 | 可以 | 增量，只排進佇列、由服務執行；全量仍只在 CLI。使用者 2026-12-24 同意 |
| 停用、重新啟用 | 可以 | 寫入 `enabled`；索引與歷史保留。App 不提供刪除 |
| 改名稱或位置 | 不行 | 索引以它們辨識：改位置會讓整批檔案被當成刪除。要換位置就新增一個並停用舊的 |
| 永久移除 | 不行 | 只能改設定檔。設定檔已開啟的會顯示，App 可以調低，不能調回去 |
| 核准 Plan、purge、還原 | 不行 | purge、還原只在 CLI；核准在計畫確認視窗（D54）或 CLI |
| 掃描範圍、全量排程、檔案內容、保留天數、標籤與取代規則、移除門檻、網路磁碟與相容性 | 可以 | D53，見 §15.10 |
| 其他設定（`exec_root`、`quarantine_dir`、資料庫等） | 不行 | 畫面標示「另有進階設定」並可開啟設定檔；App 儲存時原樣保留 |

常駐／臨時模式的切換沿用現有的「服務」頁。

### 15.2 設定檔的讀寫

- YAML 仍是唯一來源。改用另一份檔案或 DB 存 App 的設定，會出現兩份不一致的設定，不採用。
- 用 PyYAML 解析出每個值在檔案中的位置，只替換那幾個字，或在該處插入一行；註解、順序與其他設定原封不動。原本設計用 `ruamel.yaml` 整份重新輸出，但它把下一段前面的註解掛在上一個欄位，增刪欄位時註解會跑位，所以不採用，也不用新增套件。
- 重新讀出來的結果必須剛好是要改的欄位，否則不儲存（例如 YAML 錨點會連帶改到別的資料夾）。
- 寫入步驟：① 比對畫面載入時的檔案雜湊，不同就拒絕並要求重新載入（使用者可能同時在編輯）② 修改後的全文先寫到同資料夾的暫存檔，用 `load_settings` 完整驗證 ③ 原檔備份為 `fileatlas.yaml.bak` ④ `os.replace` 換上。任何一步失敗都不動原檔。
- 設定檔有語法錯誤、是唯讀，或 `targets` 由環境變數提供時：App 只顯示，不能修改，並說明原因。
- 寫入後立即 `sync_targets`，App 其他頁面與 API key 的白名單馬上看得到新資料夾。

### 15.3 位置檢查

後端檢查，不能只靠畫面：

- **拒絕**：不存在或不是資料夾；與其他啟用中的 target 重疊（同一份檔案會被索引兩次）；FileAtlas 的資料夾或安裝資料夾；Windows 系統資料夾。
- **警告後再次確認**：整顆磁碟、使用者資料夾、網路位置。和免責說明的試用提醒一致。
- Windows／macOS 的「瀏覽」用 pywebview 的資料夾對話框，由 launcher 注入；瀏覽器模式直接輸入路徑。管理端點不提供列出磁碟內容的 API。

### 15.4 服務套用新設定

現況：`serve` 只在啟動時讀設定，worker、排程與 Executor 用的都是當時那一份，所以改了設定要重新啟動。Windows 停止常駐是強制結束，會中斷執行中的掃描或 Plan，不適合每次儲存都做。

- worker 在每次 tick 開始前比對設定檔的雜湊；有變就重新載入 `targets`、`sync_targets`、重新登記 cron。tick 內依序處理掃描與 Plan，所以不會在執行到一半時換設定。
- 權限調低後，已核准但還沒執行的 Plan 會依新的上限重新檢查（現有行為，D38）；target 停用後也不執行（M17 新增）。每次執行 Plan 前也要檢查一次設定，不能讓調低的權限等到下一個 tick 才生效。
- 新檔案不合法：沿用舊設定，記錯誤日誌，App 的服務頁顯示「設定檔有錯誤，仍使用先前的設定」。
- 只重新載入 `targets`。資料庫、網頁登入、日誌等設定仍要重新啟動。手動編輯設定檔也同樣自動套用。

### 15.5 管理端點與畫面

- `GET /api/config/targets`：設定檔雜湊、每個 target 的可編輯欄位、是否另有進階設定、能不能修改與原因。
- `POST /api/config/targets`（新增）、`POST /api/config/targets/{name}`（修改、停用）、`POST /api/config/targets/{name}/scan`（立即掃描）、`POST /api/pick-folder`、`POST /api/open-config`、`GET／POST /api/config/port`、`GET /api/connect`（agent 連線設定要用的程式位置、設定檔與網址，不含 key）。沿用 D43 的 Host 檢查、token、`X-FileAtlas-App` 與 audit；audit 記改變前後的值（`app.target.create`／`app.target.edit`／`app.scan`）。設定檔在畫面載入後被改過回 409；位置有風險或開啟自動核准而沒有確認回 428。
- 後端用固定欄位的模型接收，未知欄位一律拒絕；`max_remove` 不接受 `permanent`，也不接受 `allow_permanent_remove`。
- 新增「資料夾」頁，放在側邊欄第一項：清單（名稱、位置、上次掃描、權限、顯示、狀態）與編輯表單。沒有任何資料夾時顯示新增引導。權限用一般說法呈現（「只能查詢與建議」「可以整理」「可以整理與移除」），設定值放在旁邊。依 `docs/ui-guidelines.md`。
- 側邊欄「target 的權限上限要改設定檔」等文字要一併更新。

### 15.6 測試與完成條件

- 註解與未知設定保留；檔案同時被改過時拒絕；驗證失敗時原檔不變；每一種位置檢查。
- 送出 `permanent`、`allow_permanent_remove`、未知欄位都被拒絕；沒有確認時不能開啟自動核准；REST、MCP、`/ui` 沒有對應端點。
- worker 不重新啟動就套用新增、停用與排程；調低權限後，已核准的 Plan 不會執行；設定檔寫壞時服務照常。
- 完成條件：全新安裝後不開 YAML，就能在 App 加入資料夾並讓 agent 查到檔案。

### 15.7 服務使用的埠

- 設定檔 `port`；`serve`、`api`、`app`、`service install` 沒有給 `--port` 時都用它。獨立的 `mcp --transport http` 仍是 8766。
- App 修改時先確認新的埠可以使用（同時試 `0.0.0.0` 與 `127.0.0.1`），再寫入設定檔，最後讓常駐或臨時服務以新的埠重新啟動；服務沒有執行時只儲存。
- 執行中的服務不是從 App 啟動時拒絕修改；重新啟動失敗時說明埠已經儲存。寫入 audit（`app.config.port`）。

### 15.8 開放區域網路（D48）

- 設定 App「設定」頁開啟或關閉，寫入 `lan_access`，再讓常駐或臨時服務重新啟動（監聽位址在啟動時決定）；服務不是從 App 啟動時拒絕修改。寫入 audit（`app.config.lan`）。
- `/api/connect` 的 `lan_urls` 列出這台電腦的區域網路位址，使用教學據此產生其他電腦的連線設定。
- 限制只看連線來源的 IP，不看轉送標頭：前面有反向代理時，來源是代理的位址。只支援 IPv4。

### 15.9 介面多語言（D49）

- 檔案：`locales/languages.json` 列出語言、顯示名稱與對應的語言代碼；每種語言一個資料夾，`common.json`（共用元件與狀態詞彙）、`ui.json`（唯讀網頁）、`app.json`（設定 App）、`server.json`（後端給網頁的訊息）、`skill.md`（給 agent 的選用 skill）。key 的第一段就是檔名，例如 `ui.browse.title`。
- 載入：`/ui/locales/*` 與設定 App 的 `/locales/*` 提供這些檔案，不需要登入，因為登入頁也要用；內容只有介面文字。
- 前端：`src/web/src/i18n.ts` 的 `t()`；含程式碼、粗體或連結的句子用 `Msg.vue`，連結文字留在語言檔，語序由譯者決定。一句話是一個 key，不拼接片段。
- 後端：`fileatlas/i18n.py` 的 `Message(key, 變數)` 是繁體中文字串，也記得自己的 key。網頁端點依 `Accept-Language`（前端送出目前選用的語言）翻譯；其他介面當一般字串使用，輸出不變。
- 選用的語言：`/ui` 記在瀏覽器的 localStorage，沒選過時依瀏覽器語言。設定 App 的埠每次不同，所以記在設定檔旁的 `language` 檔，沒選過時依作業系統；安裝程式第一次安裝時寫入安裝時選的語言。寫入 audit（`app.language`）。
- 安裝程式的文字在 `deploy/inno/`，因為 Inno Setup 只讀自己的格式。
- 新增語言：在 `languages.json` 加一筆，複製一個語言資料夾並翻譯。`src/tests/unit/test_locales.py` 檢查 key 與變數一致、程式用到的 key 都存在、前端沒有寫死的中文。
- 不翻譯：已經存進資料庫的文字（掃描備註、Plan 的標題與理由、audit_log 的錯誤）、設定檔驗證的詳細錯誤。

### 15.10 其他設定（D53）

- 設定頁：`GET /api/config/port` 的 `settings` 帶目前的值，`POST /api/config/settings` 只收有改的項目。這些設定在服務啟動時讀取，儲存後由 App 管理的服務會重新啟動（進行中的掃描會中斷，畫面有說明）；沒有變更就不重新啟動。寫入 audit（`app.config.settings`，含改變前後的值）。
- 資料夾：`POST /api/config/targets` 與 `POST /api/config/targets/{name}` 共用 `TargetOptions`；服務自動套用，不用重新啟動。畫面只送出改過的項目，沒碰的設定不會被改寫。
- 回 428、要求再次確認的情況：開啟 `text_snippet`（會把內容交給 agent）、從敏感檔清單拿掉自己加的樣式、縮短 `history_days` 或 `audit_days`（較舊的紀錄會被清除）、新增可取代規則或開啟 `replace_identical`、調高 `delete_threshold`／`max_remove_per_plan`／`remove_confirm_*`、調低 `min_idle_minutes`、開啟 `follow_symlinks`。收緊不用問。回應的 `X-FileAtlas-Confirm` 標頭（`auto`／`options`／`location`）說明是哪一種確認。
- 敏感檔：App 只送內建清單以外的樣式（`sensitive_extra`），後端保留設定檔中已有的內建樣式再合併。
- 規則（`tag_rules`、`replaceable`）：不完整時回 400 並指出第幾條；比對時忽略寫法差異（`.JPG` 與 `jpg`），沒改的規則維持原本的寫法。
- 設定檔的寫法：下一層的設定（`web.idle_minutes`、`full_policy.window`）只改那一項；逐行的清單只增刪有變的那幾行，其他項目與註解留在原處。
