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
