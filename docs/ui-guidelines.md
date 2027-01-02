# FileAtlas 網頁介面設計準則

> 最後更新：2027-01-02（設定 App 的「關於」頁、計畫確認視窗的勾選、名稱、升級按鈕的 `--upgrade`、資料時間與過期提示 `IndexNotice`、`NameText`、名稱中看不見的字元、登入狀態、計畫確認視窗換份時的位置）。對象：之後修改 `/ui` 與本機設定 App 的人與 AI agent。
> 修改網頁介面前先讀本檔；本檔與 `CLAUDE.md` 的禁止事項、`docs/architecture.md` D30／D31 衝突時，以後兩者為準。

本檔記錄 M9 介面採用的規則，讓之後新增或修改畫面時有一致的依據。M15b 的本機設定 App 共用同一套 token、元件與詞彙，但功能範圍不同，見 §14。實作在 `src/web/`：設計 token 與元件樣式在 `src/web/src/styles/app.css`，狀態詞彙在 `src/web/src/utils/labels.ts`，共用元件在 `src/web/src/components/`。

## 1. 優先順序

設計取捨依以下順序決定，前面的永遠優先：

1. **安全與唯讀**：不能出現寫入入口、不能洩漏 masked 名稱、不能放寬 CSP（§2）
2. **正確傳達狀態**：使用者要能一眼看出「這是什麼、處於什麼狀態、下一步要在哪裡做」
3. **一致**：沿用既有 token、元件與用語，不另創一套
4. **密度與效率**：管理員每週數次使用，資訊密度優先於裝飾
5. **美觀**

## 2. 硬性限制（不可違反）

這些限制來自 `CLAUDE.md` 禁止事項與 D30／D31，設計稿與程式都不得出現違反的元件，**即使是「之後再做」的佔位也不行**。

| 限制 | 對設計的意思 |
|------|-------------|
| 全站唯讀 | 除了登入、登出，沒有任何寫入按鈕或表單：不能提出／核准／拒絕／執行／還原 Plan、觸發掃描、purge |
| 不能核准 | 核准只在主機的計畫確認視窗（§15）或 CLI；需要人處理的步驟以 `CommandBox` 顯示可複製的 CLI 指令，不做成按鈕；複製只用剪貼簿，不送出請求 |
| 不提供檔案內容 | 沒有預覽、縮圖、下載、開啟；檔案詳情只有 metadata 與擷取的特徵 |
| 帳號只能用 CLI 建立（內建的 `local` 除外，D60） | 沒有註冊、忘記密碼、改密碼、改權限、帳號管理頁 |
| masked 模式 | 只顯示後端給的假名，前端不得「還原」或推測名稱；見 §9 |
| 敏感檔 | 只顯示「存在」與「敏感檔」標記，沒有 hash 與任何內容特徵 |
| 不載入外部資源 | CSP 只允許同源：不能用 Google Fonts、圖示 CDN、外部圖片、`data:` 內嵌字型或腳本；圖示寫在 `Icon.vue`，字型用系統字型 |
| CSP 不放寬 | 不加 `unsafe-inline`／`unsafe-eval`；不寫 inline `<script>`、HTML 的 `style="…"` 屬性 |
| 不得用 HTML 字串插入資料 | 禁止 `v-html`、`innerHTML`、`outerHTML`、`insertAdjacentHTML`、`eval`、`new Function`（ESLint 會擋）；伺服器資料一律以文字插值顯示。需要部分格式（例如反引號包住的指令）用 `Msg.vue` 這類「切字串再分段輸出」的方式 |
| 文字不寫在程式裡（D49） | 介面文字放在 `src/fileatlas/locales/<語言>/`，程式只寫 key；四種語言要一起補齊，缺少時測試會失敗。英文通常比中文長很多，按鈕、標籤與表頭要能換行；檔名、路徑可能是任何語言，版面要容納很長的路徑與 emoji |
| 網址不變 | 沿用 hash 路由（`#/browse?path=`、`#/file?id=`、`#/search?...`、`#/dups`、`#/changes?days=&type=&first=`、`#/stats`、`#/plans?status=`、`#/plan?id=`）；新增或合併頁面等於改變功能範圍，要先和專案擁有者確認 |
| 資料來源固定 | 只用 `/ui/api/*` 的 GET 端點；畫面需要的欄位不在回傳裡時，先提出來討論後端，不要在前端拼湊或猜 |

不在網頁範圍、維持只在 CLI 的功能：隔離區、操作紀錄（oplog）、稽核記錄、帳號管理、掃描觸發。

## 3. 設計原則

- **狀態先於裝飾**：每個列表與詳情頁的第一眼要回答「現在是什麼狀態」（KPI、狀態標籤、警示）。
- **文字＋色調並列**：狀態永遠有文字，顏色只是輔助（色盲、黑白列印、螢幕閱讀器都要看得懂）。
- **路徑是一等公民**：路徑與檔名用等寬字型、允許任意位置換行（`.path`、`.entry-title`），不截斷主要路徑；次要欄位（MIME 等）才用 `.clip` 截斷並以 `title` 提供全文。檔名與路徑一律用 `NameText` 顯示。
- **引導到 CLI，而不是假裝能做**：網頁做不到的事，以說明文字或 `CommandBox` 指引，不放停用中的按鈕。
- **危險操作要顯眼**：Plan 中的 remove 一律使用 danger 色調＋警示圖示，並分清楚兩種後果：安全移除寫「移入隔離區」，永久刪除（`permanent`）寫「永久刪除、不經過隔離區、無法復原」與核准時要輸入的字串（用 API 的 `approval_phrase`，不要自己組），兩者不得混用；搬移／改名帶 `replace` 時標示「取代既有檔案」並說明舊檔會移入隔離區。警告放在標題正下方、任何可複製的指令之前。
- **空、載入、錯誤三態都要設計**：每個資料區塊都要有 `LoadingBlock`（骨架）、`EmptyState`（含下一步提示）、`ErrorState`（可重試）。
- **不新增功能**：純視覺或互動改善可以做；新增資料、彙總或頁面屬於新功能，要排入里程碑。

