"""核准時取消部分步驟（D64）：沒有勾選的不能動到，也不能讓使用者或 AI 以為全部做完了。"""

from __future__ import annotations

import pytest
from sqlalchemy import select, update

from fileatlas.executor.runner import Executor
from fileatlas.services import plan_admin
from fileatlas.services.auth import create_key
from fileatlas.services.factory import build_service
from fileatlas.store.audit import list_audit
from fileatlas.store.models import Plan, PlanOp
from tests.conftest import write_file
from tests.integration.test_app_admin import POST
from tests.integration.test_approvals import ws  # noqa: F401 — fixture
from tests.integration.test_executor_m15 import cli, pws  # noqa: F401 — fixture
from tests.integration.test_sec2_plans import pseudonym

SORT = [
    {"op": "mkdir", "name": "新"},
    {"op": "mkdir", "dest_dir": "新", "name": "內"},
    {"op": "move", "source": "000.txt", "dest_dir": "新/內"},
    {"op": "move", "source": "001.txt", "dest_dir": "新"},
    {"op": "remove", "source": "002.txt"},
    {"op": "remove", "source": "003.txt"},
]


def states(atlas, pid: int) -> list[str]:
    with atlas.sf() as s:
        return list(s.scalars(select(PlanOp.status).where(PlanOp.plan_id == pid).order_by(PlanOp.seq)))


def approve(c, pid: int, files: int, skip: list[int]):  # noqa: ANN201
    return c.post(f"/api/approvals/{pid}/approve", headers=POST, json={"files": files, "skip": skip})


def test_only_the_selected_steps_run_and_undo_leaves_the_rest_alone(ws):
    atlas, root, propose, client, _ = ws
    pid, c = propose(SORT)["plan_id"], client()
    assert approve(c, pid, 1, [4, 5]).status_code == 200
    ex = Executor(atlas.sf, atlas.settings)
    assert ex.execute(pid) == "succeeded"  # 使用者自己取消的不算沒做完
    assert states(atlas, pid) == ["done", "done", "done", "cancelled", "cancelled", "done"]
    assert (root / "新/內/000.txt").exists() and (root / "001.txt").exists() and (root / "002.txt").exists()
    assert not (root / "003.txt").exists()
    seen = c.get(f"/api/approvals/{pid}").json()
    assert [o["status"] for o in seen["ops"]].count("cancelled") == 2
    with atlas.sf() as s:
        assert list_audit(s, tool="plan.approve")[0].params["skip"] == [4, 5]
    assert ex.undo(pid, op_seq=6) == "partially_done"
    assert ex.undo(pid) == "undone"
    assert (root / "000.txt").exists() and (root / "003.txt").exists() and states(atlas, pid).count("cancelled") == 2


def test_undoing_one_step_does_not_count_cancelled_steps_as_unfinished(ws):
    """還原被擋下時會重算狀態：取消的步驟不能讓成功的計畫變成「部分完成」。"""
    atlas, _, propose, client, _ = ws
    pid = propose(SORT)["plan_id"]
    approve(client(), pid, 1, [5])
    ex = Executor(atlas.sf, atlas.settings)
    ex.execute(pid)
    with pytest.raises(Exception, match="沒有已完成"):
        ex.undo(pid, op_seq=5)
    with atlas.sf() as s:
        assert s.get(Plan, pid).status == "succeeded"


def test_steps_that_need_a_cancelled_step_go_with_it(ws):
    """不建立資料夾，就沒有地方可以搬。畫面要先顯示，後端也不能自行多取消或照樣執行。"""
    atlas, _, propose, client, _ = ws
    pid, c = propose(SORT)["plan_id"], client()
    seen = c.get(f"/api/approvals/{pid}", params={"skip": "1,5"}).json()
    assert [o["blocked_by"] for o in seen["ops"]] == [None, 1, 1, 1, None, None]
    assert seen["skip"] == [1, 5] and seen["removal"]["files"] == 1 and seen["problems"] == []
    r = approve(c, pid, 1, [1, 5])
    assert r.status_code == 400 and "#2 需要 #1" in r.json()["detail"]
    assert set(states(atlas, pid)) == {"pending"}
    assert approve(c, pid, 1, [1, 2, 3, 4, 5]).status_code == 200


