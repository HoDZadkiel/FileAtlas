"""一鍵試玩環境：在 src/sandbox/playground/ 建好假資料、設定檔、SQLite、API key 與網頁帳號。

用法（在專案根目錄）：
    uv run python src/scripts/playground.py            # 建立（已存在就沿用）並印出使用方式
    uv run python src/scripts/playground.py --serve    # 建立後啟動 serve（Ctrl+C 結束）
    uv run python src/scripts/playground.py --reset    # 刪掉整個 playground 重建

產出（全部在 src/sandbox/playground/，不入版控）：
    tree/            假資料（make_sample_tree.py 產生）：照片、影音、文件、重複檔、敏感檔、特殊檔名
    fileatlas.yaml   設定檔：target「sample」，max_mode full
    atlas.db         SQLite 資料庫
    credentials.env  測試用 API key 與網頁帳密（只給這個試玩環境用）
    mcp.json         Claude Desktop／Claude Code 的 MCP 設定範例
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from fileatlas.platform.service import RUN_MODULE
from fileatlas.store.db import restrict_to_owner

SRC = Path(__file__).resolve().parents[1]
FA = [sys.executable, *RUN_MODULE]  # 含 -P：agent 在使用者的專案裡啟動 MCP，不能從那裡匯入套件
HOME = SRC / "sandbox" / "playground"
TREE, CFG, DB, CRED = HOME / "tree", HOME / "fileatlas.yaml", HOME / "atlas.db", HOME / "credentials.env"


def cli(*args: str, stdin: str | None = None) -> str:
    # 不讓使用者環境中的 FILEATLAS_* 影響試玩環境（例如指向正式資料庫）
    env = {k: v for k, v in os.environ.items() if not k.startswith("FILEATLAS_")}
    r = subprocess.run([*FA, "-c", str(CFG), *args], check=False, input=stdin,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    if r.returncode != 0:
        sys.exit(f"指令失敗：fileatlas {' '.join(args)}\n{r.stdout}{r.stderr}")
    return r.stdout


def write_private(path: Path, content: str) -> None:
    """有 key 或密碼的檔案：一建立就只有自己能讀。"""
    restrict_to_owner(path)  # 舊版建立的
    with open(path, "w", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(content)


def build() -> dict[str, str]:
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(SRC / "scripts" / "make_sample_tree.py"), str(TREE), "--force"],
                   check=True, capture_output=True)
    CFG.write_text(
        f"database_url: sqlite:///{DB.as_posix()}\n"
        "targets:\n"
        "  - name: sample\n"
        f"    root: {TREE.as_posix()}\n"
        "    max_mode: full\n"
        "    content_index: true\n"
        "    tag_rules:\n"
        "      - {tag: 照片, mime: [\"image/*\"]}\n"
        "      - {tag: 文件, ext: [pdf, docx, xlsx, pptx, txt, md]}\n",
        encoding="utf-8")
    cli("db", "migrate")
    cli("scan", "sample")
    last = lambda out: out.strip().splitlines()[-1].strip()  # apikey create 最後一行是明文 key
    creds = {
        "FILEATLAS_API_KEY": last(cli("apikey", "create", "--name", "playground-agent", "--mode", "full",
                                      "--targets", "sample", "--can-trigger-scan")),
        "FILEATLAS_API_KEY_MASKED": last(cli("apikey", "create", "--name", "playground-masked",
                                             "--targets", "sample", "--display", "masked")),
        "WEB_USER": "demo",
        "WEB_PASSWORD": secrets.token_urlsafe(12),
    }
    cli("user", "add", "demo", "--targets", "sample", "--password-stdin", stdin=creds["WEB_PASSWORD"] + "\n")
    write_private(CRED, "# 試玩環境專用的測試憑證（src/sandbox/ 不入版控）\n"
                  + "".join(f"{k}={v}\n" for k, v in creds.items()))
    return creds


def write_mcp(creds: dict[str, str]) -> None:
    mcp = {"mcpServers": {"fileatlas-playground": {
        "command": FA[0], "args": [*FA[1:], "-c", str(CFG), "mcp", "--transport", "stdio"],
        "env": {"FILEATLAS_API_KEY": creds["FILEATLAS_API_KEY"]}}}}
    write_private(HOME / "mcp.json", json.dumps(mcp, ensure_ascii=False, indent=2) + "\n")


def load_creds() -> dict[str, str]:
    return dict(line.split("=", 1) for line in CRED.read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--reset", action="store_true", help="刪掉 src/sandbox/playground/ 後重建")
    ap.add_argument("--serve", action="store_true", help="建好後啟動 fileatlas serve")
    args = ap.parse_args(argv)

    if args.reset and HOME.exists():
        assert HOME.parent.name == "sandbox", HOME  # 只刪 sandbox 底下的 playground
        shutil.rmtree(HOME)
    creds = load_creds() if CRED.exists() else build()
    restrict_to_owner(HOME, CRED)  # 舊版建立的
    write_mcp(creds)  # 每次重寫：舊版寫的指令會從 agent 目前的資料夾匯入

    print(f"試玩環境：{HOME}")
    print(f"  假資料      {TREE}")
    print(f"  設定檔      {CFG}")
    print(f"  憑證        {CRED}（API key、網頁帳密都在這裡）")
    print(f"  MCP 設定    {HOME / 'mcp.json'}（貼進 Claude Desktop 的 claude_desktop_config.json）")
    print("\n常用指令（在專案根目錄）：")
    print(f'  uv run fileatlas -c "{CFG}" plan list')
    print(f'  uv run fileatlas -c "{CFG}" quarantine list')
    print(f'  uv run fileatlas -c "{CFG}" serve        # 或加 --serve 參數；網頁 http://127.0.0.1:8765/ui')
    print(f"  網頁帳號 {creds['WEB_USER']}，密碼見 credentials.env")
    if args.serve:
        env = {k: v for k, v in os.environ.items() if not k.startswith("FILEATLAS_")}
        try:
            return subprocess.call([*FA, "-c", str(CFG), "serve"], env=env)
        except KeyboardInterrupt:
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
