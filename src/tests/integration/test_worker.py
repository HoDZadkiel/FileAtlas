"""Worker（佇列處理、Executor 排程）、serve 的 web app、metrics。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from fileatlas.metrics import register_db_collector
from fileatlas.services import plan_admin
from fileatlas.store.models import Plan, ScanRun, ScanTarget, WorkerLease, utcnow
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
        assert (run.status, run.trigger, run.mode) == ("succeeded", "agent", "list")


def test_enqueue_does_not_duplicate_pending_scans(env):
    atlas, svc, key = env
    w = Worker(atlas.sf, atlas.settings)
    first = w.enqueue_scan("t")
    assert w.enqueue_scan("t") == first
    assert w.enqueue_scan("no-such-target") is None


def test_full_scan_request_upgrades_queued_incremental(env):
    atlas, svc, key = env
    w = Worker(atlas.sf, atlas.settings)
    first = w.enqueue_scan("t")
    assert w.enqueue_scan("t", full=True) == first  # 同一筆，升級成全量
    assert w.enqueue_scan("t") == first  # 全量涵蓋增量
    w.tick()
    with atlas.sf() as s:
        run = s.get(ScanRun, first)
        assert (run.status, run.mode) == ("succeeded", "full")


def test_full_scan_is_queued_behind_running_incremental(env):
    atlas, svc, key = env
    w = Worker(atlas.sf, atlas.settings)
    running = w.enqueue_scan("t")
    with atlas.sf() as s:
        s.get(ScanRun, running).status = "running"
        s.commit()
    full = w.enqueue_scan("t", full=True)
    assert full != running and w.enqueue_scan("t", full=True) == full


def test_scheduler_adds_full_scan_job_only_when_configured(env):
    atlas, svc, key = env
    w = Worker(atlas.sf, atlas.settings)
    sched = w.start(poll_seconds=3600)
    try:
        assert sched.get_job("cron-full:t") is None
    finally:
        w.stop(sched)
    atlas.reconfigure(full_cron="0 4 * * 0")
    w = Worker(atlas.sf, atlas.settings)
    sched = w.start(poll_seconds=3600)
    try:
        assert sched.get_job("cron:t") is not None and sched.get_job("cron-full:t").kwargs == {"full": True}
    finally:
        w.stop(sched)


# ---- 全量掃描策略 ---------------------------------------------------------

NIGHT = datetime(2026, 1, 5, 2, tzinfo=UTC)
NOON = datetime(2026, 1, 5, 12, tzinfo=UTC)


def _worker(atlas, **policy):
    atlas.reconfigure(full_policy=policy)
    w = Worker(atlas.sf, atlas.settings)
    w.tz = UTC
    return w


def _run(atlas, run_id):
    with atlas.sf() as s:
        return s.get(ScanRun, run_id)


def test_agent_full_scan_request_reports_policy(env):
    atlas, svc, key = env
    atlas.reconfigure(full_policy={"window": "01:00-06:00"})
    r = svc.invoke("trigger_scan", key("s", scan=True), "test", target="t", full=True)
    assert (r["status"], r["mode"]) == ("queued", "full") and "01:00-06:00" in r["policy"]
    assert "policy" not in svc.invoke("trigger_scan", key("s2", scan=True), "test", target="t")


def test_full_scan_outside_window_waits_while_incremental_scans_continue(env):
    atlas, svc, key = env
    w = _worker(atlas, window="01:00-06:00")
    k = key("s", scan=True)
    full = svc.invoke("trigger_scan", k, "test", target="t", full=True)["run_id"]
    assert w.tick(now=NOON)["scans"] == 0
    assert _run(atlas, full).status == "deferred" and "01:00-06:00" in _run(atlas, full).notes
    # 延後的全量不擋增量；重複的全量請求回傳同一筆
    inc = svc.invoke("trigger_scan", k, "test", target="t", mode="incremental")
    assert inc["run_id"] != full and inc["already_pending"] is False
    assert svc.invoke("trigger_scan", k, "test", target="t", full=True)["run_id"] == full
    assert w.tick(now=NOON)["scans"] == 1 and _run(atlas, inc["run_id"]).mode == "incremental"
    # 進入時段後執行全量
    assert w.tick(now=NIGHT)["scans"] == 1
    run = _run(atlas, full)
    assert (run.status, run.mode) == ("succeeded", "full")


def test_full_scan_too_soon_after_last_one_runs_as_incremental(env):
    atlas, svc, key = env
    atlas.scan(full=True)  # 人工全量剛跑完
    w = _worker(atlas, min_interval_hours=24)
    r = svc.invoke("trigger_scan", key("s", scan=True), "test", target="t", full=True)
    w.tick()
    run = _run(atlas, r["run_id"])
    assert (run.status, run.mode) == ("succeeded", "incremental") and "未達策略 24 小時" in run.notes


def test_deferred_full_scan_is_dropped_when_incremental_already_queued_and_interval_not_met(env):
    atlas, svc, key = env
    w = _worker(atlas, window="01:00-06:00", min_interval_hours=24)
    k = key("s", scan=True)
    full = svc.invoke("trigger_scan", k, "test", target="t", full=True)["run_id"]
    w.apply_full_policy(NOON)
    atlas.scan(full=True)  # 這段期間有人手動做了全量
    inc = svc.invoke("trigger_scan", k, "test", target="t", mode="incremental")["run_id"]
    w.apply_full_policy(NIGHT)
    assert _run(atlas, full).status == "skipped" and _run(atlas, inc).status == "queued"


def test_manual_cli_full_scan_ignores_policy(tree, make_atlas):
    atlas = make_atlas(tree, full_policy={"min_interval_hours": 24, "window": "01:00-02:00"})
    atlas.scan(full=True)
    assert atlas.scan(full=True).mode == "full"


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
        metrics = c.get("/metrics", headers={"Authorization": f"Bearer {k}"}).text
    assert 'fileatlas_target_files{target="t"} 11.0' in metrics
    assert 'fileatlas_tool_calls_total{interface="rest",status="ok",tool="list_targets"}' in metrics


def test_web_app_without_rest_still_has_health(env):
    atlas, svc, key = env
    with TestClient(build_web_app(svc, rest=False, mcp=False)) as c:
        assert c.get("/healthz").status_code == 200
        assert c.get("/targets").status_code == 404


# ---- 單一 worker 租約 ---------------------------------------------------------


def test_second_worker_is_refused_until_first_stops(env):
    from fileatlas.surveyor.lease import LeaseHeld

    atlas, svc, key = env
    first = Worker(atlas.sf, atlas.settings)
    sched = first.start(poll_seconds=3600)
    try:
        with pytest.raises(LeaseHeld, match="只能有一個 worker"):
            Worker(atlas.sf, atlas.settings).start(poll_seconds=3600)
    finally:
        first.stop(sched)
    second = Worker(atlas.sf, atlas.settings)  # 正常停止後立即可接手
    second.stop(second.start(poll_seconds=3600))


def test_stale_lease_can_be_taken_over_and_old_worker_stops_working(env):
    from fileatlas.surveyor import lease

    atlas, svc, key = env
    old = Worker(atlas.sf, atlas.settings)
    old_sched = old.start(poll_seconds=3600)
    try:
        with atlas.sf() as s:  # 模擬舊 worker 卡住：心跳停在很久以前
            s.execute(update(WorkerLease).values(heartbeat_at=utcnow() - lease.LEASE_TTL * 2))
            s.commit()
        new = Worker(atlas.sf, atlas.settings)
        new_sched = new.start(poll_seconds=3600)
        try:
            old._renew_lease()
            assert old._lease_lost
            queued = svc.invoke("trigger_scan", key("s", scan=True), "test", target="t")
            old._safe_tick()  # 舊 worker 不再處理佇列
            with atlas.sf() as s:
                assert s.get(ScanRun, queued["run_id"]).status == "queued"
            new._renew_lease()
            assert not new._lease_lost
        finally:
            new.stop(new_sched)
    finally:
        old.stop(old_sched)  # 釋放時只放掉自己的租約，不影響別人


def test_lease_of_a_live_or_foreign_holder_is_not_taken_over_early(env):
    """只有「同一台電腦、同一個 PID 命名空間、行程已結束」才能提早接手；其他情況照舊等 LEASE_TTL。"""
    import socket
    import subprocess
    import sys

    from fileatlas.surveyor import lease

    atlas, _svc, _key = env
    host, ns = socket.gethostname(), lease.new_holder_id().split(":")[3]
    done = subprocess.run([sys.executable, "-c", "pass"])  # 已結束的行程
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        with atlas.sf() as s:
            for holder in (f"{host}:{live.pid}:aa:{ns}",          # 還在執行
                           f"other-host:{dead.pid}:aa:{ns}",      # 別台電腦：PID 沒有意義
                           f"{host}:{dead.pid}:aa:other-ns",      # 別的 PID 命名空間（容器）
                           f"{host}:{dead.pid}:aa"):              # 舊版格式
                lease.release(s, lease.info(s).holder or "")
                lease.acquire(s, holder)
                with pytest.raises(lease.LeaseHeld):
                    lease.acquire(s, lease.new_holder_id())
            lease.release(s, lease.info(s).holder)
            lease.acquire(s, f"{host}:{dead.pid}:aa:{ns}")
            lease.acquire(s, lease.new_holder_id())  # 同機、同命名空間、已結束：馬上接手
    finally:
        live.kill()
        live.wait()
    assert done.returncode == 0


def test_lease_acquire_is_conditional(env):
    from fileatlas.surveyor import lease

    atlas, svc, key = env
    with atlas.sf() as s:
        lease.acquire(s, "a")
        lease.acquire(s, "a")  # 同一個持有者可以重新取得
        with pytest.raises(lease.LeaseHeld):
            lease.acquire(s, "b")
        assert lease.renew(s, "a") and not lease.renew(s, "b")
        lease.release(s, "b")  # 不是持有者：沒有作用
        assert lease.info(s).holder == "a"
        lease.release(s, "a")
        lease.acquire(s, "b")
        assert lease.info(s).holder == "b"


# ---- 立即喚醒（不等輪詢間隔） ---------------------------------------------------


def _wait_until(cond, timeout: float = 15) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.1)
    return False


def _run_status(atlas, run_id):
    with atlas.sf() as s:
        return s.get(ScanRun, run_id).status


def test_own_enqueue_wakes_the_tick_loop(env):
    atlas, svc, key = env
    w = Worker(atlas.sf, atlas.settings)
    sched = w.start(poll_seconds=3600)  # 輪詢間隔很長：只有喚醒才會處理
    try:
        run_id = w.enqueue_scan("t")
        assert _wait_until(lambda: _run_status(atlas, run_id) == "succeeded")
    finally:
        w.stop(sched)


def test_postgres_notify_wakes_worker_for_scans_and_approved_plans(ws):
    atlas, root, plan, ex = ws
    if not atlas.db_url.startswith("postgresql"):
        pytest.skip("LISTEN/NOTIFY 只在 PostgreSQL")
    w = Worker(atlas.sf, atlas.settings)
    sched = w.start(poll_seconds=3600)
    try:
        assert _wait_until(w._listener.listening.is_set)
        _wait_until(lambda: not w._wake.is_set())  # 啟動時的第一次 tick 已開始
        from fileatlas.store.db import create_db_engine, session_factory
        from fileatlas.surveyor.queue import enqueue

        other = session_factory(create_db_engine(atlas.db_url))  # 另一個行程（例如 API）的連線
        with other() as s:
            tid = s.scalar(select(ScanTarget.id).where(ScanTarget.name == "t"))
            run_id = enqueue(s, tid, "manual").run.id
        assert _wait_until(lambda: _run_status(atlas, run_id) == "succeeded")
        pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}], approve=False)
        with other() as s:
            plan_admin.approve(s, pid)
        assert _wait_until(lambda: _plan_status(atlas, pid) == "succeeded")
    finally:
        w.stop(sched)


def _plan_status(atlas, pid):
    with atlas.sf() as s:
        return s.get(Plan, pid).status


# ---- 不重新啟動就套用設定（D45）------------------------------------------------------


def _config(tmp_path, root, extra: str = "", more: str = ""):  # noqa: ANN001, ANN202
    p = tmp_path / "live.yaml"
    p.write_text(f"targets:\n  - name: t\n    root: '{root.as_posix()}'\n{extra}{more}", encoding="utf-8")
    return p


@pytest.mark.parametrize("change", ["    max_mode: observe\n", "    max_mode: full\n    enabled: false\n"])
def test_tightened_settings_stop_plans_approved_earlier(ws, tmp_path, change):
    """在 App 調低權限或停用資料夾後，之前核准、還沒執行的 Plan 不能照舊的設定動檔案。"""
    atlas, root, plan, _ = ws
    config = _config(tmp_path, root, "    max_mode: full\n")
    w = Worker(atlas.sf, atlas.settings, config)
    w.tick()
    pid = plan([{"op": "rename", "source": "keep.txt", "name": "kept.txt"}])
    _config(tmp_path, root, change)
    w.tick()
    assert (root / "keep.txt").exists()
    with atlas.sf() as s:
        assert s.get(Plan, pid).status == "failed"


def test_settings_tightened_during_a_tick_apply_to_the_next_plan(ws, tmp_path, monkeypatch):
    atlas, root, plan, _ = ws
    config = _config(tmp_path, root, "    max_mode: full\n")
    w = Worker(atlas.sf, atlas.settings, config)
    w.tick()
    first = plan([{"op": "rename", "source": "keep.txt", "name": "kept.txt"}])
    second = plan([{"op": "rename", "source": "inbox/a.txt", "name": "z.txt"}])
    run = w._executor.execute

    def execute(plan_id):  # noqa: ANN001, ANN202
        status = run(plan_id)
        _config(tmp_path, root, "    max_mode: observe\n")  # 第一份執行期間，使用者調低權限
        return status

    monkeypatch.setattr(w._executor, "execute", execute)
    w.tick()
    with atlas.sf() as s:
        assert (s.get(Plan, first).status, s.get(Plan, second).status) == ("succeeded", "failed")
    assert (root / "inbox" / "a.txt").exists()


def test_new_folders_and_schedules_apply_without_restart_and_a_broken_file_is_ignored(ws, tmp_path):
    atlas, root, _, _ = ws
    config = _config(tmp_path, root)
    other = tmp_path / "other"
    other.mkdir()
    w = Worker(atlas.sf, atlas.settings, config)
    sched = w.start(poll_seconds=3600)
    try:
        assert _wait_until(lambda: w._config_seen is not None)
        _config(tmp_path, root, "    cron: '15 7 * * *'\n", f"  - name: other\n    root: '{other.as_posix()}'\n")
        assert w.reload_targets() is True and w.reload_targets() is False  # 沒再改就不重做
        assert {j.id for j in sched.get_jobs()} >= {"cron:t", "cron:other", "lease"}
        assert "hour='7', minute='15'" in str(sched.get_job("cron:t").trigger)
        for bad in ("targets: [\n", "targets:\n  - name: t\n    root: x\n    cron: 'nope'\n"):
            config.write_text(bad, encoding="utf-8")
            assert w.reload_targets() is False
            assert [t.name for t in atlas.settings.targets] == ["t", "other"] and sched.get_job("cron:other")
        _config(tmp_path, root, "    enabled: false\n")
        w.reload_targets()
        assert {j.id for j in sched.get_jobs()} == {"lease", "config"}
    finally:
        w.stop(sched)


def test_ephemeral_mode_never_gets_schedules_from_a_reload(ws, tmp_path):
    atlas, root, _, _ = ws
    w = Worker(atlas.sf, atlas.settings, _config(tmp_path, root))
    sched = w.start(poll_seconds=3600, cron=False)
    try:
        assert _wait_until(lambda: w._config_seen is not None)
        assert {j.id for j in sched.get_jobs()} == {"lease", "config"}
    finally:
        w.stop(sched)