def test_a_step_that_reuses_a_freed_name_needs_the_step_that_frees_it(ws):
    """a 改名讓出名稱、b 改用那個名稱：取消前一步後，後一步會撞到還在原位的 a。"""
    _, _, propose, client, _ = ws
    pid = propose([{"op": "rename", "source": "000.txt", "name": "old.txt"},
                   {"op": "rename", "source": "001.txt", "name": "000.txt"}])["plan_id"]
    seen = client().get(f"/api/approvals/{pid}", params={"skip": "1"}).json()
    assert [o["blocked_by"] for o in seen["ops"]] == [None, 1]


def test_what_will_be_removed_is_counted_from_the_selection(ws):
    """畫面顯示的數量就是會移走的數量：勾選和數量對不上，代表使用者看到的不是這一份。"""
    atlas, _, propose, client, _ = ws
    pid, c = propose()["plan_id"], client()  # 25 個移除
    assert c.get(f"/api/approvals/{pid}", params={"skip": "1,2"}).json()["removal"]["files"] == 23
    assert approve(c, pid, 25, [1, 2]).status_code == 400
    assert approve(c, pid, 23, []).status_code == 400
    assert approve(c, pid, 23, [1, 2]).status_code == 200


def test_cancelling_everything_or_an_unknown_step_is_refused(ws):
    atlas, _, propose, client, _ = ws
    pid, c = propose(SORT)["plan_id"], client()
    r = approve(c, pid, 0, [1, 2, 3, 4, 5, 6])
    assert r.status_code == 400 and "拒絕" in r.json()["detail"]
    assert approve(c, pid, 2, [99]).status_code == 400
    assert c.get(f"/api/approvals/{pid}", params={"skip": "x"}).status_code == 422
    assert states(atlas, pid) == ["pending"] * 6


def test_a_changed_file_can_be_left_out_instead_of_rejecting_everything(ws):
    atlas, root, propose, client, _ = ws
    pid, c = propose(SORT)["plan_id"], client()
    write_file(root / "002.txt", "changed after the plan was proposed")
    atlas.scan()
    assert "#5" in c.get(f"/api/approvals/{pid}").json()["problems"][0]
    assert approve(c, pid, 2, []).status_code == 400
    assert c.get(f"/api/approvals/{pid}", params={"skip": "5"}).json()["problems"] == []
    assert approve(c, pid, 1, [5]).status_code == 200
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "succeeded"


def test_a_plan_with_permanent_deletion_still_cannot_be_approved_in_the_window(ws):
    """D42：取消永久刪除的那一步也一樣，整份都要到 CLI。"""
    atlas, _, propose, client, _ = ws
    pid = propose([{"op": "remove", "source": "000.txt", "permanent": True}, {"op": "remove", "source": "001.txt"}])["plan_id"]
    assert approve(client(), pid, 1, [1]).status_code == 400
    assert states(atlas, pid) == ["pending", "pending"]


def test_the_agent_learns_what_was_not_done(ws):
    """狀態是 succeeded：只看狀態的 AI 會告訴使用者全部完成了。"""
    atlas, _, propose, client, _ = ws
    with atlas.sf() as s:
        key = create_key(s, "other", None, "full", "clear", False)[1]
    svc = build_service(atlas.settings, atlas.sf)
    pid = propose(SORT, key=key)["plan_id"]
    approve(client(), pid, 1, [4, 5])
    Executor(atlas.sf, atlas.settings).execute(pid)
    got = svc.invoke("get_plan", key, "test", target="t", plan_id=pid)
    assert got["status"] == "succeeded" and "取消了 2 個操作" in got["next_step"]
    assert [o["seq"] for o in got["ops"] if o["status"] == "cancelled"] == [4, 5]
    [row] = svc.invoke("list_plans", key, "test", target="t")["items"]
    assert row["ops"] == {"mkdir": 2, "move": 1, "remove": 1}


