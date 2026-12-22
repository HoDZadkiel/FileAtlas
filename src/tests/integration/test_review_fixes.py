"""專案檢視時發現的問題：undo 的狀態與結束碼、格式錯誤的 cursor、終端機輸出的控制字元。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from fileatlas.executor.runner import ExecutorError
from fileatlas.services.errors import BadRequest
from fileatlas.services.shaping import encode_cursor
from fileatlas.store.models import AuditLog, Plan, PlanOp, QuarantineItem, ScanError, utcnow
from tests.conftest import write_file
from tests.integration.test_executor import ws  # noqa: F401 — fixture
from tests.integration.test_executor_safety import cli  # noqa: F401 — fixture
from tests.integration.test_service import env  # noqa: F401 — fixture


# ---- undo ---------------------------------------------------------------


def test_undo_of_a_plan_that_did_nothing_keeps_it_failed(ws):  # noqa: F811
    """第一步就失敗、什麼都沒動過：標成「已還原」會讓人以為執行過。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    write_file(root / "inbox" / "a.txt", "changed")
    assert ex.execute(pid) == "failed"
    with pytest.raises(ExecutorError, match="沒有已完成的操作"):
        ex.undo(pid)
    with atlas.sf() as s:
        assert s.get(Plan, pid).status == "failed"


@pytest.mark.parametrize("args", [[], ["--op", "1"]])
def test_failed_undo_exits_nonzero_and_is_audited_as_error(cli, args):  # noqa: F811
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    ex.execute(pid)
    write_file(root / "inbox" / "a.txt", "原位置又有了新檔案")
    r = run("plan", "undo", str(pid), "--yes", *args)
    assert r.exit_code == 1 and "undo 失敗" in r.output
    with atlas.sf() as s:
        assert s.scalar(select(AuditLog.status).where(AuditLog.tool == "plan.undo")) == "error"


def test_undo_of_one_step_succeeds_even_though_the_plan_is_only_partly_undone(cli):  # noqa: F811
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a2.txt"},
                {"op": "rename", "source": "inbox/b.txt", "name": "b2.txt"}])
    ex.execute(pid)
    assert run("plan", "undo", str(pid), "--op", "1", "--yes").exit_code == 0


# ---- cursor -------------------------------------------------------------

BIG = 2**70
SEARCH = {"s": "path", "o": "asc"}


@pytest.mark.parametrize("tool,cursor", [
    ("find_duplicates", {"offset": "abc"}), ("find_duplicates", {"offset": None}), ("find_duplicates", {"offset": [1]}),
    ("find_duplicates", {"offset": -1}), ("find_duplicates", {"offset": BIG}), ("find_duplicates", {}),
    ("get_changes", {"before": "abc"}), ("get_changes", {"before": {}}), ("get_changes", {"before": BIG}),
    ("get_changes", {"before": True}),
    ("search_files", SEARCH), ("search_files", {**SEARCH, "k": "a"}), ("search_files", {**SEARCH, "id": 1}),
    ("search_files", {**SEARCH, "k": None, "id": 1}), ("search_files", {**SEARCH, "k": 5, "id": 1}),
    ("search_files", {**SEARCH, "k": "a", "id": "x"}), ("search_files", {**SEARCH, "k": "a\x00", "id": 1}),
    ("search_files", {**SEARCH, "k": "\ud800", "id": 1}),
])
def test_malformed_cursor_is_a_bad_request(env, tool, cursor):  # noqa: F811
    _, svc, key = env
    with pytest.raises(BadRequest, match="cursor"):
        svc.invoke(tool, key("k"), "test", target="t", cursor=encode_cursor(cursor))


@pytest.mark.parametrize("raw", ["不是 base64", "e30", "W10", "WyJ" * 5, "W1tb" * 20000],
                         ids=["text", "empty", "list", "cut", "deep"])
def test_garbage_cursor_is_a_bad_request(env, raw):  # noqa: F811
    _, svc, key = env
    with pytest.raises(BadRequest, match="cursor"):
        svc.invoke("search_files", key("k"), "test", target="t", cursor=raw)


@pytest.mark.parametrize("sort,order", [("size", "desc"), ("modified", "asc"), ("name", "desc")])
def test_valid_cursors_still_page_through_everything(env, sort, order):  # noqa: F811
    _, svc, key = env
    k = key("k")
    seen, cursor = [], None
    while True:
        r = svc.invoke("search_files", k, "test", target="t", kind="any", sort=sort, order=order, limit=2, cursor=cursor)
        seen += [i["id"] for i in r["items"]]
        cursor = r["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(set(seen)) == r["total"] > 2


# ---- MCP 的類型篩選 ----------------------------------------------------------


def test_mcp_can_filter_changes_by_quarantined():
    """紀錄裡有 quarantined，工具的參數定義也要讓 agent 選得到。"""
    import asyncio

    from fileatlas.mcp.server import create_mcp

    tools = {t.name: t for t in asyncio.run(create_mcp(None).list_tools())}
    assert "quarantined" in str(tools["get_changes"].parameters)


# ---- 終端機輸出 -------------------------------------------------------------

EVIL = "x\x1b[2J\r\u202egpj.exe"


def test_lists_do_not_print_control_characters_from_names_or_agents(cli):  # noqa: F811
    """檔名與 agent 填的文字會出現在這些清單；控制字元可以清掉畫面或偽造內容。"""
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a2.txt"}])
    ex.execute(pid)
    with atlas.sf() as s:
        s.add(AuditLog(caller=EVIL, interface="rest", tool="search_files", params={"q": EVIL}, status="error", error=EVIL,
                       duration_ms=1))
        s.add(ScanError(run_id=1, rel_path=EVIL, error_type="io", message=EVIL))
        op = s.scalar(select(PlanOp).where(PlanOp.plan_id == pid))
        op.error, op.src_rel_path = EVIL, EVIL
        s.add(QuarantineItem(target_id=1, plan_id=pid, plan_op_id=op.id, kind="file", original_rel_path=EVIL,
                             quarantine_rel_path="q", expires_at=utcnow()))
        s.commit()
    for args in (["audit", "list", "--params"], ["runs", "show", "1"], ["oplog"], ["quarantine", "list"]):
        r = run(*args)
        assert r.exit_code == 0, r.output
        assert "gpj.exe" in r.output, args
        assert not {"\x1b", "\u202e"} & set(r.output) and "\r" not in r.output.replace("\r\n", "\n"), args
