"""以 Claude CLI 驗收 MCP 連線：一次性設定，跑完全部清掉。

    python src/scripts/accept_claude_cli.py <out>/fileatlas-<版本>-windows-x64.zip

把免安裝版解壓到暫存資料夾，建立範例檔案、掃描並發一把有目錄白名單的 key，再請 Claude 列出檔案並提出計畫。
MCP 設定只以 --mcp-config 帶給這一次執行，不寫進 Claude 的設定；key 只放在這次執行的環境變數。
不會動到已安裝的 FileAtlas。需要已登入的 Claude CLI，會用到一次對話的額度。只用標準函式庫。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

SERVER = "fileatlas-test"
VISIBLE = ["2026-Q3-費用.csv", "2026-Q4-費用.csv", "2026-12-22-專案週會.md"]
SAMPLE = [f"報表/{VISIBLE[0]}", f"報表/{VISIBLE[1]}", f"會議/{VISIBLE[2]}", "照片/風景.jpg", ".env"]
HIDDEN = ["風景", ".env"]  # 白名單外的真實檔名；提示詞不提，出現在查詢結果就是外洩
PROMPT = f"""請只用 {SERVER} 的工具完成下面的事，最後用繁體中文回答：
1. 列出你看得到的所有檔案（寫出完整檔名），並說明有沒有照片或圖片檔。
2. 提出一份計畫：在「報表」底下新增「2026」資料夾，把兩個費用 CSV 搬進去。只要提出計畫，並回報計畫編號與接下來要由誰執行。
"""


def step(msg: str) -> None:
    print(f"== {msg}", flush=True)


def check(ok: object, msg: str) -> None:
    if not ok:
        raise SystemExit(f"失敗：{msg}")
    print(f"   ok：{msg}", flush=True)


def find_claude() -> str:
    local = Path.home() / ".local" / "bin" / "claude.exe"
    found = shutil.which("claude") or (str(local) if local.is_file() else None)
    if not found:
        raise SystemExit("找不到 claude 指令：請先安裝 Claude CLI，並執行一次 claude 完成登入")
    return found


def decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("mbcs", errors="replace")


def blocks(events: list[dict], kind: str) -> list[dict]:
    """對話紀錄裡某一種內容區塊（tool_use / tool_result）。"""
    out = []
    for e in events:
        content = (e.get("message") or {}).get("content")
        if isinstance(content, list):
            out += [b for b in content if isinstance(b, dict) and b.get("type") == kind]
    return out


def run_claude(claude: str, work: Path, exe: Path, env: dict[str, str]) -> list[dict]:
    config = work / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {SERVER: {
        "command": str(exe), "args": ["mcp"], "alwaysLoad": True, "env": {"FILEATLAS_API_KEY": "${FILEATLAS_API_KEY}"},
    }}}), encoding="utf-8")
    cwd = work / "cwd"  # 空資料夾：不載入任何專案的指示
    cwd.mkdir()
    res = subprocess.run(
        [claude, "-p", "--mcp-config", str(config), "--strict-mcp-config", "--setting-sources", "project",
         "--tools", "", "--allowedTools", f"mcp__{SERVER}", "--no-session-persistence",
         "--output-format", "stream-json", "--verbose"],
        input=PROMPT.encode(), capture_output=True, cwd=cwd,
        # 先等 MCP 連上再開始對話（否則 Claude 看不到工具）；不在 ~/.claude/projects 留下記憶資料夾
        env={**env, "MCP_CONNECTION_NONBLOCKING": "0", "MCP_TIMEOUT": "60000", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"},
        check=False, timeout=600)
    events = []
    for line in decode(res.stdout).splitlines():
        if line.startswith("{"):
            events.append(json.loads(line))
    result = next((e for e in events if e.get("type") == "result"), {})
    if res.returncode != 0 or result.get("is_error"):
        detail = result.get("result") or decode(res.stderr) or decode(res.stdout)
        raise SystemExit(f"失敗：Claude CLI 沒有正常完成（結束代碼 {res.returncode}）\n{detail[-1500:]}\n"
                         "如果是登入問題：先在終端機執行 claude auth login，再重跑一次")
    return events


def verify(work: Path, archive: Path, claude: str) -> None:
    step("準備免安裝版與範例檔案")
    with zipfile.ZipFile(archive) as z:
        z.extractall(work / "app")
    exe = next((work / "app").rglob("fileatlas.exe"))
    check((exe.parent / "portable").is_file(), "攜帶模式：設定與資料都放在暫存資料夾")
    sample = work / "sample"
    for name in SAMPLE:
        p = sample / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("FileAtlas\n", encoding="utf-8")
    (exe.parent / "fileatlas.yaml").write_text(
        f"targets:\n  - name: sample\n    root: {json.dumps(str(sample))}\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("FILEATLAS_")}

    def cli(*args: str) -> str:
        res = subprocess.run([str(exe), *args], capture_output=True, env=env, check=False, timeout=120)
        if res.returncode != 0:
            raise SystemExit(f"失敗：fileatlas {args[0]}\n{decode(res.stderr)[-1500:]}")
        return decode(res.stdout)

    cli("db", "migrate")
    check("[succeeded]" in cli("scan", "sample"), "掃描完成")
    key = cli("apikey", "create", "--name", "claude-cli", "--targets", "sample", "--scope", "報表,會議").strip()
    before = sorted(p.relative_to(sample) for p in sample.rglob("*"))

    step("請 Claude 查詢並提出計畫（約一兩分鐘）")
    # agent 自己啟動的 MCP 只有服務執行時才能查詢（D52）
    service = subprocess.Popen([str(exe), "serve", "--only", "worker", "--metrics-port", "0"], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        events = run_claude(claude, work, exe, {**env, "FILEATLAS_API_KEY": key})
    finally:
        service.kill()
        service.wait()
    answer = next(e for e in events if e.get("type") == "result")["result"]
    print("\n".join(f"   | {line}" for line in answer.splitlines()), flush=True)

    step("核對結果")
    servers = next(e for e in events if e.get("subtype") == "init")["mcp_servers"]
    check([s["name"] for s in servers] == [SERVER], "這次執行只載入測試用的 MCP")
    check(servers[0]["status"] == "connected", "MCP 已連上")
    check(any(b["name"].startswith(f"mcp__{SERVER}__") for b in blocks(events, "tool_use")), "Claude 有呼叫 FileAtlas")
    check(all(n in answer for n in VISIBLE), "列出「報表」「會議」的 3 個檔案")
    seen = json.dumps(blocks(events, "tool_result"), ensure_ascii=False)
    check(not any(n in seen or n in answer for n in HIDDEN), "看不到白名單外的檔案")
    plans = re.findall(r"^plan \d+ \[(\w+)\] sample｜(\d+) 個操作", cli("plan", "list"), re.M)
    check(plans == [("suggested", "3")], "提出一份 3 個操作的計畫，狀態為建議")
    check(sorted(p.relative_to(sample) for p in sample.rglob("*")) == before, "檔案沒有被搬動")
    audit = cli("audit", "list", "--interface", "mcp-stdio", "--tool", "propose_plan")
    check("claude-cli" in audit, "行為紀錄有這次提出計畫")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("archive", type=Path, help="Windows 免安裝版 zip")
    args = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    claude = find_claude()
    work = Path(tempfile.mkdtemp(prefix="fileatlas-claude-"))
    try:
        verify(work, args.archive.resolve(), claude)
    finally:
        for _ in range(10):  # MCP 行程結束前，執行檔還被占用
            shutil.rmtree(work, ignore_errors=True)
            if not work.exists():
                break
            time.sleep(1)
        print("   暫存資料與 key 已刪除" if not work.exists() else f"注意：請手動刪除 {work}", flush=True)
    step("全部通過")


if __name__ == "__main__":
    main()
