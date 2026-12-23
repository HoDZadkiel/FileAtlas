"""掃描途中行程被中斷：target 不能一直被當成「掃描中」，否則排程、agent 觸發的掃描與 Plan 都會停擺。"""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from fileatlas.executor.runner import Executor
from fileatlas.idle import has_work
from fileatlas.store.models import Plan, ScanRun, utcnow
from fileatlas.surveyor import lease
from fileatlas.surveyor import runner as runner_mod
from fileatlas.surveyor.runner import ScanRunner
from fileatlas.worker import Worker


def dead_holder() -> str:
    """這台電腦上、已經結束的行程留下的持有者代號。"""
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    host, _, token, ns = lease.new_holder_id().split(":")
    return f"{host}:{p.pid}:{token}:{ns}"


def interrupted(atlas, holder: str | None, age=None) -> int:
    """留下一筆 running 的 run；age＝最後心跳距今多久。"""
    beat = utcnow() - age if age is not None else utcnow()
    with atlas.sf() as s:
        run = ScanRun(target_id=1, trigger="cron", status="running", started_at=beat, holder=holder, heartbeat_at=beat)
        s.add(run)
        s.commit()
        return run.id


def status(atlas, run_id: int) -> str:
    with atlas.sf() as s:
        return s.get(ScanRun, run_id).status


def test_worker_frees_a_scan_whose_process_died_and_scheduling_continues(tree, make_atlas):
    atlas = make_atlas(tree)
    dead = interrupted(atlas, dead_holder())
    w = Worker(atlas.sf, atlas.settings)
    w.tick()
    with atlas.sf() as s:
        run = s.get(ScanRun, dead)
        assert run.status == "failed" and run.finished_at is not None and "中斷" in run.notes
        assert not has_work(s)  # 臨時模式也才能閒置結束
    new = w.enqueue_scan("t")
    assert new != dead, "增量排程不能被當成已由中斷的那筆涵蓋"
    w.tick()
    assert status(atlas, new) == "succeeded"


def test_target_is_usable_right_after_a_scanning_process_is_killed(tree, make_atlas, tmp_path):
    """真的把正在掃描的行程強制結束（當掉、schtasks /End、kill -9），下一次掃描不必等。"""
    atlas = make_atlas(tree)
    script = tmp_path / "scan.py"
    script.write_text(
        "import sys, time\n"
        "from fileatlas.config import Settings, TargetConfig\n"
        "from fileatlas.store.db import create_db_engine, session_factory\n"
        "from fileatlas.surveyor import runner\n"
        "runner._Scan.execute = lambda self: (print('scanning', flush=True), time.sleep(120))\n"
        "st = Settings(database_url=sys.argv[1], targets=[TargetConfig(name='t', root=sys.argv[2])])\n"
        "runner.ScanRunner(session_factory(create_db_engine(sys.argv[1])), st).run('t')\n", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(script), atlas.db_url, str(tree)], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "scanning"
        assert atlas.scan().status == "skipped", "行程還在執行時不能搶"
    finally:
        proc.kill()
        proc.wait()
    assert atlas.scan().status == "succeeded"


def test_enqueue_does_not_hand_back_an_interrupted_run(tree, make_atlas):
    """agent 觸發掃描時 worker 可能還沒 tick：也不能回傳已中斷的那筆。"""
    atlas = make_atlas(tree)
    dead = interrupted(atlas, dead_holder())
    assert Worker(atlas.sf, atlas.settings).enqueue_scan("t") != dead


def test_manual_scan_after_an_interrupted_one_runs_immediately(tree, make_atlas):
    atlas = make_atlas(tree)
    dead = interrupted(atlas, dead_holder())
    assert atlas.scan().status == "succeeded"
    assert status(atlas, dead) == "failed"


def test_plan_is_not_blocked_by_an_interrupted_scan(tree, make_atlas):
    atlas = make_atlas(tree)
    interrupted(atlas, dead_holder())
    with atlas.sf() as s:
        p = Plan(target_id=1, caller="x", mode_at_submit="organize", rename_at_submit=True, remove_at_submit="none",
                 display_at_submit="clear", title="t", status="approved")
        s.add(p)
        s.commit()
        assert Executor(atlas.sf, atlas.settings)._acquire(s, p.id, ("approved",)).status == "executing"


@pytest.mark.parametrize("holder", ["other-host:1:aa:other-ns", None])
def test_other_machines_are_judged_by_heartbeat(tree, make_atlas, holder):
    """別台電腦或容器看不到行程，只能看心跳：還在跳就不能搶，停了才放行。"""
    atlas = make_atlas(tree)
    alive = interrupted(atlas, holder)
    assert atlas.scan().status == "skipped"
    assert status(atlas, alive) == "running"
    with atlas.sf() as s:
        s.get(ScanRun, alive).heartbeat_at = utcnow() - lease.LEASE_TTL * 2
        s.commit()
    assert atlas.scan().status == "succeeded"
    assert status(atlas, alive) == "failed"