## 4. 版型與導覽

```
┌────────────┬─────────────────────────────────────────────┐
│ 品牌        │ 頂列：☰（手機）頁名 ……… masked｜唯讀｜使用者 登出 │
│ Target 卡   ├─────────────────────────────────────────────┤
│ 功能選單 ×6 │ .page（最大寬 1320px）                         │
│            │   頁首（h1＋說明／麵包屑＋右側篩選）            │
│ 唯讀說明    │   KPI 列 → 主要卡片 → 次要卡片                   │
└────────────┴─────────────────────────────────────────────┘
```

- **側邊欄**（`AppShell`，寬 256px）：品牌 → `TargetPicker`（target 下拉、檔案數／資料夾數／容量、最近掃描狀態、根目錄；masked 不顯示根目錄）→ 6 個功能入口（瀏覽、搜尋、重複檔、變更歷史、統計與掃描、Plan）→ 底部固定說明「網頁只能查看…核准只能在主機的 CLI 執行」。帳號沒有 target 時不顯示選單。
- **頂列**：頁名、masked 標示（`badge-masked`）、唯讀標示（`badge-readonly`）、使用者與登出。頂列不放頁面專屬的操作。底色用不透明的 `--bg`：半透明時，捲動的內容會透出來。
- **分頁標題**：「頁名 · FileAtlas」；登入頁也要設定，登出後才不會留著上一頁的名稱。
- **詳情頁**（檔案、Plan）歸屬於來源選單項目（瀏覽、Plan），選單維持高亮；頁首提供「返回」。
- **切換 target**：回到瀏覽頁；所有功能頁都作用在目前 target。
- **新增選單項目**屬於功能範圍變更，需先確認。

## 5. 設計 token

所有顏色、字級、圓角、陰影都用 `app.css` 的 CSS 變數，**不在元件中寫死色碼或像素字級**。淺色與深色以 `prefers-color-scheme` 切換，兩套 token 名稱相同。

### 5.1 色彩

| token | 用途 | 淺色 | 深色 |
|-------|------|------|------|
| `--bg` | 頁面底色 | `#f5f6f8` | `#0c0e13` |
| `--surface` | 卡片、輸入框 | `#ffffff` | `#14171e` |
| `--surface-2`／`--surface-3` | 表頭、hover、次要底色／骨架 | `#f2f4f7`／`#e9ecf1` | `#1a1e27`／`#222734` |
| `--border`／`--border-strong` | 分隔線／輸入框框線 | `#e3e6eb`／`#cfd4dc` | `#262b37`／`#353b4a` |
| `--text` | 主要文字、標題 | `#111827` | `#e8eaf0` |
| `--text-2` | 表格內容、次要文字 | `#3d4655` | `#c2c7d2` |
| `--muted`／`--faint` | 說明文字與次要資訊／只用於圖示、分隔符號、裝飾（不放文字；停用欄位的文字用 `--muted`） | `#667085`／`#98a2b3` | `#8f97a8`／`#6b7385` |
| `--accent` | 主要按鈕、連結、選中狀態 | `#4f46e5` | `#8b8ff8` |
| `--accent-soft`／`--accent-ink` | 選中項目底色／其文字 | `#eef0ff`／`#3730a3` | `#23244a`／`#c7c9fd` |
| `--upgrade`／`--upgrade-hover`／`--on-upgrade` | 只給「版本與更新」的「下載並升級」與「開始升級」（`.btn-upgrade`）：黃底深色字，和其他按鈕區分。文字對比 11:1 以上；黃色和淺色底色的對比不足，所以一定要有 `--upgrade-border` 的外框（淺色 4.5:1） | `#facc15`／`#eab308`／`#1f1a05` | `#facc15`／`#fde047`／`#1f1a05` |
| `--focus` | 鍵盤焦點外框 | `#6366f1` | `#a5a8fb` |
| `--type-image`／`--type-media`／`--type-document`／`--type-archive`／`--type-code` | 容量圖的檔案類型。和 `--accent` 兩兩可分辨（一般視力 ΔE ≥ 17、紅綠色盲 ≥ 12），改任何一色都要重新驗證；其他檔案用 `--faint` | `#940e7f`／`#a61906`／`#5acaa7`／`#b0830d`／`#3f98ce` | `#c6087f`／`#b64701`／`#43b592`／`#cf8e04`／`#1972bb` |

