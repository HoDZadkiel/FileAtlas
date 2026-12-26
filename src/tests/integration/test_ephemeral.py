"""臨時模式（M15a，D37）：閒置就結束、有工作在等時不結束、不跑 cron、只有通過驗證的呼叫才算活動。"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import timedelta

import pytest
from sqlalchemy import select

from fileatlas.idle import IdleWatcher
from fileatlas.services.errors import Unauthorized
from fileatlas.store.models import AuditLog, Plan, ScanRun, ScanTarget
from fileatlas.worker import Worker
from tests.integration.test_service import env  # noqa: F401 — fixture


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def watcher(atlas, **kw):
    clock, fired = Clock(), []
    w = IdleWatcher(atlas.sf, 5, lambda: fired.append(clock.t), clock=clock, **kw)
    return w, clock, fired


def test_exits_after_the_idle_limit_and_each_call_restarts_the_timer(env):
    atlas, svc, key = env
    w, clock, fired = watcher(atlas)
    svc.on_activity = w.touch
    k = key("agent")
    clock.t = 299
    assert not w.check()
    svc.invoke("list_targets", k, "rest")  # 第 299 秒的呼叫：從這裡重新計時
    clock.t = 500
    assert not w.check()
    clock.t = 599
    assert w.check() and fired == [599]


def test_failed_authentication_does_not_keep_it_alive(env):
    atlas, svc, key = env
    w, clock, fired = watcher(atlas)
    svc.on_activity = w.touch
    clock.t = 299
    with pytest.raises(Unauthorized):
        svc.invoke("list_targets", "fa_" + "x" * 43, "rest")
    clock.t = 300
    assert w.check()


@pytest.mark.parametrize("busy", ["scan", "plan"])
def test_pending_work_keeps_it_alive_until_done(env, busy):
    atlas, svc, key = env
    w, clock, fired = watcher(atlas)
    with atlas.sf() as s:
        tid = s.scalar(select(ScanTarget.id))
        if busy == "scan":
            row = ScanRun(target_id=tid, mode="incremental", trigger="agent", status="running")
        else:
            row = Plan(target_id=tid, caller="a", title="t", mode_at_submit="organize",
                       display_at_submit="clear", rename_at_submit=True, remove_at_submit="none",
                       status="approved")
        s.add(row)
        s.commit()
        row_id = row.id
    clock.t = 1000
    assert not w.check()  # 工作還在：不結束，並從現在重新計時
    with atlas.sf() as s:
        s.get(type(row), row_id).status = "succeeded"
        s.commit()
    clock.t = 1299
    assert not w.check()
    clock.t = 1300
    assert w.check()
    # 只開 api／mcp 的行程沒有 worker：只看呼叫
    w2, clock2, _ = watcher(atlas, watch_work=False)
    clock2.t = 300
    assert w2.check()


def test_ephemeral_worker_has_no_cron_jobs(env):
    atlas, svc, key = env
    w = Worker(atlas.sf, atlas.settings)
    sched = w.start(poll_seconds=3600, cron=False)
    try:
        assert sched.get_job("cron:t") is None and sched.get_job("lease") is not None
    finally:
        w.stop(sched)


def test_serve_in_ephemeral_mode_exits_by_itself_and_logs_it(env, tmp_path):
    atlas, svc, key = env
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\nephemeral_idle_minutes: 0.02\ntargets: []\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "fileatlas", "-c", str(cfg), "serve", "--only", "worker", "--run-mode", "ephemeral",
         "--metrics-port", "0"],
        capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert proc.returncode == 0, proc.stderr
    with atlas.sf() as s:
        tools = list(s.scalars(select(AuditLog.tool).where(AuditLog.tool.like("serve.%")).order_by(AuditLog.id)))
    assert tools == ["serve.ephemeral_start", "serve.idle_exit"]


def _serve_with_stdin(atlas, tmp_path):
    from fileatlas.surveyor import lease

    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\nephemeral_idle_minutes: 30\ntargets: []\n", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "fileatlas", "-c", str(cfg), "serve", "--only", "worker", "--run-mode", "ephemeral",
         "--metrics-port", "0", "--stop-on-stdin"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    deadline = time.monotonic() + 60
    while True:  # 等到 worker 取得租約
        with atlas.sf() as s:
            if lease.info(s).holder is not None:
                return proc
        assert proc.poll() is None and time.monotonic() < deadline, proc.stderr.read() if proc.poll() else "逾時"
        time.sleep(0.2)


def test_stop_on_stdin_exits_normally_and_releases_the_worker_lease(env, tmp_path):
    """設定 App 停止臨時服務（M15b）：Windows 無法送 SIGTERM，改經 stdin 要求正常結束，租約要立即釋放。"""
    from fileatlas.surveyor import lease

    atlas, _svc, _key = env
    proc = _serve_with_stdin(atlas, tmp_path)
    proc.stdin.write("stop\n")
    proc.stdin.flush()
    assert proc.wait(timeout=60) == 0, proc.stderr.read()
    with atlas.sf() as s:
        assert lease.info(s).holder is None  # 是自己釋放的，不是靠下一個 worker 判斷行程已結束才接手
        lease.acquire(s, "next-worker")  # 不必等 2 分鐘：馬上就能接手


def test_a_forcefully_killed_worker_does_not_block_the_next_one_on_this_machine(env, tmp_path):
    """Windows 停用常駐（schtasks /End）、行程當掉：來不及釋放租約，但同一台電腦的下一個 worker 看得出它已結束。"""
    from fileatlas.surveyor import lease

    atlas, _svc, _key = env
    proc = _serve_with_stdin(atlas, tmp_path)
    proc.kill()  # Windows 是 TerminateProcess，POSIX 是 SIGKILL：都不會執行結束流程
    proc.wait(timeout=30)
    with atlas.sf() as s:
        stale = lease.info(s).holder
        assert stale is not None  # 租約還在，心跳也還沒超過 LEASE_TTL
        lease.acquire(s, lease.new_holder_id())
        assert lease.info(s).holder != stale


def test_closing_stdin_does_not_stop_the_service(env, tmp_path):
    """App 結束（管線關閉）不代表要停：臨時服務照常執行，閒置後自行結束。"""
    atlas, _svc, _key = env
    proc = _serve_with_stdin(atlas, tmp_path)
    try:
        proc.stdin.close()
        time.sleep(2)
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait()


def test_queries_from_an_agent_started_mcp_keep_the_service_alive(env):
    """stdio MCP 是另一個行程：agent 還在查詢時，臨時服務不能因為自己沒收到呼叫就結束。"""
    atlas, svc, key = env
    w, clock, _ = watcher(atlas)
    clock.t = 1000
    svc.invoke("list_targets", key("agent"), "mcp-stdio")
    assert not w.check()
    clock.t = 1200
    with atlas.sf() as s:  # 那次呼叫已是 200 秒前：不能從檢查的時間重新計時
        s.scalars(select(AuditLog)).one().ts -= timedelta(seconds=200)
        s.commit()
    assert not w.check()
    clock.t = 1301
    with atlas.sf() as s:  # 假時鐘走了 101 秒，紀錄也要跟著變舊
        s.scalars(select(AuditLog)).one().ts -= timedelta(seconds=101)
        s.commit()
    assert w.check()


def test_unauthorized_stdio_calls_do_not_keep_it_alive(env):
    atlas, svc, key = env
    w, clock, _ = watcher(atlas)
    with pytest.raises(Unauthorized):
        svc.invoke("list_targets", "fa_" + "x" * 43, "mcp-stdio")
    clock.t = 300
    assert w.check()
