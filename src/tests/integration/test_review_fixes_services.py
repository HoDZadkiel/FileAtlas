"""程式碼審查發現的問題（services）：核准與拒絕同時發生、提出計畫的欄位、極端的查詢值、反斜線路徑、重用的 id、次數上限。"""

from __future__ import annotations

import getpass
import sys
import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from fileatlas.executor.runner import Executor
from fileatlas.platform.user import current_user
from fileatlas.services import atlas as atlas_module
from fileatlas.services import plan_admin
from fileatlas.services.errors import BadRequest, NotFound, TooManyRequests
from fileatlas.services.shaping import dt_to_ns, parse_iso
from fileatlas.store.models import Entry, Plan, PlanOp
from tests.conftest import write_file
from tests.integration.test_executor import ws  # noqa: F401 — ws 是 fixture
from tests.integration.test_executor_safety import plan_status
from tests.integration.test_service import audits, call, env  # noqa: F401 — env 是 fixture

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows 的檔名不能有反斜線")

# ---- 核准與拒絕 -----------------------------------------------------------------


def test_approve_does_not_overwrite_a_reject(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}], approve=False)
    real = plan_admin.check_preconditions

    def rejected_meanwhile(*args, **kw):  # noqa: ANN002, ANN003, ANN202
        with atlas.sf() as other:
            plan_admin.reject(other, pid, "不要")
        return real(*args, **kw)

    monkeypatch.setattr(plan_admin, "check_preconditions", rejected_meanwhile)
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="rejected"):
        plan_admin.approve(s, pid)
    with atlas.sf() as s:
        p = s.get(Plan, pid)
        assert (p.status, p.notes) == ("rejected", "不要")


def test_reject_does_not_overwrite_a_running_plan(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    real = plan_admin.current_user

    def started_meanwhile():  # noqa: ANN202
        with atlas.sf() as other:
            Executor(atlas.sf, atlas.settings)._acquire(other, pid, ("approved",))
        return real()

    monkeypatch.setattr(plan_admin, "current_user", started_meanwhile)
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="executing"):
        plan_admin.reject(s, pid)
    assert plan_status(atlas, pid) == "executing"


@pytest.mark.parametrize("error", [KeyError("uid not found: 1000"), OSError("No username set in the environment")])
def test_plan_can_be_approved_by_a_uid_without_an_account(ws, monkeypatch, error):  # noqa: F811
    """Docker 設了 PUID 時，容器裡沒有這個 uid 的帳號。"""
    def fail():  # noqa: ANN202
        raise error

    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}], approve=False)
    monkeypatch.setattr(getpass, "getuser", fail)
    with atlas.sf() as s:
        plan_admin.approve(s, pid)
        p = s.get(Plan, pid)
        assert p.status == "approved" and p.decided_by == current_user() and p.decided_by


# ---- 提出計畫 -------------------------------------------------------------------


@pytest.mark.parametrize("op", [
    {"op": "move", "source": "public/readme.txt", "dest": "public"},
    {"op": "move", "source": "public/readme.txt"},
    {"op": "move", "source": "public/readme.txt", "dest_dir": None},
])
def test_move_without_a_destination_is_refused(env, op):  # noqa: F811
    atlas, svc, key = env
    with pytest.raises(BadRequest):
        call(svc, "propose_plan", key("a"), target="t", title="t", ops=[op])
    with atlas.sf() as s:
        assert s.scalar(select(func.count()).select_from(Plan)) == 0


def test_move_to_the_root_needs_an_explicit_empty_string(env):  # noqa: F811
    atlas, svc, key = env
    r = call(svc, "propose_plan", key("a"), target="t", title="t",
             ops=[{"op": "move", "source": "public/readme.txt", "dest_dir": ""}, {"op": "mkdir", "name": "new"}])
    assert r["plan_id"]


# ---- 極端的查詢值 ---------------------------------------------------------------