def test_heartbeat_keeps_a_long_scan_alive(tree, make_atlas, monkeypatch):
    """掃描期間持續更新心跳，所以掃多久都不會被誤判成中斷。"""
    atlas = make_atlas(tree)
    monkeypatch.setattr(runner_mod, "HEARTBEAT_SECONDS", 0.05)
    seen = []
    real = runner_mod._Scan.execute

    def slow(self):
        for _ in range(2):
            time.sleep(0.6)
            with atlas.sf() as s:
                seen.append(s.get(ScanRun, self.run.id).heartbeat_at)
        real(self)

    monkeypatch.setattr(runner_mod._Scan, "execute", slow)
    assert atlas.scan().status == "succeeded"
    assert seen[1] > seen[0]


def test_scan_that_lost_its_lock_stops_without_writing(tree, make_atlas, monkeypatch):
    """電腦睡眠後醒來等情況：別人已接手，原本的掃描不能再改索引，也不能把狀態改回成功。"""
    atlas = make_atlas(tree)
    real = runner_mod._Scan._finalize

    def taken_over(self, total):
        self.s.rollback()  # 放開寫入鎖，讓「另一個行程」能更新
        with atlas.sf() as s:
            r = s.get(ScanRun, self.run.id)
            r.status, r.notes = "failed", "已由別人接手"
            s.commit()
        real(self, total)

    monkeypatch.setattr(runner_mod._Scan, "_finalize", taken_over)
    run = atlas.scan()
    assert (run.status, run.notes) == ("failed", "已由別人接手")


def test_ctrl_c_releases_the_target_at_once(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)

    def interrupt(self):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(runner_mod._Scan, "execute", interrupt)
        with pytest.raises(KeyboardInterrupt):
            ScanRunner(atlas.sf, atlas.settings).run("t")
    assert status(atlas, 1) == "failed"
    assert atlas.scan().status == "succeeded"


# ---- 12/23 Docker 中斷測試發現的問題 ---------------------------------------------


def test_scan_does_not_lock_its_run_row_between_commits(tree, make_atlas, monkeypatch):
    """PostgreSQL：掃描交易只在 commit 前鎖住 scan_runs 那一列。一批（batch_dirs 個資料夾）掃到一半時，
    心跳執行緒與 worker 的中斷檢查都要能更新它，不能等整批掃完。"""
    from sqlalchemy import text

    atlas = make_atlas(tree)
    if not atlas.db_url.startswith("postgresql"):
        pytest.skip("SQLite 一次只有一個寫入者，整批期間本來就無法寫入")
    seen: list[str] = []
    real = runner_mod._Scan._process_dir

    def probe(self, d):
        out = real(self, d)
        if d.rel_path == "docs":  # 根目錄與 docs 都處理過了：計數已變、也已經查詢過（會 autoflush）
            with atlas.engine.connect() as c:
                c.execute(text("SET lock_timeout = '1s'"))
                try:
                    c.execute(text("UPDATE scan_runs SET heartbeat_at = now() WHERE id = :id"), {"id": self.run.id})
                    c.commit()
                    seen.append("ok")
                except Exception as exc:  # noqa: BLE001
                    seen.append(type(exc).__name__)
        return out

    monkeypatch.setattr(runner_mod._Scan, "_process_dir", probe)
    run = atlas.scan()
    assert seen == ["ok"]
    assert run.status == "succeeded" and run.scanned > 0 and run.added == len(atlas.paths())


def test_counts_written_at_each_batch_commit(tree, make_atlas, monkeypatch):
    """計數改在每批 commit 前一次寫入：中途看得到進度，結束時與實際一致。"""
    atlas = make_atlas(tree)
    atlas.settings.batch_dirs = 1
    mid: list[int] = []
    real = runner_mod._Scan._process_dir

    def probe(self, d):
        if d.rel_path == "photos":
            with atlas.sf() as s:
                mid.append(s.get(ScanRun, self.run.id).scanned)
        return real(self, d)

    monkeypatch.setattr(runner_mod._Scan, "_process_dir", probe)
    run = atlas.scan()
    assert mid and 0 < mid[0] < run.scanned
    assert (run.status, run.added) == ("succeeded", len(atlas.paths()))


def test_release_check_does_not_wait_on_a_locked_run(tree, make_atlas):
    """PostgreSQL：那一列正被鎖住（掃描正在 commit）時，worker 的中斷檢查等一下就放棄，不讓 tick 卡住。"""
    from sqlalchemy import text

    atlas = make_atlas(tree)
    if not atlas.db_url.startswith("postgresql"):
        pytest.skip("列鎖只在 PostgreSQL")
    stale = interrupted(atlas, "other-host:1:aa:other-ns", age=lease.LEASE_TTL * 2)
    with atlas.engine.connect() as holder:
        holder.execute(text("UPDATE scan_runs SET notes = notes WHERE id = :id"), {"id": stale})  # 不 commit
        t0 = time.monotonic()
        with atlas.sf() as s:
            assert lease.release_interrupted_scans(s) == []
        assert time.monotonic() - t0 < lease.SCAN_LOCK_WAIT_MS / 1000 + 5
        holder.rollback()
    with atlas.sf() as s:
        assert lease.release_interrupted_scans(s) == [stale]


