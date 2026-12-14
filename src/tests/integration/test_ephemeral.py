"""臨時模式（M15a，D37）：閒置就結束、有工作在等時不結束、不跑 cron、只有通過驗證的呼叫才算活動。"""

from __future__ import annotations

import os
import subprocess
import sys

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
    # stdio MCP 沒有 worker：只看呼叫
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