@pytest.fixture
def masked(ws):  # noqa: F811
    """假名模式的 key 提出計畫。sub/000.txt 已經存在，key 不能知道。"""
    atlas, root, propose, client, _ = ws
    write_file(root / "sub" / "000.txt", "old")
    atlas.reconfigure(max_mode="full", replaceable=[{"ext": ["txt"]}])
    atlas.scan()
    with atlas.sf() as s:
        key = create_key(s, "hidden", None, "full", "masked", False)[1]
    svc = build_service(atlas.settings, atlas.sf)
    ids = [atlas.entry(f"{i:03d}.txt").id for i in range(4)]
    return atlas, root, lambda ops: propose(ops, key=key)["plan_id"], client, ids, pseudonym(svc, atlas, "sub")


def test_a_masked_agent_cannot_learn_names_from_which_steps_were_cancelled(masked):
    """一份計畫猜很多名稱：只取消撞名的那幾步，agent 看哪幾步沒有執行，就知道哪些名稱真的存在。"""
    atlas, _, propose, client, ids, _ = masked
    pid, c = propose([{"op": "mkdir", "name": "猜錯"}, {"op": "mkdir", "name": "sub"},
                      {"op": "remove", "source_id": ids[3]}]), client()
    seen = c.get(f"/api/approvals/{pid}").json()
    assert seen["whole"] is True and "#2" in seen["problems"][0]
    r = approve(c, pid, 1, [2])
    assert r.status_code == 400 and "#2" in r.json()["detail"] and "真實名稱" in r.json()["detail"]
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="真實名稱"):  # CLI 走同一個檢查
        plan_admin.approve(s, pid, skip={2})
    assert set(states(atlas, pid)) == {"pending"}
    assert c.post(f"/api/approvals/{pid}/reject", headers=POST).status_code == 200


def test_a_masked_agent_cannot_learn_that_a_file_would_be_replaced(masked):
    """會取代＝目的資料夾裡有同名的檔案：單獨取消這一步，和撞名一樣會透露。其他步驟仍可以取消。"""
    atlas, _, propose, client, ids, sub = masked
    ops = [{"op": "move", "source_id": ids[0], "dest_dir": sub, "replace": True},
           {"op": "move", "source_id": ids[1], "dest_dir": sub, "replace": True},
           {"op": "remove", "source_id": ids[2]}]
    pid, c = propose(ops), client()
    seen = c.get(f"/api/approvals/{pid}").json()
    assert [o["locked"] for o in seen["ops"]] == [True, False, False] and seen["whole"] is False
    assert seen["problems"] == []
    assert approve(c, pid, 1, [1]).status_code == 400
    assert approve(c, pid, c.get(f"/api/approvals/{pid}", params={"skip": "2"}).json()["removal"]["files"], [2]).status_code == 200
    assert states(atlas, pid) == ["pending", "cancelled", "pending"]


def test_a_masked_plan_can_still_leave_out_a_changed_file(masked):
    """來源變動和名稱無關，agent 本來就查得到：不必因此整份重來。"""
    atlas, root, propose, client, ids, _ = masked
    pid, c = propose([{"op": "remove", "source_id": ids[1]}, {"op": "remove", "source_id": ids[2]}]), client()
    write_file(root / "001.txt", "changed after the plan was proposed")
    atlas.scan()
    assert c.get(f"/api/approvals/{pid}").json()["whole"] is False
    assert approve(c, pid, 1, [1]).status_code == 200