主色目前是 indigo（`--accent`），尚未定案，定案後只改 token。圖示已定案（2026-12-25，品牌資產第四版）：深藍色多面體、青綠色路線、琥珀色定位點。品牌資產（橫式、直式、深淺色標誌）在 `docs/assets/branding/`。128px 以上由其中的 `png/transparent/icon-1024.png` 裁掉留白產生；`src/web/src/assets/icon-small.svg` 是 64px 以下的簡化版（色塊較少、路線與定位點較大、有淺色外框），用在 `brand-mark`、favicon 與系統匣。改圖後執行 `src/scripts/make_icons.py`，並 commit 產生的 `.ico`、`.bmp`、`tray.png`。

### 5.2 語意色調（tone）

狀態標籤、提示框、長條只能用以下 7 種色調，每種有 `-bg`、`-fg`、`-dot` 三個 token（`--tone-<名稱>-bg` 等），CSS class 為 `tone-<名稱>`：

| tone | 意義 | 例 |
|------|------|----|
| `success` | 已完成、正常 | 掃描成功、Plan 已執行、新增 |
| `info` | 進行中、一般資訊 | 執行中、已核准、修改、雲端佔位檔 |
| `warning` | 需要人注意，但不是錯誤 | 待核准、部分完成、可疑掃描、hash 部分比對、masked 標示、待重新檢查 |
| `danger` | 失敗、刪除、破壞性 | 失敗、刪除、remove 操作、敏感檔 |
| `accent` | 搬移、強調但中性 | 搬移、全量掃描 |
| `neutral` | 一般分類 | mkdir、一般標籤 |
| `muted` | 不再需要處理、次要 | 已拒絕、已還原、建議（僅匯出）、屬性變更、略過 |

規則：同一個狀態值在所有頁面都用同一個色調；新增狀態值時先決定它屬於哪個意義，再加進 `labels.ts`。

### 5.3 字型與字級

- 內文：`--font-sans`（系統字型，含 PingFang TC、Noto Sans TC、Microsoft JhengHei）。不得打包或載入中文字型檔。
- 等寬：`--font-mono`，用於路徑、檔名、hash、時間、指令、副檔名。
- 字級只用：`--fs-xs` 12px（輔助、表頭）、`--fs-sm` 13px（表格、說明）、`--fs-md` 14px（內文預設）、`--fs-lg` 16px（區塊標題）、`--fs-xl` 20px（頁面 h1）、`--fs-2xl` 26px（KPI 數字）。
- 數字欄位使用 `tabular-nums` 並靠右（`.num`）。

### 5.4 間距、圓角、陰影

- 間距以 4px 為單位：常用 4／8／10／12／14／16／20／24。區塊之間 16px（`.stack`）、頁面主要區塊之間 20px（`.page`）、卡片內距 16–18px。
- 圓角：`--radius-sm` 6px（標籤、小元件）、`--radius` 10px（輸入框、提示框、指令框）、`--radius-lg` 14px（卡片）；狀態標籤與 badge 用膠囊形（999px）。
- 陰影：卡片 `--shadow-sm`；浮層（手機抽屜、登入卡）`--shadow-lg`。不要用陰影區分層級以外的東西。

### 5.5 斷點

| 寬度 | 行為 |
|------|------|
| > 960px | 詳情頁「主欄＋側欄」兩欄（`.grid-main-side`） |
| ≤ 960px | 詳情頁改單欄 |
| ≤ 860px | 側邊欄變抽屜（☰ 開啟、遮罩關閉）；頂列隱藏使用者名稱與唯讀文字（`.hide-mobile`） |
| ≤ 640px | 表格轉卡片列（`.table.responsive`，以 `data-label` 顯示欄名）；KPI 固定兩欄，單數張時最後一張佔滿整列 |
| ≤ 520px | `dl` 鍵值清單改上下排列 |

設計稿與驗收至少涵蓋 1440px 與 390px 兩種寬度。

## 6. 元件

新增畫面時優先組合既有元件；需要新元件時放在 `src/web/src/components/`，並把用法補進本節。

