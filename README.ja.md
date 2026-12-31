# FileAtlas

[English](README.md) | [繁體中文](README.zh-Hant.md) | [简体中文](README.zh-Hans.md) | **日本語**

> ディレクトリの測量・インデックスシステム：指定したフォルダーを定期的にスキャンし、ディレクトリ構造とファイルの特徴をデータベースに保存します。AI agent はインデックスの検索だけでファイルを把握・管理します

![type](https://img.shields.io/badge/type-software-blue) [![version](https://img.shields.io/badge/version-0.1.3-green)](https://github.com/HoDZadkiel/FileAtlas/releases) ![license](https://img.shields.io/badge/license-Apache--2.0-lightgrey)

![システム構成](docs/images/architecture.ja.svg)

フローチャート：[スキャン](docs/images/scan-flow.ja.svg) · [照会](docs/images/query-flow.ja.svg) · [変更 Plan](docs/images/plan-flow.ja.svg)

> [!WARNING]
> **0.1.3 はまだ試用段階であり、未発見の問題がある可能性があります。**
>
> - **まず小さなフォルダーで試す**：ファイルが少なく、重要でない内容のフォルダーを選んでください。
> - **ドライブ全体や広い範囲のフォルダーは指定しない**：たとえば `C:/` や `D:/` の全体、ユーザーフォルダー、システムフォルダー、NAS の共有全体などです。
> - **先にバックアップする**：重要なファイルは別にバックアップを保管してください。FileAtlas の復元機能だけに頼らないでください。
> - **既定の権限のまま使う**：既定では検索と提案だけができ、ファイルは変更されません。試用期間中は完全削除を有効にしないでください。
>
> 本ソフトウェアは Apache License 2.0 に基づき「現状のまま」提供され、いかなる保証もありません。法律で認められる範囲において、作者は、本ソフトウェアの使用によって生じたファイルの消失、破損、その他の損害について責任を負いません。

## 特長

- **agent はファイルシステムに触れない**：スキャナーが読み取り専用でディレクトリを走査し、agent はインデックスを検索するだけです。安全で負荷が少なく、記録を追跡できます
- **差分スキャンと変更履歴**：スケジュールに従って追加、変更、移動、削除を検出し、移動したファイルは読み直しません。「この期間に何が変わったか」をいつでも確認できます
- **特徴の抽出と検索**：MIME タイプ、ハッシュ、重複ファイル、ルールによるタグ、txt／md／PDF／Office 本文の全文検索（本文はインデックス内にのみ保存され、返されることはありません）
- **変更は Plan の提案だけ**：agent が Plan を提案し、あなたがスクリプトとして書き出して自分で実行するか、開いた確認ウィンドウ（デスクトップがない場合は `fileatlas plan watch`）で承認して Executor が実行します。各手順は元に戻すことができ、`remove` は `.fileatlasdelete` へ移動するだけです。毎回の承認を省きたい場合は、設定で確認をオフにできます。完全削除は既定でオフです。オンにした場合も、Plan ごとに CLI で確認用の文字列を入力する必要があります
- **REST、MCP、読み取り専用の Web 画面**：同じ service layer を共有し、すべての検索を API key で認証して audit log に記録します。masked モードでは、実際のファイル名とパスは外部に出ません
- **細かい権限設定**：API key ごとに名前の変更と削除（不可／安全／完全）を個別に設定でき、target 内のディレクトリの許可リストで範囲を制限できます。`fileatlas audit list` で agent のすべての呼び出しと Executor の各手順を確認できます
- **クロスプラットフォーム**：Windows と Linux で Docker なしで直接実行できます。Linux では Docker compose も利用できます。NAS の共有は、ご自身でコンピューターにマウントしてからスキャンします

```mermaid
flowchart LR
  D[(管理対象フォルダー)] -->|読み取り専用| S[Surveyor<br/>定期スキャン]
  S --> E[Extractors<br/>特徴の抽出]
  E --> DB[(SQLite / PostgreSQL)]
  DB --> SV[Service layer<br/>認証 + audit log]
  SV --> API[REST API]
  SV --> MCP[MCP server]
  SV --> UI[読み取り専用 Web /ui]
  MCP -->|propose_plan| P[Plan]
  P -->|人による承認| X[Executor]
  X -->|書き込み| D
```

## クイックスタート

[GitHub Releases](https://github.com/HoDZadkiel/FileAtlas/releases) からダウンロードします。

| ファイル | 対象 |
|------|------|
| `fileatlas-0.1.3-windows-x64-setup.exe` | 一般的な Windows 利用者向け。現在のユーザーにインストールします |
| `fileatlas-0.1.3-windows-x64.zip` | Windows ポータブル版 |
| `fileatlas-0.1.3-linux-x64.tar.gz` | Linux ポータブル版（x64、glibc 2.28 以降） |

同じページの `SHA256SUMS.txt` に、各ファイルの SHA-256 チェックサムがあります。このバージョンの変更点とアップグレード方法は [0.1.3 リリースノート](docs/release-notes-0.1.3.md)、初回インストールの手順は [0.1.0 リリースノート](docs/release-notes-0.1.0.md) をご覧ください。

インストーラー、設定アプリ、Web 画面は日本語に対応しています。リンク先の文書、CLI の出力、agent に返すメッセージは、現在は繁体字中国語のみです。

**Windows インストーラー版**：`setup.exe` を実行します。管理者権限は必要ありません。実行ファイルにはコード署名がないため、SmartScreen の警告が表示されたら「詳細情報 → 実行」を選びます。「アプリと機能」からアンインストールでき、その際にデータを削除するかどうかを確認します。詳しくは [docs/usage.md](docs/usage.md#windows-安裝版) をご覧ください。

**Windows ポータブル版**：zip を、自分だけが変更できる場所（`%LOCALAPPDATA%\Programs` の下など）に展開します。`C:\` 直下に新しく作ったフォルダーは、既定で他のアカウントも変更できるため使わないでください。設定とデータはすべてそのフォルダーに保存されます（ポータブルモード）。ダウンロード後、先に PowerShell で `Get-ChildItem <展開したフォルダー> -Recurse | Unblock-File` を実行してください。実行ファイルにはコード署名がなく、SmartScreen で「実行」を選ぶだけでは設定ウィンドウを開けません。手順は [docs/usage.md の Windows ポータブル版](docs/usage.md#windows-免安裝版) をご覧ください。

**Linux ポータブル版**：展開するだけで実行でき、Docker や Python は必要ありません。Alpine と ARM には対応していません。手順は [docs/usage.md の Linux ポータブル版](docs/usage.md#linux-免安裝版) をご覧ください。

**macOS**：現在、ダウンロード用のファイルはありません。ソースコードのフォルダーで `uv tool install --python 3.12 ".[app]"` を実行してインストールしてください。実機での検証はまだ完了していません。「書類」「デスクトップ」、iCloud などの保護された場所をスキャンする前に、「フルディスクアクセス」で許可してください。手順は [docs/usage.md の macOS 版](docs/usage.md#macos-版) をご覧ください。

**ソースコードから実行**：Python 3.12 以降と [uv](https://docs.astral.sh/uv/) が必要です。プロジェクトを Nextcloud や OneDrive などの同期フォルダーに置く場合、仮想環境はその外に作成してください。

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\fileatlas"   # Linux: export UV_PROJECT_ENVIRONMENT=~/.venvs/fileatlas
uv sync --python 3.12
copy config\fileatlas.example.yaml <ユーザー設定フォルダー>\fileatlas.yaml   # targets を編集。または -c / FILEATLAS_CONFIG で指定
uv run fileatlas db migrate
uv run fileatlas targets sync
uv run fileatlas scan <target>
```

次に、agent 用の API key を作成してサービスを起動します。

```powershell
uv run fileatlas apikey create --name claude-desktop --targets <target> --display masked   # key は一度だけ表示されます
uv run fileatlas serve      # REST + MCP + 読み取り専用 Web、http://127.0.0.1:8765（/ui は Web 画面、/mcp は MCP）
```

### AI agent にインストールを任せる

次の文を、コマンドを実行できる agent（Claude Code、Codex など）に貼り付けます。agent は最初に免責事項への同意とスキャンするフォルダーを確認します。同意すると、インストール、スキャン、接続まで自動で行います。API key の権限は検索と提案だけで、チャットには表示されません。

```text
https://github.com/HoDZadkiel/FileAtlas の docs/agent-setup.md に従って、このコンピューターに FileAtlas をインストールして設定してください。
文書は繁体字中国語ですが、私とのやり取りは日本語でお願いします。
先に文書を最後まで読み、必ず守る規則（「必須遵守」）と手順の順序に従ってください。手順 1 の質問に私が答えるまで、何もインストールしたり作成したりしないでください。
接続後、FileAtlas の skill を自分の skills フォルダーに追加し、以後ファイルの一覧表示、検索、整理では FileAtlas を優先して使ってください。
Web ページを読めない場合は、git clone でソースコードを取得して読んでください。それでも読めない場合は私に知らせ、手順を推測しないでください。
```

手順の内容は [docs/agent-setup.md](docs/agent-setup.md) をご覧ください。

試せるデータがない場合は、`uv run python src/scripts/playground.py --serve` を実行すると、`src/sandbox/playground/` にサンプルデータ、設定ファイル、API key、Web アカウントを作成してサービスを起動します。認証情報は、そのフォルダーの `credentials.env` に書き込まれます。

> [!WARNING]
> 通常の削除は、ファイルを `.fileatlasdelete` へ移動するだけで、復元できます。実際に削除されて復元できないのは、人が実行する `fileatlas quarantine purge` と、既定でオフの[完全削除](docs/usage.md#永久移除)の 2 つだけです。完全削除の Plan は、毎回 CLI で `DELETE <件数>` と入力して承認する必要があります。

すべてのコマンド（MCP の接続設定、Plan の流れ、隔離領域、スケジュール、Web アカウント、Docker、profile）は [docs/usage.md](docs/usage.md) をご覧ください。

## プロジェクト構成

```
FileAtlas/
├── src/
│   ├── fileatlas/   # Python パッケージ本体
│   ├── web/         # Web フロントエンドのソース（Vue 3）
│   ├── tests/       # テスト
│   └── scripts/     # 開発用スクリプト
├── config/          # 設定ファイルの例（機密情報は置かない）
├── migrations/      # Alembic migration
├── deploy/          # Dockerfile、docker compose、PyInstaller と Inno Setup のパッケージ作成
└── docs/            # 設計文書、ユーザーガイド
```

## Roadmap

0.1.3 には M1～M17 の機能が含まれます（M6b、M6c は保留、M11 は中止）。一部のプラットフォームと NAS の実機検証は継続中です。未完了の項目は [todo.md](todo.md) をご覧ください。

- [x] M1–M5：基盤、Extractor、REST／MCP、Plan、Executor と隔離領域、serve／metrics／デプロイ用ファイル
- [x] M6a：タグと全文検索
- [x] M7：Executor のセキュリティ強化
- [x] M8：読み取り専用の Web 画面
- [x] M9：Web フロントエンドを Vue 3 + Vite + TypeScript に移行
- [x] M10：デプロイの共通基盤（`exec_root` による読み取りと書き込みの分離、デプロイ用 profile、組み込みの除外設定）
- [x] M12：共有ストレージでの堅牢性と Executor の安全性
- [x] M13：Windows ポータブル exe（PyInstaller、ポータブルモード、`fileatlas service` によるバックグラウンド常駐）
- [x] M14：macOS ネイティブ（launchd による常駐、Apple Silicon 向けパッケージ、TCC ガイド）
- [x] M15a：agent の権限（常駐／一時モード、細かい権限設定、ディレクトリの許可リスト、`.fileatlasdelete`、完全削除、agent の記録）
- [x] M15b：ローカル設定アプリ（`fileatlas app`：サービスモード、API key の権限、許可リストの選択、agent の記録。pywebview＋既存の Vue）
- [x] M16：Windows インストーラー（Inno Setup。アンインストール時にスケジュールタスクと通知領域の設定を消去し、データは確認後にのみ削除）
- [x] M17：設定アプリでスキャンするフォルダーを管理（追加、変更、無効化、スケジュール、権限の上限、今すぐスキャン。YAML を直接変更してコメントを保持し、サービスが自動で適用）
- [ ] M6b／M6c：LLM による要約とタグ、embedding によるセマンティック検索（保留）

各マイルストーンの詳細は [docs/architecture.md](docs/architecture.md) をご覧ください。

## ドキュメント

以下の文書は繁体字中国語です。

| 文書 | 内容 |
|------|------|
| [docs/usage.md](docs/usage.md) | ユーザーガイドと開発ガイド |
| [docs/agent-setup.md](docs/agent-setup.md) | AI agent が実行するセットアップ手順 |
| [docs/nas-mount.md](docs/nas-mount.md) | NAS 共有のマウント方法と実機検証のチェックリスト |
| [docs/architecture.html](docs/architecture.html) | アーキテクチャとワークフロー（図付き、人が読む用） |
| [docs/architecture.md](docs/architecture.md) | アーキテクチャと設計上の決定 D1～D61（正式な基準） |
| [docs/ui-guidelines.md](docs/ui-guidelines.md) | Web 画面のデザインガイドライン |
| [docs/package-research.html](docs/package-research.html) | パッケージの調査とクロスプラットフォーム対応の選定 |
| [CLAUDE.md](CLAUDE.md) | AI agent 向けのプロジェクト指示 |

## ライセンス

[Apache License 2.0](LICENSE)

この翻訳と[繁体字中国語版](README.zh-Hant.md)の内容が異なる場合は、繁体字中国語版が優先します。
