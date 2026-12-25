"""權限細分（M15a，D38）：rename 與 remove 分開設定、舊資料換算、target 上限逐項套用。"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

from fileatlas.cli import app
from fileatlas.services.errors import Forbidden, Unauthorized
from fileatlas.store.db import upgrade
from tests.integration.test_service import env  # noqa: F401 — env 是 fixture


def propose(svc, key, ops):
    return svc.invoke("propose_plan", key, "test", target="t", title="整理", ops=ops)


def test_existing_keys_and_plans_keep_their_behaviour_after_upgrade(tmp_path):
    url = f"sqlite:///{(tmp_path / 'old.db').as_posix()}"
    upgrade(url, "0013")
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("INSERT INTO scan_targets (id, name, root_path, cron, config, case_sensitive, inode_stable, "
                       "max_mode, min_display, auto_approve_organize, enabled, created_at, updated_at) VALUES "
                       "(1, 't', '/r', '* * * * *', '{}', 1, 1, 'full', 'clear', 0, 1, '2026-01-01', '2026-01-01')"))
        for i, mode in enumerate(("observe", "organize", "full"), start=1):
            c.execute(text("INSERT INTO api_keys (id, name, key_prefix, key_hash, op_mode, display_mode, "
                           "can_trigger_scan, created_at) VALUES (:i, :n, 'fa_x', 'h', :m, 'clear', 0, '2026-01-01')"),
                      {"i": i, "n": mode, "m": mode})
            c.execute(text("INSERT INTO plans (id, target_id, caller, mode_at_submit, display_at_submit, title, "
                           "status, created_at) VALUES (:i, 1, 'k', :m, 'clear', 't', 'approved', '2026-01-01')"),
                      {"i": i, "m": mode})
    upgrade(url)
    with eng.connect() as c:
        keys = c.execute(text("SELECT op_mode, can_rename, remove_level FROM api_keys ORDER BY id")).all()
        plans = c.execute(text("SELECT mode_at_submit, rename_at_submit, remove_at_submit FROM plans ORDER BY id")).all()
    expected = [("observe", 0, "none"), ("organize", 1, "none"), ("full", 1, "safe")]
    assert [tuple(r) for r in keys] == expected
    assert [tuple(r) for r in plans] == expected  # 已核准但還沒執行的 Plan 也照原模式執行


def test_remove_only_key_can_propose_remove_but_not_rename(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="full")
    k = key("cleaner", rename=False, remove="safe")
    r = propose(svc, k, [{"op": "remove", "source": "public/readme.txt"}])
    assert r["status"] == "pending_approval" and r["mode"] == "custom"
    with pytest.raises(Forbidden, match="rename=no"):
        propose(svc, k, [{"op": "mkdir", "name": "a"}])


def test_target_cap_applies_to_each_permission(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="full", max_rename=False)  # 這個 target 不准改名，但可以安全移除
    k = key("all", mode="full")
    info = next(t for t in svc.invoke("list_targets", k, "test")["items"] if t["name"] == "t")
    assert (info["rename"], info["remove"], info["op_mode"]) == (False, "safe", "custom")
    with pytest.raises(Forbidden):
        propose(svc, k, [{"op": "rename", "source": "public/readme.txt", "name": "x.txt"}])


def test_cli_edit_changes_permissions_without_a_new_key(env, tmp_path, monkeypatch):
    atlas, svc, key = env
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets:\n  - name: t\n    root: {atlas.root.as_posix()}\n"
                   "    max_mode: full\n", encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)
    atlas.reconfigure(max_mode="full")
    k = key("agent", mode="organize")
    with pytest.raises(Forbidden):
        propose(svc, k, [{"op": "remove", "source": "public/readme.txt"}])
    out = CliRunner().invoke(app, ["-c", str(cfg), "apikey", "edit", "agent", "--remove", "safe"])
    assert out.exit_code == 0, out.output
    assert "rename=yes remove=safe" in out.output
    assert propose(svc, k, [{"op": "remove", "source": "public/readme.txt"}])["status"] == "pending_approval"


def test_agent_is_told_the_folder_limits_the_key(env):
    """key 是 full、資料夾上限是 observe：只回 observe 的話，agent 會斷定唯讀，使用者也不知道要改哪裡。"""
    atlas, svc, key = env
    k = key("all", mode="full")
    info = svc.invoke("list_targets", k, "test")["items"][0]
    assert info["op_mode"] == "observe" and "full" in info["limited_by"] and "資料夾" in info["limited_by"]
    assert propose(svc, k, [{"op": "remove", "source": "public/readme.txt"}])["status"] == "suggested"  # 仍可提出建議
    atlas.reconfigure(max_mode="full")
    assert "limited_by" not in svc.invoke("list_targets", k, "test")["items"][0]


def test_cli_regenerates_disables_and_enables_a_key(env, tmp_path, monkeypatch):
    atlas, svc, key = env
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets: []\n", encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)

    def cli(*args, **kw):
        return CliRunner().invoke(app, ["-c", str(cfg), *args], **kw)

    old = key("agent")
    assert cli("apikey", "rotate", "agent", input="n\n").exit_code == 1  # 沒有確認就不換
    assert svc.invoke("list_targets", old, "test")["count"] == 1
    out = cli("apikey", "rotate", "agent", "--yes")
    new = out.stdout.strip().splitlines()[-1]
    with pytest.raises(Unauthorized):
        svc.invoke("list_targets", old, "test")
    assert svc.invoke("list_targets", new, "test")["count"] == 1

    assert cli("apikey", "disable", "agent").exit_code == 0
    assert "已停用" in cli("apikey", "list").output
    with pytest.raises(Unauthorized, match="已停用"):
        svc.invoke("list_targets", new, "mcp-stdio")
    assert cli("apikey", "enable", "agent").exit_code == 0
    assert svc.invoke("list_targets", new, "test")["count"] == 1
    # 欄位：時間、來源、API key、操作者、動作
    log = [line.split("\t")[1:5] for line in cli("audit", "list").stdout.splitlines()]
    assert ["mcp-stdio", "agent", "-", "list_targets"] in log
    assert next(r for r in log if r[3] == "apikey.disable")[1] == "-"