| 元件 | 用途與規則 |
|------|-----------|
| `AppShell` | 共用框架；只有它決定版型、選單與頂列 |
| `TargetPicker` | target 切換卡；只有一個 target 時下拉停用但仍顯示 |
| `DataTable` | 所有表格。欄位以 `columns` 定義（`num` 的表頭與內容都靠右、欄名為 `#` 時手機不顯示欄名、`primary` 為手機卡片標題、`hideMobile`），儲存格內容用 `#cell-<key>` slot；危險列用 `rowClass`（例：`op-remove`） |
| `Pager` | cursor 式分頁只有「載入更多」，不做總頁數與跳頁；全部載完且有總數時顯示「已顯示全部 N 筆」 |
| `Breadcrumb` | 以 target 名稱為根，每段可點；最後一段 `aria-current="page"`；名稱用 `NameText` |
| `EntryLink` | 檔案→檔案詳情、資料夾→瀏覽；顯示後端給的名稱／路徑，不自行組字串；名稱用 `NameText` |
| `NameText` | 檔名與路徑的文字：先經過 `visible()`，再把由右至左的文字各自放進 `<bdi>`，兩個不同的路徑才不會畫成一樣。沒有外層元素，放在 `.path`、`.name-link`、`.entry-title` 裡；父元素是 flex 時要多包一層 `<span>` |
| `StatusChip` | 所有狀態標籤；只吃 `labels.ts` 的 `Label`，不在頁面中自行決定文字與色調 |
| `EmptyState` | 空狀態：圖示＋標題＋一句下一步（例「試著選擇更長的期間」） |
| `LoadingBlock` | 骨架載入（`aria-busy`）；不用整頁轉圈 |
| `ErrorState` | 錯誤訊息（`role="alert"`）＋重試按鈕；`missing`（404／422）時改顯示「找不到」與返回連結（slot），不給重試；頁面沒有自己的 h1 時加 `heading` |
| `.chip-link` | 可點的篩選標籤（連結，只改網址），目前的條件以 `aria-current="true"` 標示；例：變更歷史的類型 |
| `.segmented` | 一組互斥選項的分段按鈕，選中的以 `aria-pressed` 標示；例：key 的權限預設組合 |
| `.segmented`（連結） | 同一份資料的不同檢視方式：用連結只改網址，選中的以 `aria-current="true"` 標示；例：瀏覽頁的「清單／容量圖」（`view=map`），換資料夾時要保留 |
| `SizeMap` | 容量圖：面積代表大小，排版在 `utils/treemap.ts`。資料夾用主色；檔案依副檔名分六類（`utils/filetype.ts`），用 `--type-*` 的半透明底色加左側實色線，圖例與說明列一定要有類型的文字；不用顏色表示好壞；只有資料夾可以點。未列出的項目也要占面積，占比才正確。放不下文字的方塊在說明列顯示完整名稱，同一頁一定要有相同資料的清單 |
| `IndexNotice` | 資料時間與過期提示（D62）：只吃後端的 `index`，依 `codes` 顯示 `common.index.*`，不在前端推算是否過期；沒有狀況就不顯示。會自己好的狀況（掃描中、內容待讀）用 `alert-info`，其他用 `alert-warning`。`/ui` 由 `AppShell` 放在每頁最上方，資料由 `api/client.ts` 從每個查詢結果取出，頁面不用自己處理；計畫確認視窗放在警告區的最後 |
| `CommandBox` | 可複製的 CLI 指令；網頁對寫入操作唯一的「行動呼籲」形式 |
| `Msg` | 介面文字中的反引號、粗體與連結轉成對應標籤，取代 `v-html`；後端給 agent 的說明（`next_step`）固定為繁中，不直接顯示 |
| `Icon` | 24×24 線條圖示（stroke 1.8、圓角端點），路徑寫在元件內；新增圖示請維持同樣風格，不引入圖示套件 |

### 6.1 按鈕

- `btn`（主要，一個區塊最多一個）、`btn-secondary`（次要）、`btn-ghost`（工具列、登出等低強調）、`btn-sm`、`btn-icon`（必須有 `aria-label`）。
- 允許的按鈕只有：登入、登出、開關選單、搜尋、展開條件、清除條件、載入更多、重試、複製。新增按鈕前確認它不會寫入任何東西，並更新 `src/tests/e2e/test_ui_e2e.py` 的允許清單。

### 6.2 表單

- 唯一的表單是搜尋（`form role="search"`，送出只改網址）。欄位一律有 `<label>`（可用 `.sr-only` 隱藏）。
- 不能用的欄位（masked 下的檔名／內文）以 `disabled`＋placeholder 說明原因，並在下方提示框解釋；不要直接隱藏，讓使用者知道功能存在但受限。

### 6.3 提示框

`alert-info`（操作說明，例：核准要在 CLI）、`alert-warning`（masked 限制）、`alert-danger`（敏感檔、remove）、`alert-neutral`（固定聲明，例：不提供內容、預覽或下載）。一個頁面最多兩個提示框，放在相關內容的正上方；框架顯示的 `IndexNotice` 不計入。

## 7. 狀態詞彙

`src/web/src/utils/labels.ts` 是**唯一來源**；頁面不得自行翻譯列舉值。目前對照：

- **變更類型**：added 新增（success）、modified 修改（info）、moved 搬移（accent）、deleted 刪除（danger）、quarantined 移入隔離區（danger）、meta_changed 屬性（muted）；同一個資料夾內的搬移（後端的 `renamed`）顯示為改名（info），一律用 `changeLabel()`
- **搬移判定**：inode 依 inode 判定、hash 依 hash 判定、parent 隨上層資料夾搬移（皆 muted，顯示在路徑後的括號）
- **Plan 狀態**：suggested 建議（僅匯出）、pending_approval 待核准、approved 已核准、rejected 已拒絕、executing 執行中、succeeded 已執行、failed 失敗、partially_done 部分完成、undone 已還原
- **Plan 操作**：mkdir 建立資料夾、move 搬移、rename 改名、remove 移除（入隔離區）、replace 取代既有檔案（warning，附加標籤）；`permanent` 為真時是「永久刪除（無法復原）」，一律用 `opKey()`
- **操作狀態**：pending 待執行、running 執行中、done 完成、failed 失敗、skipped 略過、undone 已還原
- **Plan 模式**：observe（僅匯出腳本）、organize（mkdir／move／rename）、full（含 remove）、custom 自訂權限
- **擷取特徵**：分組與欄位名稱用 `FEATURE_GROUP`、`FEATURE_FIELD`，值用 `featureValue()`（布林顯示是／否）
- **稽核動作**：`auditTool()` 顯示中文，原始名稱放在下方小字（篩選欄位比對的是原始名稱）
- **掃描狀態**：queued 排隊中、deferred 延後、running 執行中、succeeded 成功、failed 失敗、suspicious 可疑（待確認）、skipped 略過
- **掃描模式**：list 只列清單、incremental 增量、full 全量；**觸發**：cron 排程、manual 手動、executor Plan 執行後、agent、catchup 補上錯過的排程
- **檔案標記**：敏感檔（danger＋鎖頭）、雲端佔位檔（info＋雲）、待重新檢查（warning＋重新整理）、hash 部分（warning）
- **設定 App（M15b）**：移除權限 none 不可移除（muted）、safe 安全移除（warning）、permanent 永久移除（danger）；權限組合 observe（muted）、organize（info）、full（warning）、custom 自訂（accent）；顯示 clear 真實檔名（neutral）、masked（warning）；key 有效（success）／已停用（warning）／已撤銷（muted）；audit 結果 ok 成功（success）、unauthorized 驗證失敗（danger）、forbidden 權限不足（warning）、bad_request 參數錯誤（warning）、not_found 找不到（muted）、error 錯誤（danger）、cancelled 已取消（muted）；audit 來源 REST／MCP／網頁（neutral）、CLI／設定 App（accent）、Executor（info）