def test_holder_with_my_pid_but_another_process_token_is_dead():
    """容器重啟：新舊 worker 都是 PID 1，主機名稱與 PID 命名空間編號也可能相同；代號不同就是前一個行程。"""
    import os

    host, _pid, token, ns = lease.new_holder_id().split(":")
    me = os.getpid()
    assert not lease._dead_local_holder(lease.new_holder_id())  # 本行程的其他持有者（例如自己跑的掃描）
    assert not lease._dead_local_holder(f"{host}:{me}:{token}:{ns}")
    assert lease._dead_local_holder(f"{host}:{me}:0badc0de.1234abcd:{ns}")
    assert lease._dead_local_holder(f"{host}:{me}:1234abcd:{ns}")  # 舊版格式（沒有行程代號）
    assert not lease._dead_local_holder(f"other-host:{me}:0badc0de.1234abcd:{ns}")
    assert not lease._dead_local_holder(f"{host}:{me}:0badc0de.1234abcd:other-ns")


def test_restarted_container_takes_over_the_lease_and_scan_at_once(tree, make_atlas):
    """前一個 PID 相同的行程留下的 worker 租約與 running 的掃描，不必等 2 分鐘。"""
    import os

    atlas = make_atlas(tree)
    host, _pid, _token, ns = lease.new_holder_id().split(":")
    prev = f"{host}:{os.getpid()}:0badc0de.1234abcd:{ns}"
    with atlas.sf() as s:
        lease.acquire(s, prev)
        lease.acquire(s, lease.new_holder_id())
    dead = interrupted(atlas, prev)
    assert atlas.scan().status == "succeeded"
    assert status(atlas, dead) == "failed"


def _set_lease(atlas, holder: str, age):
    from sqlalchemy import update

    from fileatlas.store.models import WorkerLease

    with atlas.sf() as s:
        lease.acquire(s, holder)
        s.execute(update(WorkerLease).values(heartbeat_at=utcnow() - age))
        s.commit()


def test_worker_start_waits_for_a_lease_that_missed_its_renewals(tree, make_atlas):
    """持有者已錯過兩次續約：等租約過期再接手，不要結束（否則 Docker／systemd 會一直重新啟動）。"""
    from datetime import timedelta

    atlas = make_atlas(tree)
    _set_lease(atlas, "other-host:1:aa:other-ns", timedelta(seconds=90))
    waits: list[float] = []

    def fake_sleep(sec):  # 時間過去：心跳超過 LEASE_TTL
        waits.append(sec)
        _set_lease(atlas, "other-host:1:aa:other-ns", lease.LEASE_TTL + timedelta(seconds=1))

    with atlas.sf() as s:
        me = lease.new_holder_id()
        lease.acquire_waiting(s, me, sleep=fake_sleep)
        assert lease.info(s).holder == me
    assert len(waits) == 1 and 0 < waits[0] <= 32


def test_worker_start_still_refuses_a_live_lease(tree, make_atlas):
    from datetime import timedelta

    atlas = make_atlas(tree)
    _set_lease(atlas, "other-host:1:aa:other-ns", timedelta(seconds=10))
    with atlas.sf() as s, pytest.raises(lease.LeaseHeld):
        lease.acquire_waiting(s, lease.new_holder_id(), sleep=lambda _s: pytest.fail("不該等待"))

    # 等待期間持有者又續約了：它還活著，照舊拒絕
    _set_lease(atlas, "other-host:1:aa:other-ns", timedelta(seconds=90))
    with atlas.sf() as s, pytest.raises(lease.LeaseHeld):
        lease.acquire_waiting(s, lease.new_holder_id(),
                              sleep=lambda _s: _set_lease(atlas, "other-host:1:aa:other-ns", timedelta(0)))


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="啟動時間只在 Linux（/proc）比對")
def test_reused_pid_is_recognised_by_its_start_time():
    """重新開機或容器重啟後，前一個持有者的 PID 可能已被別的行程用掉：啟動時間不同就是已結束。"""
    host, _pid, _token, ns = lease.new_holder_id().split(":")
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        start = lease._start_ticks(other.pid)
        assert start is not None
        assert not lease._dead_local_holder(f"{host}:{other.pid}:0badc0de.1234abcd.{start}:{ns}")  # 就是它，還活著
        assert lease._dead_local_holder(f"{host}:{other.pid}:0badc0de.1234abcd.{int(start) - 1}:{ns}")  # PID 被重用
        assert not lease._dead_local_holder(f"{host}:{other.pid}:0badc0de.1234abcd:{ns}")  # 沒有記啟動時間：照舊
    finally:
        other.kill()
        other.wait()
