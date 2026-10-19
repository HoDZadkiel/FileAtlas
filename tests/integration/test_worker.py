"""Worker（佇列處理、Executor 排程）、serve 的 web app、metrics。"""

from __future__ import annotations

from datetime import datetime

from fastapi.testclient import TestClient

from fileatlas.metrics import register_db_collector
from fileatlas.services import plan_admin
from fileatlas.store.models import Plan, ScanRun
from fileatlas.web import build_web_app
from fileatlas.worker import Worker
from tests.integration.test_executor import ws  # noqa: F401 — fixture
from tests.integration.test_service import env  # noqa: F401 — fixture


def test_trigger_scan_is_processed_by_worker(env):
    atlas, svc, key = env
    queued = svc.invoke("trigger_scan", key("s", scan=True), "test", target="t")
    done = Worker(atlas.sf, atlas.settings).tick()
    assert done["scans"] == 1
    with atlas.sf() as s:
        run = s.get(ScanRun, queued["run_id"])  # 接手同一筆 run，而不是另開一筆
        assert run.status == "succeeded" and run.trigger == "manual"


def test_enqueue_does_not_duplicate_pending_scans(env):
    atlas, svc, key = env
    w = Worker(atlas.sf, atlas.settings)
    first = w.enqueue_scan("t")
    assert w.enqueue_scan("t") == first
    assert w.enqueue_scan("no-such-target") is None


def test_worker_executes_approved_plans(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "keep.txt", "name": "kept.txt"}])
    assert Worker(atlas.sf, atlas.settings).tick()["plans"] == 1
    assert (root / "kept.txt").exists()
    with atlas.sf() as s:
        assert s.get(Plan, pid).status == "succeeded"


def test_worker_waits_while_target_is_scanning(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "keep.txt", "name": "kept.txt"}])
    with atlas.sf() as s:
        s.add(ScanRun(target_id=1, trigger="cron", status="running", started_at=datetime.now()))
        s.commit()
    assert Worker(atlas.sf, atlas.settings).tick()["plans"] == 0
    with atlas.sf() as s:
        assert s.get(Plan, pid).status == "approved"  # 下次 tick 再試，不是失敗
    assert (root / "keep.txt").exists()


def test_scan_is_skipped_while_plan_is_executing(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "keep.txt", "name": "kept.txt"}])
    with atlas.sf() as s:
        s.get(Plan, pid).status = "executing"
        s.commit()
    run = atlas.scan()
    assert run.status == "skipped" and "plan" in run.notes


def test_pending_approval_plans_are_not_executed(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "keep.txt"}], approve=False)
    Worker(atlas.sf, atlas.settings).tick()
    assert (root / "keep.txt").exists()
    with atlas.sf() as s:
        assert s.get(Plan, pid).status == "pending_approval"
        plan_admin.reject(s, pid)


def test_web_app_serves_rest_health_and_metrics(env):
    atlas, svc, key = env
    register_db_collector(atlas.sf)
    k = key("web")
    with TestClient(build_web_app(svc)) as c:
        assert c.get("/healthz").json()["status"] == "ok"
        assert c.get("/targets", headers={"Authorization": f"Bearer {k}"}).status_code == 200
        metrics = c.get("/metrics").text
    assert 'fileatlas_target_files{target="t"} 11.0' in metrics
    assert 'fileatlas_tool_calls_total{interface="rest",status="ok",tool="list_targets"}' in metrics


def test_web_app_without_rest_still_has_health(env):
    atlas, svc, key = env
    with TestClient(build_web_app(svc, rest=False, mcp=False)) as c:
        assert c.get("/healthz").status_code == 200
        assert c.get("/targets").status_code == 404
