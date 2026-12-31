# FileAtlas

[English](README.md) | **繁體中文** | [简体中文](README.zh-Hans.md) | [日本語](README.ja.md)

> 目錄測繪與索引系統：定時掃描指定資料夾，把目錄結構與檔案特徵存入資料庫，讓 AI agent 只透過查詢索引理解與管理檔案

![type](https://img.shields.io/badge/type-software-blue) [![version](https://img.shields.io/badge/version-0.1.2-green)](https://github.com/HoDZadkiel/FileAtlas/releases) ![license](https://img.shields.io/badge/license-Apache--2.0-lightgrey)

![系統架構](docs/images/architecture.svg)

流程圖：[掃描](docs/images/scan-flow.svg) · [查詢](docs/images/query-flow.svg) · [變更計畫](docs/images/plan-flow.svg)

> [!WARNING]
> **0.1.2 仍在試用階段，可能有尚未發現的問題。**
>
> - **先用小資料夾試用**：選一個檔案不多、內容不重要的資料夾。
> - **不要指定整顆磁碟或大範圍的資料夾**：例如整個 `C:/`、`D:/`、使用者資料夾、系統資料夾或整個 NAS 共享。
> - **先備份**：重要的檔案要另外保留一份備份，不要只依賴 FileAtlas 的還原功能。
> - **維持預設權限**：預設只能查詢與提出建議，不會更動檔案。試用期間不要開啟永久移除。
>
> 本軟體依 Apache License 2.0 按「現狀」提供，不附任何保證。在法律允許的範圍內，作者不對使用本軟體造成的檔案遺失、損壞或其他損失負責。

## 特色

- **agent 不碰檔案系統**：掃描器唯讀走訪目錄，agent 只能查詢索引，安全、省資源、可追溯
- **增量掃描與變更歷史**：依排程偵測新增、修改、搬移與刪除，搬移的檔案不重讀；可隨時查詢「這段時間變了什麼」
- **特徵擷取與搜尋**：mime、hash、重複檔、規則標籤，以及 txt／md／PDF／Office 內文的全文搜尋（內文只留在索引，不會回傳）
- **變更只能提 Plan**：agent 提出計畫，由你匯出腳本自行執行，或在跳出的確認視窗（沒有桌面時用 `fileatlas plan watch`）核准後由 Executor 執行；每步可 undo，`remove` 只移入 `.fileatlasdelete`；想省略逐份核准時可在設定關閉詢問；永久刪除預設關閉，開啟後每份 Plan 都要在 CLI 輸入確認字串
- **REST、MCP 與唯讀網頁**：同一套 service layer，每次查詢都經 API key 驗證並寫入 audit log；masked 模式下不外洩真實檔名與路徑
- **細分權限**：API key 可分別開關改名與移除（不可／安全／永久），並限定 target 內的目錄白名單；`fileatlas audit list` 查 agent 的每次呼叫與 Executor 的每一步
- **跨平台**：Windows、Linux 可原生執行，不依賴 Docker；Linux 另有 Docker compose；NAS 共享由使用者自行掛載到電腦後掃描

```mermaid
flowchart LR
  D[(被管理目錄)] -->|唯讀| S[Surveyor<br/>定時掃描]
  S --> E[Extractors<br/>特徵擷取]
  E --> DB[(SQLite / PostgreSQL)]
  DB --> SV[Service layer<br/>驗證 + audit log]
  SV --> API[REST API]
  SV --> MCP[MCP server]
  SV --> UI[唯讀網頁 /ui]
  MCP -->|propose_plan| P[Plan]
  P -->|人工核准| X[Executor]
  X -->|寫入| D
```

## 快速開始

從 [GitHub Releases](https://github.com/HoDZadkiel/FileAtlas/releases) 下載：

| 檔案 | 適合 |
|------|------|
| `fileatlas-0.1.2-windows-x64-setup.exe` | Windows 一般使用，安裝給目前的使用者 |
| `fileatlas-0.1.2-windows-x64.zip` | Windows 免安裝版 |
| `fileatlas-0.1.2-linux-x64.tar.gz` | Linux 免安裝版（x64、glibc 2.28 以上） |

同一頁的 `SHA256SUMS.txt` 是各檔案的 SHA-256 檢查碼。這一版的變更與升級方式見 [0.1.2 發行說明](docs/release-notes-0.1.2.md)，第一次安裝的步驟見 [0.1.0 發行說明](docs/release-notes-0.1.0.md)。

**Windows 安裝版**：執行 `setup.exe`，不需要系統管理員。執行檔沒有程式碼簽章，出現 SmartScreen 警告時選「其他資訊 → 仍要執行」。從「應用程式與功能」移除，移除時會詢問是否刪除資料。詳見 [docs/usage.md](docs/usage.md#windows-安裝版)。

**Windows 免安裝版**：把 zip 解壓到只有你能修改的位置（例如 `%LOCALAPPDATA%\Programs` 底下；不要用 `C:\` 底下新建的資料夾，其他帳號預設可以修改），設定與資料都放在該資料夾內（攜帶模式）。下載後先在 PowerShell 執行 `Get-ChildItem <解壓資料夾> -Recurse | Unblock-File`（執行檔沒有程式碼簽章；只在 SmartScreen 選「仍要執行」時，設定視窗無法開啟）。步驟見 [docs/usage.md 的 Windows 免安裝版](docs/usage.md#windows-免安裝版)。

**Linux 免安裝版**：解壓後即可執行，不需要 Docker 或 Python；不支援 Alpine 與 ARM。步驟見 [docs/usage.md 的 Linux 免安裝版](docs/usage.md#linux-免安裝版)。

**macOS**：目前沒有提供下載檔，請在原始碼資料夾執行 `uv tool install --python 3.12 ".[app]"` 安裝；尚未在實機完整驗收。掃描「文件」「桌面」、iCloud 等受保護位置前要先在「完整磁碟取用權限」授權。步驟見 [docs/usage.md 的 macOS 版](docs/usage.md#macos-版)。

**從原始碼執行**：需要 Python 3.12+ 與 [uv](https://docs.astral.sh/uv/)。專案放在 Nextcloud / OneDrive 等同步目錄時，虛擬環境要放在外面。

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\fileatlas"   # Linux: export UV_PROJECT_ENVIRONMENT=~/.venvs/fileatlas
uv sync --python 3.12
copy config\fileatlas.example.yaml <使用者設定目錄>\fileatlas.yaml   # 編輯 targets；或以 -c / FILEATLAS_CONFIG 指定
uv run fileatlas db migrate
uv run fileatlas targets sync
uv run fileatlas scan <target>
```

接著給 agent 一把 API key 並啟動服務：

```powershell
uv run fileatlas apikey create --name claude-desktop --targets <target> --display masked   # 明文只顯示一次
uv run fileatlas serve      # REST + MCP + 唯讀網頁，http://127.0.0.1:8765（/ui 為網頁、/mcp 為 MCP）
```

### 交給 AI agent 安裝

把下面這段貼給可以執行指令的 agent（例如 Claude Code、Codex）。它會先請你確認免責說明並選擇資料夾，你同意後再自動安裝、掃描與連線。API key 只有查詢與提建議的權限，不會顯示在對話裡。

```text
請依照 https://github.com/HoDZadkiel/FileAtlas 的 docs/agent-setup.md，在這台電腦安裝並設定 FileAtlas。
先完整讀完那份文件，照「必須遵守」與步驟順序執行；在我回答步驟 1 的問題之前，不要安裝或建立任何東西。
連線後，把 FileAtlas 的 skill 加到你自己的 skills 資料夾，之後列出、搜尋或整理檔案時優先使用 FileAtlas。
讀不到網頁時，用 git clone 取得原始碼後再讀；仍然讀不到就告訴我，不要自行猜測步驟。
```

步驟內容見 [docs/agent-setup.md](docs/agent-setup.md)。

沒有現成資料可試？`uv run python src/scripts/playground.py --serve` 會在 `src/sandbox/playground/` 建好假資料、設定檔、API key 與網頁帳號並啟動服務，憑證寫在該目錄的 `credentials.env`。

> [!WARNING]
> 一般的移除只會把檔案搬進 `.fileatlasdelete`，可以還原。真正刪除、無法復原的只有兩種：人工執行的 `fileatlas quarantine purge`，以及預設關閉的[永久移除](docs/usage.md#永久移除)——每份 Plan 都要在 CLI 核准並輸入 `DELETE <數量>`。

完整指令（MCP 接入設定、Plan 流程、隔離區、排程、網頁帳號、Docker、profile）見 [docs/usage.md](docs/usage.md)。

## 專案結構

```
FileAtlas/
├── src/
│   ├── fileatlas/   # Python 套件本體
│   ├── web/         # 網頁前端原始碼（Vue 3）
│   ├── tests/       # 測試
│   └── scripts/     # 開發輔助腳本
├── config/          # 設定檔範例（不放機密）
├── migrations/      # Alembic migration
├── deploy/          # Dockerfile、docker compose、PyInstaller 與 Inno Setup 打包
└── docs/            # 設計文件、使用手冊
```

## Roadmap

0.1.2 包含 M1～M17 的功能（M6b、M6c 暫緩，M11 已取消）。部分平台與 NAS 的實機驗收還在進行，待辦見 [todo.md](todo.md)。

- [x] M1–M5：骨架、Extractor、REST／MCP、Plan、Executor 與隔離區、serve／metrics／部署檔
- [x] M6a：標籤與全文搜尋
- [x] M7：Executor 安全強化
- [x] M8：唯讀網頁介面
- [x] M9：網頁前端改用 Vue 3 + Vite + TypeScript
- [x] M10：部署共通基礎（`exec_root` 讀寫分離、部署 profile、內建排除）
- [x] M12：共享儲存的穩健性與 Executor 安全
- [x] M13：Windows 免安裝 exe（PyInstaller、攜帶模式、`fileatlas service` 背景常駐）
- [x] M14：macOS 原生（launchd 常駐、Apple Silicon 打包、TCC 指南）
- [x] M15a：Agent 權限（常駐／臨時模式、權限細分、目錄白名單、`.fileatlasdelete`、永久移除、agent 紀錄）
- [x] M15b：本機設定 App（`fileatlas app`：服務模式、API key 權限、白名單勾選、agent 紀錄；pywebview＋現有 Vue）
- [x] M16：Windows 安裝程式（Inno Setup；移除時清除排程工作與系統匣設定，資料詢問後才刪）
- [x] M17：在設定 App 管理掃描資料夾（新增、修改、停用、排程、權限上限、立即掃描；直接修改 YAML 並保留註解，服務自動套用）
- [ ] M6b／M6c：LLM 摘要與標籤、embedding 語意搜尋（暫緩）

各里程碑細節見 [docs/architecture.md](docs/architecture.md)。

## 文件

| 文件 | 內容 |
|------|------|
| [docs/usage.md](docs/usage.md) | 使用手冊與開發指南 |
| [docs/agent-setup.md](docs/agent-setup.md) | 給 AI agent 執行的部署步驟 |
| [docs/nas-mount.md](docs/nas-mount.md) | NAS 共享掛載指南與實機驗收清單 |
| [docs/architecture.html](docs/architecture.html) | 架構與工作流程（含圖，給人看） |
| [docs/architecture.md](docs/architecture.md) | 架構、設計決策 D1~D61（正式依據） |
| [docs/ui-guidelines.md](docs/ui-guidelines.md) | 網頁介面設計規範 |
| [docs/package-research.html](docs/package-research.html) | 套件調研與跨平台選型 |
| [CLAUDE.md](CLAUDE.md) | 給 AI agent 的專案級指示 |

## 授權

[Apache License 2.0](LICENSE)
