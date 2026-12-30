"""把新的 API key 直接寫進 agent 的 MCP 設定（D61）：讓 agent 能替使用者完成連線，而 key 不出現在它的輸出或對話裡。

只新增 `fileatlas` 這一項，已經有同名設定時拒絕，不覆蓋。錯誤訊息不得含 key 或 agent 指令的原始輸出。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

SERVER = "fileatlas"


class ConnectError(Exception):
    pass


def _codex_config() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"


def _read_codex(path: Path) -> str:
    try:
        text = path.read_bytes().decode("utf-8") if path.exists() else ""
        servers = tomllib.loads(text).get("mcp_servers", {})
    except (OSError, ValueError) as exc:  # 不附原文：設定檔可能含其他服務的金鑰
        raise ConnectError(f"讀不懂 Codex 的設定檔，沒有修改：{path}（{type(exc).__name__}）") from None
    if SERVER in servers:
        raise ConnectError(f"Codex 已經有 {SERVER} 的 MCP 設定，沒有修改：{path}")
    return text


def _write_codex(url: str, key: str) -> None:
    path = _codex_config()
    text = _read_codex(path)
    nl = "\r\n" if "\r\n" in text else "\n"
    block = f'[mcp_servers.{SERVER}]\nurl = "{url}"\nhttp_headers = {{ Authorization = "Bearer {key}" }}\n'
    sep = "" if not text else "\n" if text.endswith("\n") else "\n\n"
    addition = (sep + block).replace("\n", nl)
    try:
        tomllib.loads(text + addition)
    except tomllib.TOMLDecodeError:  # 例如 mcp_servers 寫成單行表格，不能再接在檔尾
        raise ConnectError(f"無法把設定加進 Codex 的設定檔，沒有修改：{path}") from None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # 接在檔尾，保留原本的內容與權限；新檔案只有自己能讀
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "ab") as f:
            f.write(addition.encode("utf-8"))
    except OSError as exc:
        raise ConnectError(f"無法寫入 Codex 的設定檔：{path}（{type(exc).__name__}）") from None


def _check_claude() -> None:
    if sys.platform != "win32":
        # `claude mcp add` 只能用參數帶 key，執行時同一台電腦的其他帳號可能從行程清單看到
        raise ConnectError("Claude Code 的自動連線只支援 Windows；請由使用者執行 fileatlas apikey create，再依使用手冊設定")
    if not shutil.which("claude"):
        raise ConnectError("找不到 claude 指令，沒有建立 API key")


def _write_claude(url: str, key: str) -> None:
    cmd = [shutil.which("claude") or "claude", "mcp", "add", "--transport", "http", SERVER, url, "-s", "user",
           "--header", f"Authorization: Bearer {key}"]
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        done = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=60, **flags)
    except (OSError, subprocess.TimeoutExpired) as exc:  # 例外訊息含完整指令，也就是 key
        raise ConnectError(f"無法執行 claude mcp add（{type(exc).__name__}）") from None
    if done.returncode:
        raise ConnectError(f"claude mcp add 失敗（結束代碼 {done.returncode}）；可能已經有 {SERVER} 的設定，"
                           "可用 claude mcp list 查看")


# agent → (建立 key 之前的檢查, 寫入設定)
AGENTS: dict[str, tuple[Callable[[], object], Callable[[str, str], None]]] = {
    "claude-code": (_check_claude, _write_claude),
    "codex": (lambda: _read_codex(_codex_config()), _write_codex),
}


def check(agent: str) -> None:
    if agent not in AGENTS:
        raise ConnectError(f"不支援的 agent：{agent}（可用：{'、'.join(AGENTS)}）")
    AGENTS[agent][0]()


def write(agent: str, url: str, key: str) -> None:
    AGENTS[agent][1](url, key)