未知的值以原文＋muted 顯示（`label()` 的預設），不要讓畫面壞掉。

## 8. 文案

多語言（D49，寫法見 `docs/architecture.md` §15.9）：

- 用 `t('ui.browse.title')`；句子裡有程式碼、粗體或連結時用 `<Msg k="…">`。一句話一個 key，不要拼接片段：各語言的語序不同。
- 數量用 `t(key, { count })`，文字寫 `{n}`；英文寫成「單數 | 複數」。
- 模組層級的常數只存 key，顯示時才呼叫 `t()`，否則切換語言時不會更新。
- 狀態詞彙的文字在 `common.labels.*`，色調在 `labels.ts`。
- 語言選單用 `LanguageSelect.vue`，語言名稱用該語言自己的寫法。

以下是原文（繁體中文）的規則，其他語言的語氣與術語比照：

- 繁體中文、台灣用語；全形標點（，。：；（）「」），中英文之間不強制加空格，但英文術語前後保留原本的空格（例：`masked 模式`）。
- 產品術語保留英文：target、Plan、masked、clear、hash、MIME、observe／organize／full；指令與參數用 `code`。
- 檔名與路徑用 `NameText`（內含 `visible()`）：控制字元、改變書寫方向與看不見的字元，以及每一段開頭、結尾與連續的空白（含全形空格）寫成 `<U+202E>` 這樣的代碼；有作用的 emoji 樣式與組合、一般多語文字不變。標題、錯誤訊息用 `visible(text, true)`，多行文字用 `visibleLines()`：不標空白，並加 `.prewrap`。只用在顯示，連結與查詢要用原值。規則與後端 `services/shaping.py` 相同，要一起改，兩邊共用 `src/tests/data/visible_cases.json`；計畫確認視窗的資料已由後端處理。
- 登出只有在伺服器確認（或回 401）後才顯示「已登出」；失敗時留在原畫面，用 `alert-danger` 說明仍然是登入狀態。
- 其他分頁登出、換帳號或閒置時，頁面自動回到登入頁；頁面的 key 只能經 `api/key.ts` 存取，不放進網址。
- 語氣直述、簡短，說明「為什麼不能」與「要去哪裡做」：例「核准、拒絕、執行、還原都要在主機上用 CLI」，不寫「抱歉」。
- 錯誤訊息直接顯示後端的 `detail`（登入失敗不區分帳號或密碼錯誤，由後端保證）；連不上服務與登入逾時由 `api/client.ts` 給中文說明，不顯示瀏覽器的英文訊息。登入逾時、已登出是說明，用 `alert-neutral`，不是錯誤。
- 數字：千分位（`formatNumber`）；容量用二進位單位 B／KB／MB／GB／TB（`formatBytes`，小於 10 保留一位小數）；時間 `YYYY-MM-DD HH:mm`（使用者本地時區，`formatTime`）；「多久以前」用 `formatRelative`（剛剛／N 分鐘前／N 小時前／N 天前，超過 30 天改顯示日期）。
- 量詞：「N 檔」「N 夾」「N 筆」「N 份」「N 項」；完整句子可寫「N 個檔案」（與 CLI 的確認訊息一致）。

## 9. masked 模式

- 頂列固定顯示 `badge-masked`「masked：名稱皆為假名」（手機只顯示圖示，保留 `sr-only` 文字）。
- 所有名稱、路徑、標題都直接顯示後端給的值（假名如 `d_XXXX`、`f_XXXX.pdf`）；前端不做任何對照、快取或推測。
- 不可用的功能：依檔名／內文搜尋、依名稱／路徑排序 → 欄位停用並說明；Plan 標題與理由顯示後端的「(masked)」並以 muted 呈現；搬移紀錄只顯示目前的假名路徑；標籤只有依副檔名產生的。
- target 卡不顯示根目錄路徑（後端也不回傳）。
- 驗收：`src/tests/e2e/test_ui_e2e.py::test_masked_dom_has_no_real_names` 必須通過；新增頁面時把它加進該測試的頁面清單。

## 10. 深色模式與響應式

- 每個新元件都要在淺色與深色下檢查對比；只用 token，深色自然成立。
- 不依賴 hover 才能看到的資訊（手機沒有 hover）；`title` 只能是補充。
- 長路徑在 390px 寬度下必須可完整閱讀（換行而非溢出）；頁面不得產生水平捲動，寬表格只在 `.table-wrap` 內捲動或轉卡片。

