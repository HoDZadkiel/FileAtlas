"""以真實的 serve 行程確認：log.format=json 時 stderr 每一行都是 JSON（含 uvicorn 與 worker）。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from fileatlas.store.db import upgrade


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code


@pytest.mark.parametrize("only", ["worker,api,mcp", "api"])
def test_serve_writes_only_json_lines(tmp_path, only):
    db = f"sqlite:///{(tmp_path / 'atlas.db').as_posix()}"
    upgrade(db)
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("a", encoding="utf-8")
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {db}\nlog:\n  format: json\ntargets:\n  - name: t\n    root: {root.as_posix()}\n",
                   encoding="utf-8")
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("FILEATLAS_")}
    err = tmp_path / "stderr.log"
    with err.open("wb") as fh:
        proc = subprocess.Popen(
            [sys.executable, "-c", "from fileatlas.cli import app; app()", "-c", str(cfg), "serve",
             "--only", only, "--port", str(port), "--poll-seconds", "1"],
            stdout=subprocess.DEVNULL, stderr=fh, env=env,
        )
        try:
            base = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 90  # 平常約 5 秒；電腦忙碌時會超過 30 秒
            while True:
                try:
                    if _get(f"{base}/healthz") == 200:
                        break
                except OSError:
                    pass
                assert proc.poll() is None, err.read_text(encoding="utf-8")
                assert time.monotonic() < deadline, "serve 沒有在 90 秒內啟動"
                time.sleep(0.2)
            assert _get(f"{base}/targets") == 401  # 沒有 key：也要有 access log
        finally:
            proc.terminate()
            proc.wait(timeout=15)

    lines = [x for x in err.read_text(encoding="utf-8").splitlines() if x.strip()]
    records = []
    for line in lines:
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            pytest.fail(f"不是 JSON 的日誌行：{line!r}\n全部：\n" + "\n".join(lines))
    loggers = {r["logger"] for r in records}
    assert "fileatlas.serve" in loggers and "uvicorn.access" in loggers, loggers
    assert any(r["msg"].startswith("targets：新增") for r in records)  # 中文在各平台都是 UTF-8
    assert any(r.get("path") == "/targets" and r.get("status") == 401 for r in records)
