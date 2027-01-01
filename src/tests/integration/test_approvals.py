"""計畫確認視窗（D54）：agent 提出計畫後由使用者在視窗核准；設定 App 與 agent 都不能核准，永久刪除仍只在 CLI。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from fileatlas.app.approvals import ApprovalPrompter
from fileatlas.app.server import create_admin_app
from fileatlas.executor.runner import Executor
from fileatlas.idle import IdleWatcher
from fileatlas.services import plan_admin
from fileatlas.services.auth import create_key
from fileatlas.services.factory import build_service
from fileatlas.store.models import AuditLog, Plan
from fileatlas.store.targets import sync_targets
from tests.conftest import write_file
from tests.integration.test_app_admin import HOST, PORT, POST, FakeController, login

FILES = 25  # 超過 remove_confirm_files（20）：在 CLI 要輸入 REMOVE 25


@pytest.fixture
def ws(tmp_path, make_atlas):
    root = tmp_path / "ws"
    for i in range(FILES):
        write_file(root / f"{i:03d}.txt", str(i))
    atlas = make_atlas(root, max_mode="full", max_remove="permanent", allow_permanent_remove=True)
    atlas.scan()
    with atlas.sf() as s:
        key = create_key(s, "agent", None, "full", "clear", False, None, "permanent", None)[1]
    svc = build_service(atlas.settings, atlas.sf)

    def propose(ops=None, key=key, **kw):
        ops = ops or [{"op": "remove", "source": f"{i:03d}.txt"} for i in range(FILES)]
        return svc.invoke("propose_plan", key, "test", target="t", ops=ops, **{"title": "整理", **kw})

    config = tmp_path / "fileatlas.yaml"
    config.write_text("targets: []\n", encoding="utf-8")

    def client(approvals=True):
        app = create_admin_app(atlas.sf, atlas.settings, FakeController(config), PORT, "one-time-token", approvals=approvals)
        return login(TestClient(app, base_url=HOST))

    return atlas, root, propose, client, config


def status(atlas, plan_id: int) -> str:
    with atlas.sf() as s:
        return s.get(Plan, plan_id).status


def approve_before_write(atlas, monkeypatch, plan_id: int) -> None:
    """下一次決定在檢查狀態之後、寫入之前，先由別處核准同一份 Plan。"""
    real = plan_admin.current_user

    def approved_elsewhere() -> str:
        monkeypatch.setattr(plan_admin, "current_user", real)
        with atlas.sf() as s:
            plan_admin.approve(s, plan_id, f"REMOVE {FILES}")
        return real()

    monkeypatch.setattr(plan_admin, "current_user", approved_elsewhere)


def test_one_click_approves_a_large_removal_and_it_runs(ws):
    atlas, root, propose, client, _ = ws
    pid, c = propose()["plan_id"], client()
    assert [p["id"] for p in c.get("/api/approvals").json()["items"]] == [pid]
    seen = c.get(f"/api/approvals/{pid}").json()
    assert seen["removal"]["files"] == FILES and len(seen["ops"]) == FILES and seen["problems"] == []
    assert c.post(f"/api/approvals/{pid}/approve", headers=POST, json={"files": FILES}).status_code == 200
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "succeeded"
    assert not (root / "000.txt").exists() and len(list((root / ".fileatlasdelete").rglob("*.txt"))) == FILES
    with atlas.sf() as s:
        row = s.scalar(select(AuditLog).where(AuditLog.tool == "plan.approve"))
        assert (row.interface, row.status, row.params["plan_id"]) == ("app", "ok", pid)


def test_stale_index_is_shown_before_deciding(ws):
    """計畫只會列出掃描當時的檔案：過期時要在核准前讓使用者知道，決定之後就不用。"""
    from tests.integration.test_index_warning import age

    atlas, _, propose, client, _ = ws
    pid, c = propose()["plan_id"], client()
    assert c.get(f"/api/approvals/{pid}").json()["index"].keys() == {"as_of"}
    age(atlas, days=3)
    index = c.get(f"/api/approvals/{pid}").json()["index"]
    assert index["codes"] == ["overdue"] and "warning" not in index  # 文字由畫面依語言顯示
    c.post(f"/api/approvals/{pid}/reject", headers=POST)
    assert c.get(f"/api/approvals/{pid}").json()["index"] is None


def test_what_the_user_saw_must_still_be_what_runs(ws):
    atlas, _, propose, client, _ = ws
    pid, c = propose()["plan_id"], client()
    assert c.post(f"/api/approvals/{pid}/approve", headers=POST, json={"files": FILES - 1}).status_code == 400
    assert status(atlas, pid) == "pending_approval"


def test_permanent_deletion_cannot_be_approved_in_the_window(ws):
    atlas, root, propose, client, _ = ws
    pid = propose([{"op": "remove", "source": "000.txt", "permanent": True}])["plan_id"]
    c = client()
    assert c.get(f"/api/approvals/{pid}").json()["permanent"] is True
    r = c.post(f"/api/approvals/{pid}/approve", headers=POST, json={"files": 0})
    assert r.status_code == 400 and f"plan approve {pid}" in r.json()["detail"]
    assert status(atlas, pid) == "pending_approval" and (root / "000.txt").exists()


def test_reject_explains_when_the_plan_was_approved_meanwhile(ws, monkeypatch):
    atlas, _, propose, client, _ = ws
    pid, c = propose()["plan_id"], client()
    approve_before_write(atlas, monkeypatch, pid)
    r = c.post(f"/api/approvals/{pid}/reject", headers=POST)
    assert r.status_code == 400 and "不能拒絕" in r.json()["detail"]
    assert status(atlas, pid) == "approved"


def test_reject_leaves_files_alone_and_cannot_cancel_an_approved_plan(ws):
    atlas, root, propose, client, _ = ws
    first, second, c = propose()["plan_id"], propose()["plan_id"], client()
    assert c.post(f"/api/approvals/{first}/reject", headers=POST).status_code == 200
    assert status(atlas, first) == "rejected" and (root / "000.txt").exists()
    c.post(f"/api/approvals/{second}/approve", headers=POST, json={"files": FILES})
    assert c.post(f"/api/approvals/{second}/reject", headers=POST).status_code == 400
    assert status(atlas, second) == "approved"


def test_approval_needs_the_window_session_and_does_not_exist_in_the_settings_app(ws):
    atlas, _, propose, client, _ = ws
    pid, c = propose()["plan_id"], client()
    url, body = f"/api/approvals/{pid}/approve", {"files": FILES}
    assert TestClient(c.app, base_url=HOST).post(url, headers=POST, json=body).status_code == 401
    assert c.post(url, json=body).status_code == 403  # 跨站表單
    assert client(approvals=False).post(url, headers=POST, json=body).status_code == 404
    assert status(atlas, pid) == "pending_approval"


def test_agent_text_cannot_disguise_the_window(ws):
    _, _, propose, client, _ = ws
    pid = propose(title="整理\u202egpj", rationale="第一行\n第二行\x1b[2J")["plan_id"]
    c = client()
    seen = c.get(f"/api/approvals/{pid}").json()
    assert seen["title"] == c.get("/api/approvals").json()["items"][0]["title"] == "整理<U+202E>gpj"
    assert seen["rationale"] == "第一行\n第二行<U+001B>[2J"


def test_blank_lines_cannot_push_the_rest_of_the_window_away(ws):
    """理由最多 2000 字：全部用來換行的話，警告與清單會被推到畫面外，只剩一句無害的說明和核准按鈕。"""
    _, _, propose, client, _ = ws
    pid = propose(rationale="建立資料夾。" + "\n \u3000" * 600 + "\n。")["plan_id"]
    assert client().get(f"/api/approvals/{pid}").json()["rationale"] == "建立資料夾。\n\n。"


def test_names_in_problems_are_neutralised_too(ws):
    atlas, root, propose, client, _ = ws
    write_file(root / "a\u202egpj.exe", "1")
    atlas.scan()
    pid = propose([{"op": "remove", "source": "a\u202egpj.exe"}])["plan_id"]
    write_file(root / "a\u202egpj.exe", "changed")
    atlas.scan()
    problems = client().get(f"/api/approvals/{pid}").json()["problems"]
    assert len(problems) == 1 and "a<U+202E>gpj.exe" in problems[0]


def test_removing_a_folder_is_flagged_because_unindexed_content_moves_too(ws):
    """數量只算索引中的檔案；移動資料夾時，被排除或還沒掃描到的內容也會跟著走，使用者要先知道。"""
    atlas, root, propose, client, _ = ws
    write_file(root / "clients" / "a.txt", "1")
    atlas.scan()
    c = client()

    def flagged(ops):
        return c.get(f"/api/approvals/{propose(ops)['plan_id']}").json()["folder_removal"]

    assert flagged([{"op": "remove", "source": "clients"}])
    assert not flagged([{"op": "remove", "source": "000.txt"}])
    assert not flagged([{"op": "remove", "source": "clients", "permanent": True}])  # 有沒索引的內容就不會執行


def ask_before_run(atlas, on: bool) -> None:
    atlas.settings.ask_before_run = on
    with atlas.sf() as s:
        sync_targets(s, atlas.settings)


def test_without_asking_a_plan_runs_directly(ws):
    """D55：使用者關閉詢問後，權限內的計畫（含移入隔離區）提出就執行；重新開啟後立刻恢復詢問。"""
    atlas, root, propose, _, _ = ws
    ask_before_run(atlas, False)
    r = propose()
    assert r["status"] == "approved"
    assert Executor(atlas.sf, atlas.settings).execute(r["plan_id"]) == "succeeded"
    assert not (root / "000.txt").exists()
    ask_before_run(atlas, True)
    assert propose([{"op": "mkdir", "dest_dir": "", "name": "new"}])["status"] == "pending_approval"


def test_permanent_deletion_and_masked_names_always_need_approval(ws):
    atlas, _, propose, _, _ = ws
    ask_before_run(atlas, False)
    assert propose([{"op": "remove", "source": "000.txt", "permanent": True}])["status"] == "pending_approval"
    with atlas.sf() as s:
        masked = create_key(s, "masked", None, "full", "masked", False, None, None, None)[1]
    assert propose([{"op": "mkdir", "dest_dir": "", "name": "guess"}], key=masked)["status"] == "pending_approval"


def test_observe_keys_still_only_suggest_without_asking(ws):
    atlas, _, propose, _, _ = ws
    ask_before_run(atlas, False)
    with atlas.sf() as s:
        key = create_key(s, "reader", None, "observe", "clear", False, None, None, None)[1]
    assert propose([{"op": "mkdir", "dest_dir": "", "name": "new"}], key=key)["status"] == "suggested"


class Child:
    def __init__(self) -> None:
        self.returncode = None

    def poll(self):  # noqa: ANN201
        return self.returncode


def test_the_window_opens_once_per_plan_and_misses_none(ws):
    atlas, _, propose, _, config = ws
    opened: list[Child] = []

    def popen(argv, **_kw):  # noqa: ANN001, ANN202
        assert "--approvals" in argv
        opened.append(Child())
        return opened[-1]

    p = ApprovalPrompter(atlas.sf, config, popen)
    p.check()
    assert not opened  # 沒有計畫就不打擾
    propose()
    p.check()
    p.check()
    assert len(opened) == 1 and p.is_open()
    propose()  # 視窗開著：由同一個視窗列出
    p.check()
    p.check()
    opened[0].returncode = 0
    p.check()
    p.check()
    assert len(opened) == 1  # 使用者關掉視窗（還沒決定）：不會一直重跳
    propose()
    p.check()
    assert len(opened) == 2
    propose()  # 剛好在關閉視窗時提出：視窗沒有機會列出
    opened[1].returncode = 0
    p.check()
    assert len(opened) == 3


def test_a_temporary_service_waits_while_the_window_is_open(ws):
    atlas, *_ = ws
    now, waiting, fired = [0.0], [True], []
    w = IdleWatcher(atlas.sf, 5, lambda: fired.append(1), clock=lambda: now[0], waiting=lambda: waiting[0])
    now[0] = 1000
    assert not w.check()
    waiting[0] = False
    now[0] = 1299
    assert not w.check()
    now[0] = 1300
    assert w.check() and fired
