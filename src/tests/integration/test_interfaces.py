"""REST 與 MCP 轉接層：驗證、錯誤對應、與 service 結果一致、audit 的 interface 欄位。"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from types import SimpleNamespace
from typing import get_args

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError
from sqlalchemy import func, select

from fileatlas.api.app import create_app
from fileatlas.mcp.server import Query, Request, create_mcp
from fileatlas.services.shaping import estimate_tokens
from fileatlas.store.models import AuditLog
from fileatlas.surveyor import lease
from fileatlas.web import build_web_app
from tests.integration.test_service import SECRETS, audits, env  # noqa: F401 — env 是 fixture


# ---- REST -----------------------------------------------------------------


def test_rest_requires_bearer_key(env):
    atlas, svc, key = env
    client = TestClient(create_app(svc))
    assert client.get("/healthz").status_code == 200  # 健康檢查不需 key
    r = client.get("/targets")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    ok = client.get("/targets", headers={"Authorization": f"Bearer {key('rest')}"})
    assert ok.status_code == 200 and ok.json()["items"][0]["name"] == "t"
    assert audits(atlas)[-1].interface == "rest"


def test_rest_maps_service_errors_to_http_status(env):
    atlas, svc, key = env
    client = TestClient(create_app(svc))
    h = {"Authorization": f"Bearer {key('rest')}"}
    assert client.get("/targets/nope/tree", headers=h).status_code == 404
    assert client.get("/targets/t/files?sort=bogus", headers=h).status_code == 400
    assert client.post("/targets/t/scan", headers=h).status_code == 403  # 沒有觸發掃描權限


def test_rest_search_and_pagination(env):
    atlas, svc, key = env
    client = TestClient(create_app(svc))
    h = {"Authorization": f"Bearer {key('rest')}"}
    page = client.get("/targets/t/files", params={"limit": 4, "sort": "size", "order": "desc"}, headers=h).json()
    assert page["count"] == 4 and page["total"] == 11 and page["next_cursor"]
    nxt = client.get("/targets/t/files", params={"limit": 4, "sort": "size", "order": "desc",
                                                 "cursor": page["next_cursor"]}, headers=h).json()
    assert not {i["id"] for i in page["items"]} & {i["id"] for i in nxt["items"]}


# ---- MCP ------------------------------------------------------------------


def _mcp_call(svc, tool, args=None):
    async def go():
        async with Client(create_mcp(svc)) as c:
            entry = "fileatlas_request" if tool in ("propose_plan", "trigger_scan") else "fileatlas_query"
            res = await c.call_tool(entry, {"action": tool, "params": args or {}})
            return SimpleNamespace(data=res.structured_content, text=res.content[0].text)

    return asyncio.run(go())


def test_mcp_costs_little_context_until_it_is_used(env):
    """工具清單與使用說明在每個對話都會載入，沒用到 FileAtlas 也一樣；詳細用法只在 agent 查 help 時才給。"""
    atlas, svc, key = env

    async def go():
        async with Client(create_mcp(svc)) as c:
            return await c.list_tools(), c.initialize_result.instructions

    tools, instructions = asyncio.run(go())
    assert {t.name: t.annotations.readOnlyHint for t in tools} == {"fileatlas_query": True, "fileatlas_request": False}
    listed = [t.model_dump(exclude_none=True) for t in tools]
    assert estimate_tokens(listed) + estimate_tokens(instructions) < 1000  # 收成兩個工具前約 4,500


def test_mcp_help_covers_every_action(env):
    """新增服務動作時，入口與 help 都要跟著有，否則 agent 用不到。"""
    atlas, svc, key = env
    actions = {*get_args(Query), *get_args(Request)} - {"help"}
    assert actions == set(svc.tool_names)
    overview = _mcp_call(svc, "help").text
    assert all(f"- {a}(" in overview for a in actions)
    detail = _mcp_call(svc, "help", {"action": "propose_plan"}).text
    assert "exif_date" in detail and "dest_dir" in detail  # 樣板與操作格式都查得到
    with pytest.raises(ToolError, match="可用的動作"):
        _mcp_call(svc, "help", {"action": "nope"})


def test_mcp_query_tool_cannot_reach_requests(env, monkeypatch):
    """使用者可能只允許查詢工具自動執行；它不能用來提出計畫或觸發掃描。"""
    atlas, svc, key = env
    monkeypatch.setenv("FILEATLAS_API_KEY", key("k", scan=True))

    async def go():
        async with Client(create_mcp(svc)) as c:
            await c.call_tool("fileatlas_query", {"action": "trigger_scan", "params": {"target": "t"}})

    with pytest.raises(ToolError):
        asyncio.run(go())
    assert "trigger_scan" not in [a.tool for a in audits(atlas)]


def test_mcp_stdio_reads_key_from_environment(env, monkeypatch):
    atlas, svc, key = env
    monkeypatch.delenv("FILEATLAS_API_KEY", raising=False)
    with pytest.raises(ToolError, match="unauthorized"):
        _mcp_call(svc, "list_targets")
    monkeypatch.setenv("FILEATLAS_API_KEY", key("claude-desktop"))
    res = _mcp_call(svc, "get_stats", {"target": "t"})
    assert res.data["summary"]["files"] == 11
    a = audits(atlas)[-1]
    assert (a.interface, a.caller, a.tool) == ("mcp-stdio", "claude-desktop", "get_stats")


def test_mcp_masked_results_do_not_leak(env, monkeypatch):
    atlas, svc, key = env
    monkeypatch.setenv("FILEATLAS_API_KEY", key("m", display="masked"))
    res = _mcp_call(svc, "get_tree", {"target": "t", "depth": 6})
    blob = json.dumps(res.data, ensure_ascii=False)
    assert [s for s in SECRETS if s in blob] == []


def test_mcp_propose_and_get_plan(env, monkeypatch):
    atlas, svc, key = env
    monkeypatch.setenv("FILEATLAS_API_KEY", key("agent"))
    ops = [{"op": "mkdir", "dest_dir": "public", "name": "images"},
           {"op": "move", "source": "public/img0.jpg", "dest_dir": "public/images"}]
    r = _mcp_call(svc, "propose_plan", {"target": "t", "title": "圖片歸檔", "rationale": "依類型分類", "ops": ops})
    assert r.data["status"] == "suggested" and r.data["count"] == 2
    got = _mcp_call(svc, "get_plan", {"target": "t", "plan_id": r.data["plan_id"]})
    assert [o["op"] for o in got.data["ops"]] == ["mkdir", "move"]
    # 不合法的 op 類型在 schema 層就被擋下
    with pytest.raises(ToolError):
        _mcp_call(svc, "propose_plan", {"target": "t", "title": "x", "rationale": "x",
                                         "ops": [{"op": "delete", "source": "a"}]})
    # 說明會顯示在確認視窗最上方，agent 一定要寫
    with pytest.raises(ToolError, match="rationale"):
        _mcp_call(svc, "propose_plan", {"target": "t", "title": "x", "ops": ops})


def test_full_scan_request_via_rest_and_mcp_is_only_queued(env, monkeypatch):
    atlas, svc, key = env
    k = key("scanner", scan=True)
    r = TestClient(create_app(svc)).post("/targets/t/scan", params={"full": "true"},
                                         headers={"Authorization": f"Bearer {k}"})
    assert r.status_code == 202 and r.json()["mode"] == "full" and r.json()["status"] == "queued"
    monkeypatch.setenv("FILEATLAS_API_KEY", k)
    again = _mcp_call(svc, "trigger_scan", {"target": "t", "full": True})
    assert again.data["run_id"] == r.json()["run_id"] and again.data["already_pending"] is True
    assert "全量掃描依策略執行" in again.data["policy"]


def test_rest_propose_plan(env):
    atlas, svc, key = env
    client = TestClient(create_app(svc))
    h = {"Authorization": f"Bearer {key('rest')}"}
    body = {"title": "清理", "ops": [{"op": "remove", "source": "public/readme.txt"}]}
    r = client.post("/targets/t/plans", json=body, headers=h)
    assert r.status_code == 201 and r.json()["status"] == "suggested"
    assert client.get(f"/targets/t/plans/{r.json()['plan_id']}", headers=h).json()["ops"][0]["op"] == "remove"
    bad = client.post("/targets/t/plans", json={"title": "x", "ops": [{"op": "move", "source": "public/readme.txt",
                                                                       "dest_dir": "public"}]}, headers=h)
    assert bad.status_code == 400 and "第 1 個操作" in bad.json()["detail"]


def test_mcp_invalid_argument_is_rejected_before_reaching_service(env, monkeypatch):
    atlas, svc, key = env
    monkeypatch.setenv("FILEATLAS_API_KEY", key("k"))
    with pytest.raises(ToolError, match="展開幾層"):  # 錯誤附上用法，agent 可以直接改正
        _mcp_call(svc, "get_tree", {"target": "t", "depth": 99})  # schema 限制 0~6


def test_agent_started_mcp_only_answers_while_the_service_is_on(env, monkeypatch):
    """使用者關掉服務就是不讓 agent 查詢；自己啟動 FileAtlas 的 agent 不能繞過。"""
    atlas, svc, key = env
    svc.service_running = lease.worker_running
    monkeypatch.setenv("FILEATLAS_API_KEY", key("codex"))
    with pytest.raises(ToolError, match="forbidden"):
        _mcp_call(svc, "list_targets")
    a = audits(atlas)[-1]
    assert (a.interface, a.caller, a.status) == ("mcp-stdio", "codex", "forbidden")

    holder = lease.new_holder_id()
    with atlas.sf() as s:
        lease.acquire(s, holder)
    assert _mcp_call(svc, "list_targets").data["count"] == 1  # 打開後不用重新啟動 agent
    with atlas.sf() as s:
        lease.release(s, holder)
    with pytest.raises(ToolError, match="forbidden"):
        _mcp_call(svc, "list_targets")


def test_a_killed_service_counts_as_off(env):
    """停用常駐在 Windows 是強制結束，來不及釋放租約；不能讓 agent 再查兩分鐘。"""
    atlas, _, _ = env
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    parts = lease.new_holder_id().split(":")
    parts[1] = str(gone.pid)
    with atlas.sf() as s:
        lease.acquire(s, ":".join(parts))
        assert not lease.worker_running(s)
        lease.acquire(s, "other-host:1:x:y", now=lease.utcnow() + lease.LEASE_TTL * 2)
        assert lease.worker_running(s)  # 其他電腦或容器：只看心跳
        lease.renew(s, "other-host:1:x:y", now=lease.utcnow() - lease.LEASE_TTL * 2)
        assert not lease.worker_running(s)


def test_mcp_command_checks_the_service(env, tmp_path):
    atlas, _, key = env
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\nephemeral_idle_minutes: 0.01\ntargets: []\n", encoding="utf-8")
    transport = StdioTransport(sys.executable, ["-m", "fileatlas", "-c", str(cfg), "mcp"],
                               env={**os.environ, "PYTHONUTF8": "1", "FILEATLAS_API_KEY": key("codex")})

    async def go():
        async with Client(transport) as c:
            assert len(await c.list_tools()) == 2  # 服務沒開時 agent 仍能啟動它，只是不能查詢
            with pytest.raises(ToolError, match="service|服務"):
                await c.call_tool("fileatlas_query", {"action": "list_targets"})
            # 閒置超過臨時服務的時限（0.6 秒）仍要能用：Codex 不會重新啟動已結束的 MCP，只會一直回報連線中斷
            await asyncio.sleep(3)
            assert len(await c.list_tools()) == 2

    asyncio.run(go())


def test_mcp_command_exits_when_the_agent_closes(env, tmp_path):
    """沒有閒置逾時，就靠 stdin 關閉結束；agent 當掉也不能留下行程。"""
    atlas, _, key = env
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets: []\n", encoding="utf-8")
    p = subprocess.run([sys.executable, "-m", "fileatlas", "-c", str(cfg), "mcp"], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=60, check=False,
                       env={**os.environ, "PYTHONUTF8": "1", "FILEATLAS_API_KEY": key("codex")})
    assert p.returncode == 0, p.stderr


def test_oversized_request_is_refused_before_it_is_parsed(env):
    """內容大小要在解析與寫入紀錄之前就擋下。"""
    atlas, svc, key = env
    body = json.dumps({"title": "t", "ops": [{"op": "remove", "source": "x" * 5_000_000}]}).encode()
    client = TestClient(build_web_app(svc), headers={"Authorization": f"Bearer {key('big')}"})
    assert client.post("/targets/t/plans", content=body).status_code == 413
    assert client.post("/targets/t/plans", content=iter([body])).status_code == 413  # 沒有 Content-Length
    assert client.post("/mcp", content=body).status_code == 413
    with atlas.sf() as s:
        assert s.scalar(select(func.count()).select_from(AuditLog)) == 0
