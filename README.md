# FileAtlas

**English** | [繁體中文](README.zh-Hant.md) | [简体中文](README.zh-Hans.md) | [日本語](README.ja.md)

> A directory mapping and indexing system: it scans the folders you choose on a schedule and stores their structure and file characteristics in a database, so AI agents understand and manage your files only by querying the index

![type](https://img.shields.io/badge/type-software-blue) [![version](https://img.shields.io/badge/version-0.1.2-green)](https://github.com/HoDZadkiel/FileAtlas/releases) ![license](https://img.shields.io/badge/license-Apache--2.0-lightgrey)

![System architecture](docs/images/architecture.en.svg)

Flowcharts: [scanning](docs/images/scan-flow.en.svg) · [queries](docs/images/query-flow.en.svg) · [change Plans](docs/images/plan-flow.en.svg)

> [!WARNING]
> **0.1.2 is still a trial version and may have problems that have not been found yet.**
>
> - **Start with a small folder**: choose one with few files and nothing important in it.
> - **Do not select an entire drive or a broad folder**: for example all of `C:/` or `D:/`, your user folder, system folders or an entire NAS share.
> - **Back up first**: keep separate backups of important files. Do not rely only on the restore feature of FileAtlas.
> - **Keep the default permissions**: by default, agents can only query and make suggestions, and no files are changed. Do not turn on permanent removal during the trial.
>
> This software is provided "as is" under the Apache License 2.0, without warranty of any kind. To the extent permitted by law, the author is not liable for lost or damaged files or other losses caused by the use of this software.

## Features

- **Agents never touch the file system**: the scanner walks your folders read-only, and agents can only query the index. This is safe, light on resources and traceable
- **Incremental scans and change history**: detects added, modified, moved and deleted files on a schedule, without rereading moved files. You can ask "what changed during this period" at any time
- **Feature extraction and search**: MIME type, hash, duplicates, rule-based tags, and full-text search inside txt, md, PDF and Office files (the text stays in the index and is never returned)
- **Changes only through Plans**: an agent proposes a Plan. You either export it as a script and run it yourself, or approve it in the window that opens (or with `fileatlas plan watch` when there is no desktop) and the Executor runs it. Every step can be undone, and `remove` only moves files into `.fileatlasdelete`. If you don't want to approve each Plan, you can turn off asking in the settings. Permanent deletion is off by default; once turned on, every such Plan requires typing a confirmation string in the CLI
- **REST, MCP and a read-only web interface**: all share one service layer. Every query is checked against an API key and written to the audit log. In masked mode, real file names and paths are never exposed
- **Fine-grained permissions**: each API key has separate settings for renaming and removal (none / safe / permanent) and can be limited to an allowlist of directories within a target. `fileatlas audit list` shows every agent call and every Executor step
- **Cross-platform**: runs natively on Windows and Linux without Docker; Docker compose is also available for Linux. For NAS shares, mount the share on your computer yourself and scan it from there

```mermaid
flowchart LR
  D[(Managed folders)] -->|read-only| S[Surveyor<br/>scheduled scans]
  S --> E[Extractors<br/>feature extraction]
  E --> DB[(SQLite / PostgreSQL)]
  DB --> SV[Service layer<br/>authentication + audit log]
  SV --> API[REST API]
  SV --> MCP[MCP server]
  SV --> UI[Read-only web /ui]
  MCP -->|propose_plan| P[Plan]
  P -->|human approval| X[Executor]
  X -->|write| D
```

## Quick start

Download from [GitHub Releases](https://github.com/HoDZadkiel/FileAtlas/releases):

| File | For |
|------|------|
| `fileatlas-0.1.2-windows-x64-setup.exe` | Most Windows users; installs for the current user |
| `fileatlas-0.1.2-windows-x64.zip` | Windows portable version |
| `fileatlas-0.1.2-linux-x64.tar.gz` | Linux portable version (x64, glibc 2.28 or later) |

`SHA256SUMS.txt` on the same page contains the SHA-256 checksum of each file. For the changes in this version and how to upgrade, see the [0.1.2 release notes](docs/release-notes-0.1.2.md). For first-time installation steps, see the [0.1.0 release notes](docs/release-notes-0.1.0.md).

The installer, the settings app and the web interface are available in English. The linked documents, CLI output and messages returned to agents are currently in Traditional Chinese only.

**Windows installer**: run `setup.exe`; administrator rights are not required. The program is not code signed, so if a SmartScreen warning appears, choose "More info → Run anyway". Uninstall it from "Apps & features"; you will be asked whether to delete the data. See [docs/usage.md](docs/usage.md#windows-安裝版) for details.

**Windows portable version**: extract the zip to a location that only you can modify, such as a folder under `%LOCALAPPDATA%\Programs`. Do not use a new folder directly under `C:\`, because other accounts can modify it by default. Settings and data are kept in that folder (portable mode). After downloading, first run `Get-ChildItem <extracted folder> -Recurse | Unblock-File` in PowerShell. The program is not code signed, and if you only choose "Run anyway" in SmartScreen, the settings window cannot open. For the steps, see [Windows portable version in docs/usage.md](docs/usage.md#windows-免安裝版).

**Linux portable version**: extract and run; neither Docker nor Python is required. Alpine and ARM are not supported. For the steps, see [Linux portable version in docs/usage.md](docs/usage.md#linux-免安裝版).

**macOS**: there is no download yet. Install it by running `uv tool install --python 3.12 ".[app]"` in the source folder. It has not been fully tested on a real Mac. Before scanning protected locations such as Documents, Desktop or iCloud, grant access under "Full Disk Access". For the steps, see [macOS version in docs/usage.md](docs/usage.md#macos-版).

**From source**: requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). If the project is in a synced folder such as Nextcloud or OneDrive, keep the virtual environment outside it.

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\fileatlas"   # Linux: export UV_PROJECT_ENVIRONMENT=~/.venvs/fileatlas
uv sync --python 3.12
copy config\fileatlas.example.yaml <user config folder>\fileatlas.yaml   # edit targets; or point to it with -c / FILEATLAS_CONFIG
uv run fileatlas db migrate
uv run fileatlas targets sync
uv run fileatlas scan <target>
```

Then give the agent an API key and start the service:

```powershell
uv run fileatlas apikey create --name claude-desktop --targets <target> --display masked   # the key is shown only once
uv run fileatlas serve      # REST + MCP + read-only web, http://127.0.0.1:8765 (/ui for the web interface, /mcp for MCP)
```

### Let an AI agent install it

Paste the following into an agent that can run commands, such as Claude Code or Codex. It first asks you to confirm the disclaimer and choose a folder. Once you agree, it installs, scans and connects on its own. Its API key can only query and make suggestions, and is never shown in the chat.

```text
Follow docs/agent-setup.md in https://github.com/HoDZadkiel/FileAtlas to install and set up FileAtlas on this computer.
The document is in Traditional Chinese; talk to me in English.
Read the whole document first, then follow its mandatory rules (「必須遵守」) and its steps in order. Do not install or create anything until I have answered the questions in step 1.
After connecting, add the FileAtlas skill to your own skills folder, and from then on use FileAtlas first when listing, searching or organizing files.
If you cannot read the web page, get the source with git clone and read it there. If you still cannot read it, tell me; do not guess the steps.
```

For the steps themselves, see [docs/agent-setup.md](docs/agent-setup.md).

No data to try it on? `uv run python src/scripts/playground.py --serve` creates sample data, a config file, an API key and a web account in `src/sandbox/playground/` and starts the service. The credentials are written to `credentials.env` in that folder.

> [!WARNING]
> A normal removal only moves files into `.fileatlasdelete`, and they can be restored. Only two operations really delete files and cannot be undone: `fileatlas quarantine purge`, run by a person, and [permanent removal](docs/usage.md#永久移除), which is off by default. Every permanent removal Plan must be approved in the CLI by typing `DELETE <count>`.

For all commands (MCP connection settings, the Plan workflow, quarantine, schedules, web accounts, Docker, profiles), see [docs/usage.md](docs/usage.md).

## Project structure

```
FileAtlas/
├── src/
│   ├── fileatlas/   # Python package
│   ├── web/         # Web front-end source (Vue 3)
│   ├── tests/       # Tests
│   └── scripts/     # Development scripts
├── config/          # Example config files (no secrets)
├── migrations/      # Alembic migrations
├── deploy/          # Dockerfile, docker compose, PyInstaller and Inno Setup packaging
└── docs/            # Design documents and user guide
```

## Roadmap

0.1.2 includes M1 to M17 (M6b and M6c are on hold, M11 was cancelled). Testing on some platforms and on real NAS devices is still in progress; see [todo.md](todo.md) for open items.

- [x] M1–M5: foundation, extractors, REST/MCP, Plans, Executor and quarantine, serve/metrics/deployment files
- [x] M6a: tags and full-text search
- [x] M7: Executor security hardening
- [x] M8: read-only web interface
- [x] M9: web front end moved to Vue 3 + Vite + TypeScript
- [x] M10: shared deployment groundwork (separate read and write paths with `exec_root`, deployment profiles, built-in exclusions)
- [x] M12: robustness on shared storage and Executor safety
- [x] M13: Windows portable exe (PyInstaller, portable mode, `fileatlas service` for running in the background)
- [x] M14: native macOS (launchd service, Apple Silicon packaging, TCC guide)
- [x] M15a: agent permissions (resident/ephemeral modes, fine-grained permissions, directory allowlists, `.fileatlasdelete`, permanent removal, agent log)
- [x] M15b: local settings app (`fileatlas app`: service mode, API key permissions, allowlist selection, agent log; pywebview + the existing Vue front end)
- [x] M16: Windows installer (Inno Setup; uninstalling clears the scheduled task and tray settings, and asks before deleting data)
- [x] M17: manage scanned folders in the settings app (add, edit, disable, schedules, permission limits, scan now; edits the YAML directly, keeps comments, and the service applies changes automatically)
- [ ] M6b/M6c: LLM summaries and tags, semantic search with embeddings (on hold)

For details of each milestone, see [docs/architecture.md](docs/architecture.md).

## Documentation

These documents are in Traditional Chinese.

| Document | Contents |
|------|------|
| [docs/usage.md](docs/usage.md) | User guide and development guide |
| [docs/agent-setup.md](docs/agent-setup.md) | Setup steps for AI agents to run |
| [docs/nas-mount.md](docs/nas-mount.md) | Guide to mounting NAS shares and on-device test checklist |
| [docs/architecture.html](docs/architecture.html) | Architecture and workflows (with diagrams, for people) |
| [docs/architecture.md](docs/architecture.md) | Architecture and design decisions D1–D61 (authoritative) |
| [docs/ui-guidelines.md](docs/ui-guidelines.md) | Web interface design guidelines |
| [docs/package-research.html](docs/package-research.html) | Package research and cross-platform choices |
| [CLAUDE.md](CLAUDE.md) | Project-level instructions for AI agents |

## License

[Apache License 2.0](LICENSE)

If this translation differs from the [Traditional Chinese version](README.zh-Hant.md), the Traditional Chinese version prevails.
