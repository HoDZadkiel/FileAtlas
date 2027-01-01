"""免安裝版的冒煙測試（M13／M14）：對 build_exe.py 產出的資料夾實際執行打包後的 exe。

    python src/scripts/smoke_exe.py <out>/fileatlas [--service]

以攜帶模式執行（資料夾內有 portable 標記檔），所以會在該資料夾寫入 fileatlas.yaml 與 data/。檢查項目：
db migrate（alembic 讀得到 migration 檔）、scan 範例目錄（各 extractor 的資料檔）、serve 的 /healthz 與 /ui
（網頁靜態檔）、mcp（stdio）列出 tool；Windows 另外檢查無視窗版 fileatlasw.exe 會把日誌寫到 data/logs；
Linux 另外檢查設定 App 開啟瀏覽器時的環境變數。
--service：另外執行 service install／status／uninstall（會真的註冊排程工作或 LaunchAgent，只在 CI 使用）；
macOS 會真的由 launchd 啟動 serve，確認 /healthz 有回應、日誌寫到 data/logs。
只用標準函式庫，不依賴專案的 Python 環境。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import zlib
from pathlib import Path

EXE_SUFFIX = ".exe" if sys.platform == "win32" else ""


def step(msg: str) -> None:
    print(f"== {msg}", flush=True)


def run(app: Path, *args: str, name: str = "fileatlas") -> str:
    res = subprocess.run([str(app / f"{name}{EXE_SUFFIX}"), *args], capture_output=True, text=True,
                         encoding="utf-8", timeout=300, check=False)  # 打包版以 UTF-8 模式執行
    if res.returncode != 0:
        raise SystemExit(f"失敗：{' '.join(args)}（exit {res.returncode}）\n{res.stdout}\n{res.stderr}")
    return res.stdout


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(url: str, proc: subprocess.Popen | None, timeout: float = 90) -> bytes:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise SystemExit(f"服務提早結束（exit {proc.returncode}）")
        try:
            with urllib.request.urlopen(url, timeout=5) as r:  # 固定的本機網址
                return r.read()
        except OSError:
            time.sleep(1)
    raise SystemExit(f"等不到 {url}")


def make_sample(root: Path) -> None:
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "readme.txt").write_text("FileAtlas 冒煙測試\n", encoding="utf-8")
    (root / "docs" / "data.json").write_text('{"a": 1}\n', encoding="utf-8")
    (root / "pixel.png").write_bytes(png_1x1())  # 讓 mime（puremagic 資料檔）與 image extractor（Pillow）都跑到
    (root / "blank.pdf").write_bytes(blank_pdf())  # PDF 在子程序解析（extractors/pdf_process.py）


def blank_pdf() -> bytes:
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate((b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
                              b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 9 9]>>"), 1):
        offsets.append(len(out))
        out += b"%d 0 obj%s endobj\n" % (i, body)
    table = b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"xref\n0 4\n0000000000 65535 f \n%strailer<</Size 4/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (table, len(out))


def png_1x1() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)  # 1x1、8 bit、RGB
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b"")


def check_serve(app: Path, name: str, *extra: str, detached: bool = False) -> subprocess.Popen:
    port = free_port()
    cmd = [str(app / f"{name}{EXE_SUFFIX}"), "serve", "--port", str(port), *extra]
    if detached:  # 像工作排程器那樣啟動：沒有主控台、也沒有導向的標準輸出入
        proc = subprocess.Popen(cmd, creationflags=subprocess.DETACHED_PROCESS, close_fds=True)
    else:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        body = json.loads(wait_http(f"http://127.0.0.1:{port}/healthz", proc))
        print(f"   /healthz：{body}")
        if b"<html" not in wait_http(f"http://127.0.0.1:{port}/ui/", proc).lower():
            raise SystemExit("/ui 沒有回傳網頁")
    except BaseException:
        proc.kill()
        raise
    return proc


def check_pdf_worker(app: Path) -> None:
    """子程序啟動不了時會改在主程序解析，掃描照樣成功，所以要另外檢查。回報的內容是記憶體上限有沒有生效。"""
    proc = subprocess.Popen([str(app / f"fileatlas{EXE_SUFFIX}"), "--pdf-worker"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        ready = proc.stdout.read(6)
    finally:
        proc.kill()
    if ready[:1] != b"H" or (ready[5:] != b"1" and sys.platform != "darwin"):
        raise SystemExit(f"PDF 子程序無法使用：{ready!r}")


def check_mcp(app: Path, key: str) -> list[str]:
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    env = {**os.environ, "FILEATLAS_API_KEY": key}
    proc = subprocess.Popen([str(app / f"fileatlas{EXE_SUFFIX}"), "mcp"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True, encoding="utf-8")
    try:
        for m in msgs:
            proc.stdin.write(json.dumps(m) + "\n")
            proc.stdin.flush()
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            if msg.get("id") == 2:
                return [t["name"] for t in msg["result"]["tools"]]
        raise SystemExit("mcp 沒有回應 tools/list")
    finally:
        proc.kill()


def check_browser_env(app: Path) -> None:
    """設定 App 開啟的瀏覽器不能收到指向 _internal/ 的 LD_LIBRARY_PATH，否則會載入打包的程式庫而打不開。"""
    tmp = Path(tempfile.mkdtemp(prefix="fileatlas-smoke-"))
    browser, seen = tmp / "browser", tmp / "env.txt"
    browser.write_text(f'#!/bin/sh\necho "$LD_LIBRARY_PATH" > {seen}.tmp && mv {seen}.tmp {seen}\n', encoding="utf-8")
    browser.chmod(0o755)
    proc = subprocess.Popen([str(app / "fileatlas"), "app"], env={**os.environ, "BROWSER": str(browser)},
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 30
        while not seen.exists():
            if proc.poll() is not None or time.monotonic() > deadline:
                raise SystemExit("fileatlas app 沒有開啟瀏覽器")
            time.sleep(0.2)
        if str(app) in seen.read_text(encoding="utf-8"):
            raise SystemExit("瀏覽器收到打包程式的 LD_LIBRARY_PATH")
    finally:
        proc.kill()
    shutil.rmtree(tmp)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("app", type=Path, help="build_exe.py 產出的 fileatlas 資料夾")
    ap.add_argument("--service", action="store_true", help="也測 service install／status／uninstall")
    args = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    app = args.app.resolve()
    if not (app / "portable").is_file():
        raise SystemExit(f"{app} 沒有 portable 標記檔，不是 build_exe.py 的產出")

    step("授權文件")
    licenses = (app / "THIRD-PARTY-LICENSES.txt").read_text(encoding="utf-8")
    missing = [n for n in ("#### Python", "#### psycopg ", "#### SQLAlchemy ", "#### vue\n", "#### [openssl]") if n not in licenses]
    if missing or not (app / "LICENSE").is_file():
        raise SystemExit(f"授權文件不完整：缺少 {missing or 'LICENSE'}")

    sample = Path(tempfile.mkdtemp(prefix="fileatlas-smoke-"))
    make_sample(sample)
    (app / "fileatlas.yaml").write_text(
        f"targets:\n  - name: sample\n    root: {json.dumps(str(sample))}\n", encoding="utf-8")

    step("db migrate（攜帶模式：DB 應建在 data/）")
    run(app, "db", "migrate")
    if not list((app / "data").glob("*.db")):
        raise SystemExit("data/ 底下沒有 SQLite 檔：沒有以攜帶模式執行")
    step("scan")
    out = run(app, "scan", "sample")
    print(out)
    if "錯誤 0" not in out:  # extractor 少了資料檔或模組時，掃描仍會成功，只會記成錯誤
        raise SystemExit("掃描有錯誤：" + run(app, "runs", "show", "1"))
    step("PDF 子程序")
    check_pdf_worker(app)
    step("apikey create")
    key = run(app, "apikey", "create", "--name", "smoke").strip().splitlines()[-1]

    step("serve（api）：/healthz 與 /ui")
    # 只啟動 api：強制結束的 worker 不會釋放租約，下面無視窗版的完整 serve 會因此拒絕啟動
    check_serve(app, "fileatlas", "--only", "api").kill()
    step("mcp（stdio）：tools/list")
    tools = check_mcp(app, key)
    print(f"   {len(tools)} 個 tool：{', '.join(sorted(tools))}")
    if set(tools) != {"fileatlas_query", "fileatlas_request"}:
        raise SystemExit("tool 清單不完整")

    if sys.platform == "linux":
        step("app：開啟瀏覽器的環境變數")
        check_browser_env(app)

    if sys.platform == "win32":
        step("fileatlasw.exe（無視窗）serve：日誌寫到 data/logs")
        log = app / "data" / "logs" / "fileatlas.log"
        proc = check_serve(app, "fileatlasw", detached=True)
        proc.kill()
        proc.wait()
        if not log.is_file() or not log.stat().st_size:
            raise SystemExit(f"無視窗版沒有寫出日誌：{log}")

    if args.service and sys.platform == "darwin":
        step("service：launchd 啟動 serve，日誌寫到 data/logs")
        port = free_port()
        print(run(app, "service", "install", "--port", str(port)))
        try:
            print(run(app, "service", "status"))
            print(f"   /healthz：{json.loads(wait_http(f'http://127.0.0.1:{port}/healthz', None))}")
            log = app / "data" / "logs" / "fileatlas.log"
            if not log.is_file() or not log.stat().st_size:
                raise SystemExit(f"launchd 啟動的 serve 沒有寫出日誌：{log}")
        finally:
            print(run(app, "service", "uninstall"))
    elif args.service:
        step("service install／status／uninstall")
        print(run(app, "service", "install", "--no-start"))
        print(run(app, "service", "status"))
        print(run(app, "service", "uninstall"))
    shutil.rmtree(sample)  # 失敗時留著，方便查看
    step("全部通過")


if __name__ == "__main__":
    main()