## 11. 無障礙（目標 WCAG 2.2 AA）

- 文字對比至少 4.5:1（大字 3:1）。目前實測：7 種色調的 `-fg` 對 `-bg` 在淺色為 5.4～9.2:1、深色為 7.1～10.5:1；`--muted` 對頁面底色 4.6:1（淺）／6.1:1（深）；主要按鈕 6.3:1（淺）／6.8:1（深）。
- `--faint` 對比只有 2.6:1（淺）／3.8:1（深），**只能用於圖示、分隔符號與裝飾**，任何文字（含停用欄位、placeholder、時間、數字、「—」）一律用 `--muted`。`--muted` 在 `--surface-3`（淺色）上只有 4.2:1，不要把次要文字放在 `--surface-3` 底色上。
- 所有互動元素可用鍵盤操作，焦點以 `--focus` 外框顯示（`:focus-visible`），不要移除外框。
- 「跳到主要內容」連結保留；主選單 `aria-label="主選單"`，目前頁面 `aria-current="page"`。
- 錯誤訊息 `role="alert"`；載入中 `aria-busy="true"`＋`role="status"` 的隱藏文字。
- 每頁都有一個 h1。框架的焦點由 `composables/useShellFocus.ts` 處理（`/ui` 與設定 App 共用）：手機選單開啟時焦點移到第一個選項並鎖在選單內、Esc 關閉並還給按鈕；換頁後焦點移到 h1；同一頁只換篩選條件時焦點留在原控制項，所以**篩選用的控制項要有固定的 `id`**。
- 純圖示按鈕必須有 `aria-label`；裝飾圖示 `aria-hidden="true"`。
- 表格有 `caption`（可 `sr-only`）與 `scope="col"` 的表頭。
- 尊重 `prefers-reduced-motion`（已全域關閉動畫）。

## 12. 新增或修改畫面的檢查清單

- [ ] 沒有新增任何寫入入口；新按鈕已列入 E2E 允許清單且確實不寫入
- [ ] 只用 `/ui/api/*` 既有回傳欄位；需要新欄位已先提出
- [ ] 沒有 `v-html`／`innerHTML`／inline style 屬性／外部資源；`npm run lint` 通過
- [ ] 顏色、字級、圓角都用 token；狀態用 `StatusChip`＋`labels.ts`
- [ ] 有載入、空、錯誤三態
- [ ] masked 帳號下檢查過，必要時更新 E2E 頁面清單
- [ ] 1440px／390px × 淺色／深色 都看過；長路徑、emoji 檔名不破版
- [ ] 鍵盤可操作、圖示按鈕有標籤
- [ ] `npm run typecheck`、`npm test`、`npm run build` 通過，原始碼與 `src/fileatlas/ui/static/` 產物在同一個 commit
- [ ] `uv run pytest src/tests/integration/test_web_ui.py` 與 `-m e2e src/tests/e2e` 通過

## 13. 修改本準則

- 準則跟著實作走：改了 token、元件或規則，同一個 commit 更新本檔，並在 `DEVLOG.md` 記錄。
- 牽涉 §2 硬性限制的改動，必須先改 `CLAUDE.md`／`docs/architecture.md` 並經專案擁有者同意，本檔不能單獨放寬。
- 尚待專案擁有者決定、決定後要回填本檔的事項：主色、使用者分類與使用頻率。

## 14. 本機設定 App（M15b，D43）

`fileatlas app` 的設定視窗（`src/web/app.html`、`src/web/src/settings/`，產物在 `src/fileatlas/app/static`）。它**不是** `/ui`：只在本機、由管理端點 `src/fileatlas/app/server.py` 提供，所以 §2 的「全站唯讀」不適用；其餘規則（CSP、不載入外部資源、禁止 `v-html`、token、元件、文案、無障礙、三態）全部照舊。

