"""agent 行為紀錄（M15a，D40）：驗證失敗、Executor 每一步都要能追到提出的 key；masked 不記路徑；保留期限。"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from fileatlas.cli import app
from fileatlas.executor.runner import Executor
from fileatlas.services import plan_admin
from fileatlas.services.errors import Unauthorized
from fileatlas.store.audit import prune_audit
from fileatlas.store.models import ApiKey, AuditLog, utcnow
from tests.integration.test_service import SECRETS, env  # noqa: F401 — env 是 fixture


def rows(atlas, **where):
    with atlas.sf() as s:
        q = select(AuditLog).order_by(AuditLog.id)
        for k, v in where.items():
            q = q.where(getattr(AuditLog, k) == v)
        return list(s.scalars(q))


def test_failed_authentication_is_recorded_without_the_key(env):
    atlas, svc, key = env
    bad = "fa_" + "x" * 43
    with pytest.raises(Unauthorized):
        svc.invoke("search_files", bad, "mcp-http", target="t")
    [r] = rows(atlas, status="unauthorized")
    assert (r.interface, r.tool, r.api_key_id) == ("mcp-http", "search_files", None)
    assert bad not in json.dumps(r.params) and bad not in (r.error or "")


def test_every_executor_step_is_linked_to_the_key_that_proposed_it(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="full")
    k = key("agent", mode="full")
    r = svc.invoke("propose_plan", k, "test", target="t", title="t",
                   ops=[{"op": "mkdir", "dest_dir": "public", "name": "jpg"},
                        {"op": "move", "source": "public/img0.jpg", "dest_dir": "public/jpg"}])
    with atlas.sf() as s:
        plan_admin.approve(s, r["plan_id"])
        key_id = s.scalar(select(ApiKey.id).where(ApiKey.name == "agent"))
    ex = Executor(atlas.sf, atlas.settings)
    assert ex.execute(r["plan_id"]) == "succeeded"
    ex.undo(r["plan_id"])
    steps = rows(atlas, interface="executor")
    assert [x.tool for x in steps] == ["execute.mkdir", "execute.move", "undo.move"]
    assert {x.api_key_id for x in steps} == {key_id} and {x.caller for x in steps} == {"agent"}
    assert steps[1].params["source"] == "public/img0.jpg"


def test_masked_plans_leave_no_real_paths_in_the_log(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="full")
    k = key("m", mode="full", display="masked")
    tree = svc.invoke("get_tree", k, "test", target="t", depth=2)["tree"]
    hr = next(c for c in tree["children"] if c["kind"] == "dir" and c["files"] == 3)  # 人事資料（假名）
    pdf = svc.invoke("search_files", k, "test", target="t", path=hr["path"], ext="pdf")["items"][0]
    r = svc.invoke("propose_plan", k, "test", target="t", title="t",
                   ops=[{"op": "remove", "source_id": pdf["id"]}])
    with atlas.sf() as s:
        plan_admin.approve(s, r["plan_id"])
    Executor(atlas.sf, atlas.settings).execute(r["plan_id"])
    dump = json.dumps([(x.params, x.error) for x in rows(atlas)], ensure_ascii=False)
    assert not [w for w in SECRETS if w in dump]
    assert rows(atlas, interface="executor")[0].tool == "execute.remove"


def test_audit_list_filters_by_key_and_tool(env, tmp_path, monkeypatch):
    atlas, svc, key = env
    a, b = key("alpha"), key("beta")
    svc.invoke("list_targets", a, "rest")
    svc.invoke("search_files", a, "rest", target="t")
    svc.invoke("search_files", b, "rest", target="t")
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets: []\n", encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)
    out = CliRunner().invoke(app, ["-c", str(cfg), "audit", "list", "--key", "alpha", "--tool", "search"])
    assert out.exit_code == 0, out.output
    lines = out.output.strip().splitlines()
    assert len(lines) == 1 and "alpha" in lines[0] and "search_files" in lines[0]


def test_old_records_are_pruned_after_audit_days(env):
    atlas, svc, key = env
    k = key("k")
    svc.invoke("list_targets", k, "rest")
    with atlas.sf() as s:
        s.add(AuditLog(ts=utcnow() - timedelta(days=400), interface="rest", tool="old", duration_ms=0, status="ok"))
        s.commit()
        assert prune_audit(s, 0) == 0  # 0 = 永久保留
        assert prune_audit(s, 365) == 1
    assert [r.tool for r in rows(atlas)] == ["list_targets"]


# ---- 紀錄大小有上限 ------------------------------------------------------

BIG_OPS = [{"op": "rename", "source": "x" * 5000, "template": "y" * 200} for _ in range(1000)]


def test_calls_without_a_valid_key_store_only_the_tool_and_target(env):
    """沒有 key 的人也能寫入這張表，而且保留一年：不能讓他決定每筆多大。"""
    atlas, svc, key = env
    with pytest.raises(Unauthorized):
        svc.invoke("propose_plan", None, "mcp-http", target="t" * 9000, title="x", ops=BIG_OPS)
    [r] = rows(atlas, status="unauthorized")
    assert list(r.params) == ["target"] and len(json.dumps(r.params)) < 3000


def test_audited_parameters_are_bounded_as_a_whole(env):
    atlas, svc, key = env
    with pytest.raises(Exception):  # noqa: B017 — 只看紀錄；這把 key 沒有權限
        svc.invoke("propose_plan", key("agent"), "test", target="t", title="保留", ops=BIG_OPS)
    [r] = rows(atlas, tool="propose_plan")
    assert r.params["title"] == "保留" and r.params["ops"][0]["op"] == "rename"
    assert len(json.dumps(r.params, ensure_ascii=False)) < 40_000
    assert "省略" in str(r.params["ops"][-1])
