"""查詢結果附上資料時間與過期警告（D62）。"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from fastmcp.exceptions import ToolError
from sqlalchemy import select, update

from fileatlas.api.app import create_app
from fileatlas.services.atlas import INDEXED_TOOLS
from fileatlas.services.errors import BadRequest, NotFound
from fileatlas.store.models import CONTENT_PENDING, Entry, ScanError, ScanRun, ScanTarget, WorkerLease, utcnow
from fileatlas.surveyor import lease
from fileatlas.surveyor.queue import enqueue
from tests.conftest import write_file
from tests.integration.test_interfaces import _mcp_call
from tests.integration.test_scope import HIDDEN
from tests.integration.test_service import SECRETS, call, env  # noqa: F401 — env 是 fixture

PARAMS = {
    "get_file_info": {"path": "public/readme.txt"},
    "propose_plan": {"title": "整理", "ops": [{"op": "mkdir", "dest_dir": "", "name": "new"}]},
}


def query_all(svc, k):
    return {t: call(svc, t, k, target="t", **PARAMS.get(t, {})) for t in sorted(INDEXED_TOOLS)}


def codes(svc, k, tool="get_tree", **params):
    return call(svc, tool, k, target="t", **params)["index"].get("codes", [])


def age(atlas, **delta):
    """把所有掃描往前移，等於之後一直沒有再掃描。"""
    d = timedelta(**delta)
    with atlas.sf() as s:
        for r in s.scalars(select(ScanRun)):
            r.queued_at, r.started_at, r.finished_at = r.queued_at - d, r.started_at - d, r.finished_at and r.finished_at - d
        s.commit()


def add_run(atlas, status, **kw):
    now = utcnow()
    with atlas.sf() as s:
        run = ScanRun(target_id=1, trigger="cron", status=status, queued_at=now, **{"started_at": now, **kw})
        s.add(run)
        s.commit()
        return run.id


def set_worker(atlas, alive: bool):
    with atlas.sf() as s:
        s.merge(WorkerLease(id=1, holder=lease.new_holder_id() if alive else None, started_at=utcnow(),
                            heartbeat_at=utcnow() if alive else None))
        s.commit()


def test_every_query_tool_reports_the_data_time_first(env):
    atlas, svc, key = env
    # 其餘四個不是查索引的結果；list_targets 是每個資料夾各一份
    assert set(svc.tool_names) - INDEXED_TOOLS == {"list_targets", "trigger_scan", "get_plan", "list_plans"}
    k = key("a")
    with atlas.sf() as s:
        started = s.scalar(select(ScanRun.started_at)).replace(tzinfo=None, microsecond=0)
    for tool, r in query_all(svc, k).items():
        assert next(iter(r)) == "index", tool
        assert r["index"] == {"as_of": f"{started.isoformat()}+00:00"}, tool  # 正常時只多一個時間
    (item,) = call(svc, "list_targets", k)["items"]
    assert item["index"] == {"as_of": f"{started.isoformat()}+00:00"}


def test_overdue_index_warns_in_every_result(env):
    atlas, svc, key = env
    age(atlas, days=3)
    for tool, r in query_all(svc, key("a")).items():
        assert r["index"]["codes"] == ["overdue"], tool
        assert "已錯過預定的更新" in r["index"]["warning"] and "立即掃描" in r["index"]["warning"]
    assert "trigger_scan" in call(svc, "get_tree", key("s", scan=True), target="t")["index"]["warning"]
    atlas.scan()
    assert codes(svc, key("b")) == []


def test_weekly_target_is_not_overdue_after_three_days(env):
    atlas, svc, key = env
    day = (utcnow().astimezone() - timedelta(days=4)).strftime("%a").lower()
    atlas.reconfigure(cron=f"0 3 * * {day}")
    age(atlas, days=3)
    assert codes(svc, key("a")) == []


def test_queued_scan_only_counts_when_a_worker_will_run_it(env):
    atlas, svc, key = env
    age(atlas, days=3)
    with atlas.sf() as s:
        enqueue(s, 1, "cron")
    k = key("a")
    set_worker(atlas, True)
    assert codes(svc, k) == []
    set_worker(atlas, False)
    assert codes(svc, k) == ["overdue"]


def test_failed_and_interrupted_scans(env):
    atlas, svc, key = env
    k = key("a")
    age(atlas, days=3)
    add_run(atlas, "failed", finished_at=utcnow(), notes="C:/機密/路徑 無法存取")
    r = call(svc, "get_tree", k, target="t")["index"]
    assert r["codes"] == ["scan_failed"] and "機密" not in json.dumps(r, ensure_ascii=False)  # 失敗就是原因，不再列過期
    atlas.scan()
    assert codes(svc, k) == []  # 之後成功一次就消失
    add_run(atlas, "running", heartbeat_at=utcnow() - lease.LEASE_TTL * 2)  # 行程被強制結束
    assert codes(svc, k) == ["scan_failed"]


def test_running_scan_and_pending_deletions(env):
    atlas, svc, key = env
    k = key("a")
    with atlas.sf() as s:
        s.execute(update(ScanRun).values(status="suspicious"))
        s.commit()
    assert codes(svc, k) == ["deletions_pending"]
    add_run(atlas, "running", heartbeat_at=utcnow())
    assert codes(svc, k) == ["deletions_pending", "scan_running"]


def test_deferred_full_scan_that_ran_later_is_the_baseline(env):
    atlas, svc, key = env
    with atlas.sf() as s:  # id 較小、實際上比較晚跑
        newer = s.scalar(select(ScanRun))
        s.add(ScanRun(target_id=1, trigger="cron", status="succeeded", queued_at=newer.queued_at - timedelta(days=2),
                      started_at=newer.started_at - timedelta(days=2), finished_at=newer.finished_at - timedelta(days=2)))
        s.commit()
    assert codes(svc, key("a")) == []


def test_never_scanned_folder_warns_instead_of_plain_not_found(tree, make_atlas):
    from fileatlas.services.atlas import AtlasService
    from fileatlas.services.auth import create_key
    from fileatlas.services.masking import Masker

    atlas = make_atlas(tree)
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, k = create_key(s, "a", None, "observe", "clear", False)
        _, m = create_key(s, "m", None, "observe", "masked", False)
    for one in (k, m):
        with pytest.raises(NotFound) as e:
            call(svc, "get_tree", one, target="t")
        assert e.value.index["codes"] == ["never_scanned"] and e.value.index["as_of"] is None
    r = call(svc, "search_files", k, target="t")
    assert r["total"] == 0 and "不代表沒有檔案" in r["index"]["warning"]
    add_run(atlas, "failed", finished_at=utcnow())
    assert codes(svc, k, "search_files") == ["scan_failed", "never_scanned"]
    add_run(atlas, "running", heartbeat_at=utcnow())
    assert codes(svc, k, "search_files") == ["first_scan_running"]


def test_not_found_carries_the_warning_through_rest_and_mcp(env):
    atlas, svc, key = env
    k = key("a")
    rest = TestClient(create_app(svc))
    ask = lambda: rest.get("/targets/t/file", params={"path": "public/new.txt"},  # noqa: E731
                           headers={"Authorization": f"Bearer {k}"})
    assert "索引" not in ask().json()["detail"]
    age(atlas, days=3)
    r = ask()
    assert r.status_code == 404 and "已錯過預定的更新" in r.json()["detail"]
    import os
    os.environ["FILEATLAS_API_KEY"] = k
    try:
        with pytest.raises(ToolError, match="已錯過預定的更新"):
            _mcp_call(svc, "get_file_info", {"target": "t", "path": "public/new.txt"})
    finally:
        del os.environ["FILEATLAS_API_KEY"]


def test_other_errors_and_unknown_targets_have_no_index(env):
    atlas, svc, key = env
    age(atlas, days=3)
    k = key("a")
    with pytest.raises(NotFound) as e:
        call(svc, "get_tree", k, target="nope")
    assert e.value.index is None  # 不存在與沒有權限不能分辨
    with pytest.raises(BadRequest) as e:
        call(svc, "get_tree", k, target="t", depth=99)
    assert e.value.index is None


def test_unread_folder_warns_only_for_itself_and_below(env):
    atlas, svc, key = env
    k = key("a")
    with atlas.sf() as s:
        run = s.scalar(select(ScanRun.id))
        s.add(ScanError(run_id=run, rel_path="人事資料", error_type="permission", message="x"))
        s.add(ScanError(run_id=run, rel_path="public/img1.jpg", error_type="permission", message="開檔失敗"))
        s.add(ScanError(run_id=run, rel_path="public", error_type="extractor", message="pdf"))
        s.commit()
    assert codes(svc, k, path="人事資料") == ["path_unread"]
    assert codes(svc, k, path="人事資料/薪資") == ["path_unread"]
    assert codes(svc, k, "get_file_info", path="人事資料/薪資/2024.pdf") == ["path_unread"]
    assert codes(svc, k) == [] and codes(svc, k, path="public") == []  # 內容讀不到，不是清單沒更新
    assert codes(svc, k, "get_file_info", path="public/img1.jpg") == []


def test_warning_leaks_nothing(env):
    """白名單外的狀態不影響收到的內容；masked 的警告和 clear 完全相同。"""
    atlas, svc, key = env
    scoped = key("p", scope={"t": ["public"]})

    def shot():
        out = []
        for path in ("public/nope", "人事資料/薪資", "人事資料/nope"):
            with pytest.raises(NotFound) as e:
                call(svc, "get_tree", scoped, target="t", path=path)
            out.append((str(e.value).replace(path, "P"), e.value.index))
        out += [call(svc, t, scoped, target="t", **PARAMS.get(t, {}))["index"] for t in sorted(INDEXED_TOOLS - {"propose_plan"})]
        return out

    before = shot()
    with atlas.sf() as s:
        run = s.scalar(select(ScanRun.id))
        s.add(ScanError(run_id=run, rel_path="人事資料", error_type="permission", message="x"))
        s.execute(update(Entry).where(Entry.rel_path == "人事資料/薪資/notes-acquisition.txt").values(
            extract_sig=CONTENT_PENDING, hash_xx=None))
        s.commit()
    assert shot() == before and len({json.dumps(x) for x in before[:3]}) == 1
    assert call(svc, "get_scan_status", scoped, target="t")["pending_content"] == 0

    age(atlas, days=3)
    clear = {t: r["index"] for t, r in query_all(svc, key("c")).items() if t != "get_file_info"}
    m = key("m", display="masked")
    masked = {t: call(svc, t, m, target="t", **PARAMS.get(t, {}))["index"] for t in clear if t != "propose_plan"}
    assert masked == {t: v for t, v in clear.items() if t != "propose_plan"}
    dump = json.dumps([masked, clear], ensure_ascii=False)
    assert not [x for x in [*HIDDEN, *SECRETS] if x in dump]


def test_files_waiting_to_be_read_are_mentioned_where_it_matters(env):
    atlas, svc, key = env
    atlas.reconfigure(content_index=True)
    k = key("a")
    with atlas.sf() as s:
        s.execute(update(Entry).where(Entry.rel_path == "public/readme.txt").values(
            extract_sig=CONTENT_PENDING, hash_xx=None))
        s.commit()
    assert codes(svc, k, "find_duplicates") == ["content_pending"]
    assert codes(svc, k, "find_duplicates", path="人事資料") == []
    assert codes(svc, k, "search_files", text="same") == ["content_pending"]
    assert codes(svc, k, "search_files", name_contains="readme") == []  # 只看檔名，不受影響
    assert codes(svc, k, "get_file_info", path="public/readme.txt") == ["content_pending"]
    assert codes(svc, k, "get_file_info", path="public/img1.jpg") == []
    assert call(svc, "get_scan_status", k, target="t")["pending_content"] == 1


def test_queries_never_start_a_scan(env):
    atlas, svc, key = env
    age(atlas, days=3)
    query_all(svc, key("s", scan=True))
    with atlas.sf() as s:
        assert len(s.scalars(select(ScanRun.id)).all()) == 1


def test_disabled_schedule_text_is_ignored(env):
    atlas, svc, key = env
    with atlas.sf() as s:
        s.execute(update(ScanTarget).values(cron="壞掉的排程"))
        s.commit()
    assert codes(svc, key("a")) == []


def test_new_file_after_the_scan_is_simply_not_there(env):
    """沒有警告不等於和磁碟一致：掃描後新增的檔案查不到，也沒有警告。"""
    atlas, svc, key = env
    write_file(atlas.root / "public" / "later.txt")
    with pytest.raises(NotFound) as e:
        call(svc, "get_file_info", key("a"), target="t", path="public/later.txt")
    assert e.value.index.keys() == {"as_of"}


def test_web_gets_codes_and_leaves_the_words_to_the_page(env):
    from fileatlas.config import WebConfig
    from fileatlas.services import webauth
    from fileatlas.services.atlas import AtlasService
    from fileatlas.services.masking import Masker
    from fileatlas.web import build_web_app

    atlas, _, _ = env
    age(atlas, days=3)
    svc = AtlasService(atlas.sf, Masker(b"k" * 32), WebConfig())
    with atlas.sf() as s:
        webauth.create_user(s, "u", "correct horse battery", None, "masked")
    c = TestClient(build_web_app(svc, rest=True, mcp=False))
    c.headers["X-FileAtlas"] = "1"
    r = c.post("/ui/api/login", json={"username": "u", "password": "correct horse battery"})
    c.headers["X-FileAtlas-Key"] = r.json()["key"]
    (item,) = c.get("/ui/api/targets").json()["items"]
    tree = c.get("/ui/api/targets/t/tree").json()
    assert item["index"] == tree["index"] and tree["index"]["codes"] == ["overdue"]
    assert "warning" not in tree["index"]