- **功能範圍固定**：資料夾（新增、修改、停用、立即掃描；D45）、服務（常駐／臨時切換）、API key（建立、修改 rename／remove／顯示與白名單、重新產生、停用／啟用、撤銷）、agent 紀錄（每頁 50 筆，預設只看 REST 與 MCP；篩選、匯出 CSV）、使用教學（設定步驟與進度、各 agent 的連線設定（預設網址，可切換 stdio）、選用的 skill、計畫的核准指令；只有說明，不能在這裡核准）、設定（語言、登入時自動啟動、埠、區域網路、服務與紀錄；D53）。不得加入核准／拒絕／執行／還原 Plan、purge、立即全量掃描、檔案內容、開啟永久移除；新增頁面或功能要先和專案擁有者確認（`CLAUDE.md` 禁止事項）
- **版型**：與 `AppShell` 相同的側邊欄＋頂列，但用自己的 `SettingsApp.vue`（7 個選單項目、頂列顯示「本機設定」），不共用 `/ui` 的 session、`TargetPicker` 或登入頁；側邊欄底部要說明核准在另外跳出的確認視窗
- **視窗按鈕**（`components/WindowControls.vue`，D57）：Windows 的設定視窗沒有標題列，頂列（含側邊欄上方）用來拖曳，右側放最小化、最大化、關閉。用一般的 `btn btn-ghost btn-icon`，和商標、頂列標題在同一條中線；圖示右緣對齊內容右緣。頂列新增連結、按鈕以外的可操作元件時，要加 `app-region: no-drag`，否則點不到。瀏覽器模式不顯示；相關樣式都在 `.own-title-bar` 底下
- **常駐狀態**：系統回報的狀態（`Running`、`active` 等）用 `ServiceView.vue` 的 `RESIDENT` 對應成介面文字；常駐關閉時顯示「未開啟」，不寫「沒有安裝」，以免誤會成 FileAtlas 沒裝好
- **API**：只用 `src/settings/api.ts`（同源、POST 帶 `X-FileAtlas-App: 1`）；錯誤沿用 `HttpError`，直接顯示後端的 `detail`
- **寫入按鈕**：主要動作用 `btn`（建立 key、儲存）；破壞性或可逆的動作用 `btn-secondary`／`btn-ghost`（修改、重新產生、停用、撤銷）。撤銷與重新產生要兩步：先按一次顯示後果，再出現「確定…」與「取消」；停用可以恢復，不用再問；不用瀏覽器的 `confirm()`
- **key 明文**：只在建立與重新產生後以 `.secret` 區塊顯示一次，搭配 `alert-warning` 說明關掉後無法再看，並提供複製；不寫進網址、紀錄或 localStorage
- **實際權限**：資料夾上限比 key 嚴格時，key 清單與表單都要指出是哪個資料夾、實際權限是什麼、到哪裡修改
- **agent 紀錄**：「API key」與「操作者」分開；只看 agent 的呼叫時不顯示「操作者」；紀錄帶有計畫編號時，說明欄先寫「Plan #編號」
- **開關**（`components/ToggleSwitch.vue`，`.switch`）：持續性的開／關狀態（常駐、臨時、開放區域網路）用開關，不用按鈕。狀態只由後端回傳的資料決定，操作失敗要回到原位；旁邊顯示「已開啟／已關閉」，不能只靠顏色
- **服務狀態**：開啟服務後每秒更新一次，不等啟動要求結束；開關停用時，原因寫在同一張卡片。連線資訊的 MCP 端點用 `CommandBox` 提供複製；開放區域網路時另列其他電腦要用的網址
- **永久移除要多確認一次**：key 變成永久移除時，第一次送出只顯示確認區塊（主要按鈕是「改用安全移除」），按「確定允許永久刪除」才儲存；後端以 `confirm_permanent` 檢查，不能只靠畫面。原本就是永久移除的 key 改其他設定時不再問
- **服務頁**：先用 `/service` 顯示不必等的內容，狀態由較慢的 `/status` 補上；還沒查到前顯示「確認中」、不顯示開關。啟動期間每秒查一次、平時每 10 秒更新；埠的文字要說明是「服務正在使用」，不要寫成像被別的程式占用
- **設定頁**：「登入時自動啟動」、埠、「從其他電腦連線」各一張卡片，其餘在「服務與紀錄」一張表單、一次儲存。自動啟動就是常駐，狀態一律取自 `/status`，不另外記錄。切換開關會重新載入資料，填到一半的表單要保留。開放區域網路是危險動作：用開關，打開時先顯示確認區塊、開關維持關閉（主要按鈕是「維持只限這台電腦」），後端以 `confirm` 檢查；改回只限這台電腦不用再問
- **資料夾頁**：權限用一般說法，設定值放括號（`FOLDER_LEVEL`）；位置有風險與開啟自動核准時後端回 428（`HttpError.confirm` 說明是哪一種），畫面顯示確認區塊，主要按鈕是「返回修改」；內容改了就要重新確認。排程用「每天／每週＋時間」，看不懂的 cron 顯示原文、不翻譯（後端的數字 0 是星期一）。設定檔不能修改時停用按鈕，原因寫在清單上方
- **收合的進階設定**（`details.more`）：少用的項目放這裡，預設收合；資料夾表單在 `components/FolderOptions.vue`。表單要以 `@invalid.capture` 展開填錯的那一區，否則按儲存會像沒有反應。只送出改過的項目（`settings/options.ts` 的 `changed`）
- **規則清單**（`components/RuleList.vue`，`.rule`）：自動標籤與可被取代的檔案共用；整列空白的規則不送出
- **視窗關到系統匣**：頁面不會重新載入，也收不到 `visibilitychange`；用 `settings/away.ts` 的 `away` 判斷。關閉時清掉成功訊息、暫停定期查詢，重新打開時馬上更新
- **長表單的結果**：錯誤放在按鈕旁，或把訊息捲到看得見的位置；不能只出現在頁首
- **使用教學頁**：「連接 agent」只看 agent（REST、MCP）的成功呼叫，設定 App 自己的操作不算；連線設定由 `src/settings/connect.ts` 產生，格式要和 `docs/usage.md` 一致；改格式時要用該 agent 的 CLI 實際加入並連線。剛建立 key 時，同一份設定（`components/ConnectGuide.vue`）會帶入明文，關閉後就消失。「避免 agent 繞過 FileAtlas」要說清楚隱藏位置不等於擋住存取，步驟與 `docs/usage.md` 一致
- **關於頁**：簡介、試用提醒、目前版本、作者與授權。版本取自 `/update`（只讀狀態，不連線），不寫在前端；查不到時其他資訊照常顯示。專案頁由後端以固定網址開啟（`/open-project`），前端不傳網址。檢查更新仍只在「設定」頁
- **`CommandBox`**：指令太長時換行，要看得到全文；設定檔內容等長文字只捲動文字，複製按鈕固定在右上角；設定檔內容或文字用 `config`，不顯示 `$`
- **建立 key**：target 不預設成「全部」，要使用者自己選；「可以觸發掃描」屬於權限區
- **白名單目錄樹**（`components/ScopeNode.vue`）：`.scope-box` 內的 `.scope-tree`，展開時才向後端讀子資料夾；勾選上層後，子資料夾顯示為已勾選且停用（代表已涵蓋）；沒有子資料夾的列以 `.scope-spacer`（與 `.btn-icon` 同寬 36px）對齊
- **表單**：`fieldset`＋`legend.label` 分組（全域已移除瀏覽器預設框線）；核取方塊用 `.check`；危險選項（永久移除）旁邊一律放 `alert-danger` 說明前提與 CLI 確認
- **新增的共用項目**：`Icon` 的 `chevronDown`；`app.css` 的 `.scope-*`、`.check`、`.input-action`（輸入框＋按鈕）、`textarea.input`（一行一個的清單）、`.secret`、`fieldset`／`legend` 重設；`labels.ts` 的 `REMOVE_LEVEL`、`KEY_PRESET`、`DISPLAY_MODE`、`KEY_STATE`、`FOLDER_LEVEL`、`FOLDER_STATE`、`AUDIT_STATUS`、`AUDIT_INTERFACE`
- **建置**：`npm run build` 同時建置 `/ui` 與設定 App（`vite.app.config.ts`）；兩份產物與原始碼放在同一個 commit
- **版本與更新**（`components/UpdateCard.vue`，D58）：開啟頁面不連線，按「檢查更新」才連；升級前在卡片底部說明會中斷什麼、什麼會保留，再按「開始升級」；這兩個升級按鈕用 `.btn-upgrade`（黃色）。下載進度用原生 `progress.progress`；檢查失敗時不能顯示「已經是最新版本」。不是 Windows 安裝版時只給「開啟下載頁」
- **驗收**：`src/tests/integration/test_app_admin.py`（本機限定、一次性 token、CSRF、audit、沒有核准等路由）；畫面以 `fileatlas app --browser` 在 1440px／390px、淺色／深色檢查