@pytest.mark.parametrize("params", [
    {"modified_before": "9999-12-31"}, {"modified_after": "0001-01-01"}, {"modified_after": "0001-01-01T00:00:00+14:00"},
    {"modified_before": "9999-12-31T23:59:59-12:00"}, {"min_size": -(2**70)}, {"max_size": 2**70},
])
def test_open_ended_search_bounds_match_everything(env, params):  # noqa: F811
    atlas, svc, key = env
    k = key("a")
    everything = call(svc, "search_files", k, target="t", kind="file", limit=100)["items"]
    assert len(call(svc, "search_files", k, target="t", kind="file", limit=100, **params)["items"]) == len(everything) > 5


@pytest.mark.parametrize("params", [{"modified_after": "9999-12-31"}, {"modified_before": "0001-01-01"}, {"min_size": 2**70}])
def test_impossible_search_bounds_match_nothing(env, params):  # noqa: F811
    atlas, svc, key = env
    assert call(svc, "search_files", key("a"), target="t", kind="file", **params)["items"] == []


def test_other_huge_numbers_do_not_crash(env):  # noqa: F811
    atlas, svc, key = env
    k = key("a")
    for days in (10**6, 2**70):
        assert call(svc, "get_stats", k, target="t", stale_days=days)
    assert call(svc, "find_duplicates", k, target="t", min_size=2**70)["items"] == []
    for tool, arg in (("get_plan", "plan_id"), ("get_file_info", "id")):
        for value in (2**63, 2**70, -(2**70)):
            with pytest.raises(NotFound):
                call(svc, tool, k, target="t", **{arg: value})


def test_dates_are_clamped_to_what_the_database_can_hold():
    assert dt_to_ns(datetime(9999, 12, 31, tzinfo=UTC)) == 2**63 - 1
    assert dt_to_ns(datetime(1, 1, 1, tzinfo=UTC)) == -(2**63)
    assert parse_iso("0001-01-01T00:00:00+14:00", "since").year == 1


# ---- 名稱中有反斜線 -------------------------------------------------------------


@posix_only
def test_paths_with_backslashes_can_be_used_as_returned(env):  # noqa: F811
    atlas, svc, key = env
    write_file(atlas.root / "a\\b" / "inner.txt", "x")
    atlas.scan()
    k = key("a")
    tree = call(svc, "get_tree", k, target="t", depth=1)["tree"]
    assert "a\\b" in [c["name"] for c in tree["children"]]
    assert [c["name"] for c in call(svc, "get_tree", k, target="t", path="a\\b")["tree"]["children"]] == ["inner.txt"]
    assert call(svc, "get_file_info", k, target="t", path="a\\b/inner.txt")
    r = call(svc, "propose_plan", k, target="t", title="t",
             ops=[{"op": "move", "source": "public/readme.txt", "dest_dir": "a\\b"}])
    with atlas.sf() as s:
        assert s.scalar(select(PlanOp.dst_rel_path).where(PlanOp.plan_id == r["plan_id"])) == "a\\b/readme.txt"
    # Windows 寫法仍可使用
    assert call(svc, "get_file_info", k, target="t", path="public\\readme.txt")
    assert call(svc, "propose_plan", k, target="t", title="t",
                ops=[{"op": "move", "source": "public\\img0.jpg", "dest_dir": "人事資料\\薪資"}])


@posix_only
def test_backslash_fallback_does_not_reveal_paths_outside_the_scope(env):  # noqa: F811
    atlas, svc, key = env
    write_file(atlas.root / "hidden\\dir" / "x.txt", "x")
    atlas.scan()
    k = key("a", scope={"t": ["public"]})
    errors = []
    for path in ("hidden\\dir", "nothing\\dir"):
        with pytest.raises(NotFound) as err:
            call(svc, "get_tree", k, target="t", path=path)
        errors.append(str(err.value).replace(path, "X"))
    assert errors[0] == errors[1]


# ---- 重用的 id ------------------------------------------------------------------


