"""agent 自動連線（D61）：key 寫進 agent 的設定但不顯示，權限固定最低；失敗時不留下 key、不動既有設定。"""

from __future__ import annotations

import subprocess
import sys
import tomllib

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from fileatlas import connect
from fileatlas.cli import app
from fileatlas.store.models import ApiKey, AuditLog
from tests.integration.test_service import env  # noqa: F401 — env 是 fixture


@pytest.fixture
def run(env, tmp_path, monkeypatch):
    atlas, svc, _ = env
    atlas.reconfigure(max_mode="full")  # 就算資料夾允許更多，自動建立的 key 也只能是 observe
    cfg = tmp_path / "fileatlas.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\nport: 9123\ntargets: []\n", encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))

    def go(*args):
        return CliRunner().invoke(app, ["-c", str(cfg), "apikey", "connect", *args])

    go.atlas, go.svc, go.toml, go.cfg = atlas, svc, tmp_path / "codex" / "config.toml", cfg
    return go


def keys(atlas):
    with atlas.sf() as s:
        return list(s.scalars(select(ApiKey)))


def test_codex_gets_a_working_least_privilege_key_that_is_never_shown(run):
    run.toml.parent.mkdir()
    before = '# 我的設定\r\nmodel = "x"\r\n\r\n[mcp_servers.other]\r\ncommand = "o"'  # 檔尾沒有換行
    run.toml.write_bytes(before.encode())
    r = run("codex", "--targets", "t")
    assert r.exit_code == 0, r.output

    raw = run.toml.read_bytes().decode()
    assert raw.startswith(before)  # 既有內容與註解原封不動
    servers = tomllib.loads(raw)["mcp_servers"]
    assert servers["other"] == {"command": "o"}
    assert servers["fileatlas"]["url"] == "http://127.0.0.1:9123/mcp"
    key = servers["fileatlas"]["http_headers"]["Authorization"].removeprefix("Bearer ")

    info = run.svc.invoke("list_targets", key, "test")["items"]
    assert [(t["name"], t["op_mode"]) for t in info] == [("t", "observe")]
    (row,) = keys(run.atlas)
    assert (row.allowed_targets, row.remove_level, row.can_rename, row.can_trigger_scan) == (["t"], "none", False, False)

    assert key not in r.output
    with run.atlas.sf() as s:
        log = s.scalar(select(AuditLog).where(AuditLog.tool == "apikey.connect"))
        assert log.status == "ok" and key not in str((log.params, log.error))


@pytest.mark.parametrize("content", [
    '[mcp_servers.fileatlas]\nurl = "http://old"\n',  # 已經設定過
    'mcp_servers = { other = { command = "o" } }\n',  # 不能再接在檔尾
    'secret = "abc\n',  # 壞掉的設定檔
])
def test_existing_codex_settings_are_never_overwritten(run, content):
    run.toml.parent.mkdir()
    run.toml.write_text(content, encoding="utf-8", newline="")
    r = run("codex", "--targets", "t")
    assert r.exit_code == 1 and "沒有修改" in r.output and "abc" not in r.output
    assert run.toml.read_bytes().decode() == content
    assert keys(run.atlas) == []  # 沒有人拿得到的 key 不留下來


@pytest.mark.parametrize("args", [("codex", "--targets", "nope"), ("codex", "--targets", " , "), ("codex",), ("other", "--targets", "t")])
def test_a_folder_must_be_named_and_the_agent_supported(run, args):
    assert run(*args).exit_code != 0  # 沒指定資料夾時不能變成可看全部
    assert keys(run.atlas) == [] and not run.toml.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Claude Code 的自動連線只支援 Windows")
@pytest.mark.parametrize("fail", ["exit", "timeout"])
def test_claude_failure_leaves_no_key_and_does_not_leak_it(run, monkeypatch, fail):
    seen = []

    def fake(cmd, **kw):
        seen.append(cmd[-1].removeprefix("Authorization: Bearer "))
        if fail == "timeout":
            raise subprocess.TimeoutExpired(cmd, 60)
        return subprocess.CompletedProcess(cmd, 1, cmd[-1].encode(), cmd[-1].encode())

    monkeypatch.setattr(connect.shutil, "which", lambda _: "claude.exe")
    monkeypatch.setattr(connect.subprocess, "run", fake)
    r = run("claude-code", "--targets", "t")
    assert r.exit_code == 1 and seen[0].startswith("fa_")
    assert seen[0] not in r.output and keys(run.atlas) == []
    with run.atlas.sf() as s:
        assert seen[0] not in str([(a.params, a.error) for a in s.scalars(select(AuditLog))])


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 才支援")
def test_claude_is_refused_where_other_accounts_can_read_the_command_line(run):
    r = run("claude-code", "--targets", "t")
    assert r.exit_code == 1 and "只支援 Windows" in r.output and keys(run.atlas) == []