## 15. 計畫確認視窗（D54）

`settings/views/ApprovalView.vue`：由服務開啟、置頂的獨立視窗，網址是 `#/approve`，由 `settings/main.ts` 單獨掛載，沒有選單，也不能換到設定。規則：

- 第一眼要看到：會動到幾個檔案、多大、能不能還原；下面是完整操作清單，在自己的框內捲動（`.approve-ops`），按鈕固定在底部（`.approve-bar`）
- 順序固定：計畫編號與名稱（`.approve-title`）在最上面，按下同意前要知道是哪一份；接著是系統計算的操作摘要（`.approve-summary`）與警告，再來才是 agent 的說明（`.approve-note`，沒有說明時不顯示）與清單。名稱與說明都是 agent 寫的，都要標明是 AI 寫的，高度也有限制（名稱最多兩行；說明用 `.approve-note-text`，超出時可捲動，按「顯示完整說明」展開），不能冒充系統的訊息，也不能把警告或清單推到畫面外。數量、大小與清單由系統計算，不採用 agent 的說法
- 移除資料夾時，移入隔離區的警告要說明沒有被索引的內容也會一起移動
- 取消部分步驟（D64）：兩步以上才有勾選框，含永久刪除時沒有。沒有勾選的列用 `.op-off`（`--muted` 加刪除線），因為別的步驟取消而做不了的列停用勾選並寫明需要哪一步。數量、警告與連帶取消都用後端的結果，不在前端推算；還沒收到這次勾選的結果時「同意執行」無效。全部取消時也無效。masked 的計畫中，不能單獨取消的步驟（後端的 `locked`）停用勾選並顯示說明；`whole` 為真時不顯示勾選框，只能拒絕，提示改按「拒絕」。執行後寫出有幾個沒有執行，不能只說已完成
- 主要按鈕「同意執行」（`.btn`）、次要按鈕「拒絕」；滑鼠按一次就生效，不再多問，因為整個視窗就是確認
- 防止誤觸：開啟時焦點放在標題；出現 1 秒內按鈕無效；鍵盤觸發（`detail` 為 0）要先勾選「我看過了」
- 含永久刪除時沒有核准按鈕，只用 `CommandBox` 給指令；檔案已變動時停用核准並說明原因
- 核准後在同一個畫面顯示執行結果與還原方式，成功時倒數 5 秒自動關閉（還有別份計畫就換下一份），失敗時不自動關閉；「拒絕」等於關閉，不顯示結果頁，拒絕失敗時才留著
- 沒有標題列、大小固定（D57）：最上面的 `.approve-head` 用來拖曳，裡面不放按鈕；清單（`.approve-list`）填滿中間並自己捲動，展開說明後才整頁捲動，不能出現橫向捲軸。每一種畫面都要有「拒絕」或「關閉」，否則視窗關不掉；含永久刪除時兩個都要有
- 驗收：`src/tests/integration/test_approvals.py`、`ApprovalView.test.ts`；畫面以 `serve` 加上實際提出的計畫檢查
- 換成另一份計畫時，整頁、操作清單與說明都回到最上方；其他等待中的計畫放在 `.approve-others`（高度有限制、自己捲動）。來源與目的地各自一個 `.path`，中間用 `.arrow`。
