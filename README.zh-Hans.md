# FileAtlas

[English](README.md) | [繁體中文](README.zh-Hant.md) | **简体中文** | [日本語](README.ja.md)

> 目录测绘与索引系统：定时扫描指定文件夹，把目录结构与文件特征存入数据库，让 AI agent 只通过查询索引来理解与管理文件

![type](https://img.shields.io/badge/type-software-blue) [![version](https://img.shields.io/badge/version-0.1.2-green)](https://github.com/HoDZadkiel/FileAtlas/releases) ![license](https://img.shields.io/badge/license-Apache--2.0-lightgrey)

![系统架构](docs/images/architecture.zh-Hans.svg)

流程图：[扫描](docs/images/scan-flow.zh-Hans.svg) · [查询](docs/images/query-flow.zh-Hans.svg) · [变更计划](docs/images/plan-flow.zh-Hans.svg)

> [!WARNING]
> **0.1.2 仍处于试用阶段，可能有尚未发现的问题。**
>
> - **先用小文件夹试用**：选一个文件不多、内容不重要的文件夹。
> - **不要指定整个磁盘或大范围的文件夹**：例如整个 `C:/`、`D:/`、用户文件夹、系统文件夹或整个 NAS 共享。
> - **先备份**：重要的文件请另外保留备份，不要只依赖 FileAtlas 的还原功能。
> - **保持默认权限**：默认只能查询与提出建议，不会改动文件。试用期间不要开启永久移除。
>
> 本软件依 Apache License 2.0 按“现状”提供，不附任何保证。在法律允许的范围内，作者不对使用本软件造成的文件丢失、损坏或其他损失负责。

## 特色

- **agent 不碰文件系统**：扫描器以只读方式遍历目录，agent 只能查询索引，安全、省资源、可追溯
- **增量扫描与变更历史**：按计划时间检测新增、修改、移动与删除，移动的文件不重读；可随时查询“这段时间变了什么”
- **特征提取与搜索**：mime、hash、重复文件、规则标签，以及 txt／md／PDF／Office 正文的全文搜索（正文只留在索引，不会返回）
- **变更只能提 Plan**：agent 提出计划，由你导出脚本自行执行，或在弹出的确认窗口（没有桌面时用 `fileatlas plan watch`）批准后由 Executor 执行；每步可 undo，`remove` 只移入 `.fileatlasdelete`；想省略逐份批准时可在设置中关闭询问；永久删除默认关闭，开启后每份 Plan 都要在 CLI 输入确认字符串
- **REST、MCP 与只读网页**：同一套 service layer，每次查询都经 API key 验证并写入 audit log；masked 模式下不会泄露真实文件名与路径
- **细分权限**：API key 可分别设置重命名与移除（不可／安全／永久），并限定 target 内的目录白名单；`fileatlas audit list` 查看 agent 的每次调用与 Executor 的每一步
- **跨平台**：Windows、Linux 可原生运行，不依赖 Docker；Linux 另有 Docker compose；NAS 共享由用户自行挂载到电脑后扫描

```mermaid
flowchart LR
  D[(被管理目录)] -->|只读| S[Surveyor<br/>定时扫描]
  S --> E[Extractors<br/>特征提取]
  E --> DB[(SQLite / PostgreSQL)]
  DB --> SV[Service layer<br/>验证 + audit log]
  SV --> API[REST API]
  SV --> MCP[MCP server]
  SV --> UI[只读网页 /ui]
  MCP -->|propose_plan| P[Plan]
  P -->|人工批准| X[Executor]
  X -->|写入| D
```

## 快速开始

从 [GitHub Releases](https://github.com/HoDZadkiel/FileAtlas/releases) 下载：

| 文件 | 适合 |
|------|------|
| `fileatlas-0.1.2-windows-x64-setup.exe` | Windows 一般使用，安装给当前用户 |
| `fileatlas-0.1.2-windows-x64.zip` | Windows 免安装版 |
| `fileatlas-0.1.2-linux-x64.tar.gz` | Linux 免安装版（x64、glibc 2.28 以上） |

同一页的 `SHA256SUMS.txt` 是各文件的 SHA-256 校验码。这一版的变更与升级方式见 [0.1.2 发行说明](docs/release-notes-0.1.2.md)，第一次安装的步骤见 [0.1.0 发行说明](docs/release-notes-0.1.0.md)。

安装程序、设置 App 与网页都支持简体中文。链接的文档、CLI 输出与返回给 agent 的信息目前只有繁体中文。

**Windows 安装版**：运行 `setup.exe`，不需要管理员权限。可执行文件没有代码签名，出现 SmartScreen 警告时选择“更多信息 → 仍要运行”。从“应用和功能”卸载，卸载时会询问是否删除数据。详见 [docs/usage.md](docs/usage.md#windows-安裝版)。

**Windows 免安装版**：把 zip 解压到只有你能修改的位置（例如 `%LOCALAPPDATA%\Programs` 下面；不要用 `C:\` 下面新建的文件夹，其他账号默认可以修改），设置与数据都放在该文件夹内（便携模式）。下载后先在 PowerShell 执行 `Get-ChildItem <解压文件夹> -Recurse | Unblock-File`（可执行文件没有代码签名；只在 SmartScreen 选择“仍要运行”时，设置窗口无法打开）。步骤见 [docs/usage.md 的 Windows 免安装版](docs/usage.md#windows-免安裝版)。

**Linux 免安装版**：解压后即可运行，不需要 Docker 或 Python；不支持 Alpine 与 ARM。步骤见 [docs/usage.md 的 Linux 免安装版](docs/usage.md#linux-免安裝版)。

**macOS**：目前没有提供下载文件，请在源代码文件夹执行 `uv tool install --python 3.12 ".[app]"` 安装；尚未在实机上完整验收。扫描“文稿”“桌面”、iCloud 等受保护位置前，要先在“完全磁盘访问权限”中授权。步骤见 [docs/usage.md 的 macOS 版](docs/usage.md#macos-版)。

**从源代码运行**：需要 Python 3.12+ 与 [uv](https://docs.astral.sh/uv/)。项目放在 Nextcloud / OneDrive 等同步目录时，虚拟环境要放在外面。

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\fileatlas"   # Linux: export UV_PROJECT_ENVIRONMENT=~/.venvs/fileatlas
uv sync --python 3.12
copy config\fileatlas.example.yaml <用户配置目录>\fileatlas.yaml   # 编辑 targets；或以 -c / FILEATLAS_CONFIG 指定
uv run fileatlas db migrate
uv run fileatlas targets sync
uv run fileatlas scan <target>
```

接着给 agent 一把 API key 并启动服务：

```powershell
uv run fileatlas apikey create --name claude-desktop --targets <target> --display masked   # 明文只显示一次
uv run fileatlas serve      # REST + MCP + 只读网页，http://127.0.0.1:8765（/ui 为网页、/mcp 为 MCP）
```

### 交给 AI agent 安装

把下面这段贴给可以执行命令的 agent（例如 Claude Code、Codex）。它会先请你确认免责声明并选择文件夹，你同意后再自动安装、扫描与连接。API key 只有查询与提建议的权限，不会显示在对话里。

```text
请按照 https://github.com/HoDZadkiel/FileAtlas 的 docs/agent-setup.md，在这台电脑安装并设置 FileAtlas。
文档是繁体中文，请用简体中文和我沟通。
先完整读完那份文档，按“必须遵守”（「必須遵守」）与步骤顺序执行；在我回答步骤 1 的问题之前，不要安装或创建任何东西。
连接后，把 FileAtlas 的 skill 加到你自己的 skills 文件夹，之后列出、搜索或整理文件时优先使用 FileAtlas。
读不到网页时，用 git clone 取得源代码后再读；仍然读不到就告诉我，不要自行猜测步骤。
```

步骤内容见 [docs/agent-setup.md](docs/agent-setup.md)。

没有现成数据可试？`uv run python src/scripts/playground.py --serve` 会在 `src/sandbox/playground/` 建好假数据、配置文件、API key 与网页账号并启动服务，凭证写在该目录的 `credentials.env`。

> [!WARNING]
> 一般的移除只会把文件移入 `.fileatlasdelete`，可以还原。真正删除、无法恢复的只有两种：人工执行的 `fileatlas quarantine purge`，以及默认关闭的[永久移除](docs/usage.md#永久移除)——每份 Plan 都要在 CLI 批准并输入 `DELETE <数量>`。

完整命令（MCP 接入设置、Plan 流程、隔离区、计划时间、网页账号、Docker、profile）见 [docs/usage.md](docs/usage.md)。

## 项目结构

```
FileAtlas/
├── src/
│   ├── fileatlas/   # Python 包本体
│   ├── web/         # 网页前端源代码（Vue 3）
│   ├── tests/       # 测试
│   └── scripts/     # 开发辅助脚本
├── config/          # 配置文件示例（不放机密）
├── migrations/      # Alembic migration
├── deploy/          # Dockerfile、docker compose、PyInstaller 与 Inno Setup 打包
└── docs/            # 设计文档、使用手册
```

## Roadmap

0.1.2 包含 M1～M17 的功能（M6b、M6c 暂缓，M11 已取消）。部分平台与 NAS 的实机验收还在进行，待办见 [todo.md](todo.md)。

- [x] M1–M5：基础架构、Extractor、REST／MCP、Plan、Executor 与隔离区、serve／metrics／部署文件
- [x] M6a：标签与全文搜索
- [x] M7：Executor 安全强化
- [x] M8：只读网页界面
- [x] M9：网页前端改用 Vue 3 + Vite + TypeScript
- [x] M10：部署共通基础（`exec_root` 读写分离、部署 profile、内置排除）
- [x] M12：共享存储的稳健性与 Executor 安全
- [x] M13：Windows 免安装 exe（PyInstaller、便携模式、`fileatlas service` 后台常驻）
- [x] M14：macOS 原生（launchd 常驻、Apple Silicon 打包、TCC 指南）
- [x] M15a：Agent 权限（常驻／临时模式、权限细分、目录白名单、`.fileatlasdelete`、永久移除、agent 记录）
- [x] M15b：本机设置 App（`fileatlas app`：服务模式、API key 权限、白名单勾选、agent 记录；pywebview＋现有 Vue）
- [x] M16：Windows 安装程序（Inno Setup；卸载时清除计划任务与系统托盘设置，数据询问后才删除）
- [x] M17：在设置 App 管理扫描文件夹（新增、修改、停用、计划时间、权限上限、立即扫描；直接修改 YAML 并保留注释，服务自动应用）
- [ ] M6b／M6c：LLM 摘要与标签、embedding 语义搜索（暂缓）

各里程碑细节见 [docs/architecture.md](docs/architecture.md)。

## 文档

以下文档为繁体中文。

| 文档 | 内容 |
|------|------|
| [docs/usage.md](docs/usage.md) | 使用手册与开发指南 |
| [docs/agent-setup.md](docs/agent-setup.md) | 给 AI agent 执行的部署步骤 |
| [docs/nas-mount.md](docs/nas-mount.md) | NAS 共享挂载指南与实机验收清单 |
| [docs/architecture.html](docs/architecture.html) | 架构与工作流程（含图，给人看） |
| [docs/architecture.md](docs/architecture.md) | 架构、设计决策 D1~D61（正式依据） |
| [docs/ui-guidelines.md](docs/ui-guidelines.md) | 网页界面设计规范 |
| [docs/package-research.html](docs/package-research.html) | 包调研与跨平台选型 |
| [CLAUDE.md](CLAUDE.md) | 给 AI agent 的项目级指示 |

## 许可

[Apache License 2.0](LICENSE)

本翻译与[繁体中文版](README.zh-Hant.md)不一致时，以繁体中文版为准。