def test_an_agent_that_sees_real_names_can_have_any_step_cancelled(ws):
    atlas, root, propose, client, _ = ws
    pid, c = propose([{"op": "mkdir", "name": "sub"}, {"op": "remove", "source": "003.txt"}])["plan_id"], client()
    write_file(root / "sub" / "x.txt")
    atlas.scan()
    seen = c.get(f"/api/approvals/{pid}").json()
    assert seen["problems"] and seen["whole"] is False and not any(o["locked"] for o in seen["ops"])
    assert approve(c, pid, 1, [1]).status_code == 200


def test_an_interrupted_plan_keeps_cancelled_steps_cancelled(ws):
    atlas, root, propose, client, _ = ws
    pid = propose(SORT)["plan_id"]
    approve(client(), pid, 1, [5])
    with atlas.sf() as s:  # 一步都還沒做就中斷
        s.execute(update(Plan).where(Plan.id == pid).values(status="executing", heartbeat_at=None))
        s.commit()
    Executor(atlas.sf, atlas.settings).recover(pid, force=True)
    assert states(atlas, pid) == ["skipped"] * 4 + ["cancelled", "skipped"]
    assert (root / "002.txt").exists()


def test_cli_can_skip_steps_and_asks_for_the_remaining_count(pws, cli):
    """永久刪除（D42）：確認字串是真正會刪除的數量，不是整份計畫的數量。"""
    atlas, root, propose, _, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True},
                   {"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    assert cli("plan", "approve", pid, "--skip", "2", input="DELETE 3\n").exit_code == 1
    r = cli("plan", "approve", pid, "--skip", "2", input="DELETE 1\n")
    assert r.exit_code == 0 and "不會執行：#2" in r.output
    assert ex.execute(pid) == "succeeded"
    assert not (root / "inbox/a.txt").exists() and (root / "inbox/sub/c.txt").exists()
    assert "[cancelled]" in cli("plan", "show", pid).output


def test_cli_shows_which_steps_go_with_the_skipped_one(pws, cli):
    atlas, root, propose, _, _ = pws
    pid = propose([{"op": "mkdir", "name": "new"}, {"op": "move", "source": "inbox/a.txt", "dest_dir": "new"},
                   {"op": "remove", "source": "keep.txt"}])["plan_id"]
    assert cli("plan", "approve", pid, "--yes", "--skip", "1", "--skip", "3").exit_code == 1  # 全部取消
    r = cli("plan", "approve", pid, "--yes", "--skip", "1")
    assert r.exit_code == 0 and "#2（需要 #1）" in r.output
    assert states(atlas, pid) == ["cancelled", "cancelled", "pending"]


def test_cli_explains_why_a_step_of_a_masked_plan_cannot_be_skipped(pws, cli):  # noqa: F811
    """要在詢問確認之前說明；真實路徑只顯示在畫面上，不寫進 agent 查得到的紀錄。"""
    atlas, _, propose, _, _ = pws
    with atlas.sf() as s:
        key = create_key(s, "hidden", None, "full", "masked", False)[1]
    svc = build_service(atlas.settings, atlas.sf)
    pid = svc.invoke("propose_plan", key, "test", target="t", title="t", ops=[
        {"op": "mkdir", "name": "inbox"}, {"op": "remove", "source_id": atlas.entry("keep.txt").id}])["plan_id"]
    r = cli("plan", "approve", pid, "--yes", "--skip", "1")
    assert r.exit_code == 1 and "不能單獨取消 #1" in r.output
    assert states(atlas, pid) == ["pending", "pending"]


def test_approval_itself_refuses_an_incomplete_selection(ws):
    """檢查在 plan_admin.approve：不能只靠畫面或 CLI 先補齊。"""
    atlas, _, propose, _, _ = ws
    pid = propose(SORT)["plan_id"]
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="一起取消"):
        plan_admin.approve(s, pid, skip={1})
    assert states(atlas, pid) == ["pending"] * 6