def test_get_plan_ignores_an_entry_that_reuses_the_id(env):  # noqa: F811
    atlas, svc, key = env
    k = key("a", display="masked", mode="full")
    write_file(atlas.root / "public" / "zz-new.txt", "zz")
    atlas.scan()
    src = atlas.entry("public/zz-new.txt")
    listed = call(svc, "search_files", k, target="t", kind="file", limit=100)["items"]
    pid = call(svc, "propose_plan", k, target="t", title="t", ops=[{"op": "remove", "source_id": src.id}])["plan_id"]
    assert call(svc, "get_plan", k, target="t", plan_id=pid)["ops"][0]["source"] in [i["path"] for i in listed]
    with atlas.sf() as s:  # 移除後，同一個 id 給了別的項目
        e = s.get(Entry, src.id)
        e.rel_path, e.name = "gone/other.txt", "other.txt"
        s.commit()
    source = call(svc, "get_plan", k, target="t", plan_id=pid)["ops"][0]["source"]
    assert source and "other" not in source and "zz-new" not in source


def test_file_info_does_not_show_the_history_of_a_reused_id(env):  # noqa: F811
    atlas, svc, key = env
    k = key("a")
    p = atlas.root / "zz-secret.txt"
    write_file(p, "old")
    atlas.scan()
    old_id = atlas.entry("zz-secret.txt").id
    p.unlink()
    atlas.scan()
    write_file(atlas.root / "new.txt", "brand new")
    atlas.scan()
    e = atlas.entry("new.txt")
    if atlas.engine.dialect.name == "sqlite":
        assert e.id == old_id
    changes = call(svc, "get_file_info", k, target="t", id=e.id)["entry"]["recent_changes"]
    assert [c["change"] for c in changes] == ["added"] and "zz-secret" not in str(changes)


# ---- 內文搜尋的次數上限 ----------------------------------------------------------


def test_parallel_text_searches_cannot_exceed_the_limit(env, monkeypatch):  # noqa: F811
    atlas, svc, key = env
    monkeypatch.setattr(atlas_module, "TEXT_SEARCH_LIMITS", ((timedelta(minutes=10), 3),))
    atlas.reconfigure(content_index=True)
    k, barrier, results = key("a"), threading.Barrier(8), []

    def search() -> None:
        barrier.wait()
        try:
            call(svc, "search_files", k, target="t", text="預算")
            results.append("ok")
        except TooManyRequests:
            results.append("limited")
        except Exception as exc:  # noqa: BLE001
            results.append(repr(exc))

    threads = [threading.Thread(target=search) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["limited"] * 5 + ["ok"] * 3


def test_text_search_is_audited_once_with_its_result(env):  # noqa: F811
    atlas, svc, key = env
    atlas.reconfigure(content_index=True)
    k = key("a")
    call(svc, "search_files", k, target="t", text="預算")
    with pytest.raises(BadRequest):
        call(svc, "search_files", k, target="t", text="預算", cursor="壞掉的 cursor")
    ok, bad = [a for a in audits(atlas) if a.tool == "search_files"]
    assert ok.status == "ok" and ok.error is None and ok.params["text"] == "預算" and ok.est_tokens
    assert bad.status != "ok" and bad.error


def test_unfinished_text_search_still_counts(env, monkeypatch):  # noqa: F811
    """行程在搜尋途中結束：先寫入的紀錄仍計入次數。"""
    atlas, svc, key = env
    monkeypatch.setattr(atlas_module, "TEXT_SEARCH_LIMITS", ((timedelta(minutes=10), 1),))
    atlas.reconfigure(content_index=True)
    k = key("a")
    monkeypatch.setattr(svc, "_audit", lambda *a, **kw: None)
    call(svc, "search_files", k, target="t", text="預算")
    monkeypatch.undo()
    monkeypatch.setattr(atlas_module, "TEXT_SEARCH_LIMITS", ((timedelta(minutes=10), 1),))
    with pytest.raises(TooManyRequests):
        call(svc, "search_files", k, target="t", text="預算")
