"""變更歷史保留（D10）：依 history_days 清除過期紀錄；worker 每天自動執行，CLI 可手動執行。"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select, update
from typer.testing import CliRunner

from fileatlas.cli import app
from fileatlas.config import TargetConfig
from fileatlas.store.history import count_prunable, prune_history
from fileatlas.store.models import AuditLog, EntryHistory, ScanTarget, utcnow
from fileatlas.worker import Worker
from tests.conftest import write_file


@pytest.fixture
def aged(make_atlas, tree):
    """掃描兩次（第二次多一個檔案），把第一次掃描產生的歷史改成 400 天前。"""
    atlas = make_atlas(tree)
    first = atlas.scan()
    write_file(tree / "new.txt", "n")
    atlas.scan()
    with atlas.sf() as s:
        s.execute(update(EntryHistory).where(EntryHistory.run_id == first.id)
                  .values(changed_at=utcnow() - timedelta(days=400)))
        s.commit()
        assert s.scalar(select(EntryHistory.id).where(EntryHistory.run_id == first.id).limit(1)) is not None
    return atlas, first.id


def target_id(atlas) -> int:
    with atlas.sf() as s:
        return s.scalar(select(ScanTarget.id).where(ScanTarget.name == "t"))


def history_runs(atlas) -> set[int]:
    with atlas.sf() as s:
        return set(s.scalars(select(EntryHistory.run_id)))


def test_prune_removes_only_expired_rows(aged):
    atlas, first = aged
    before, tid = history_runs(atlas), target_id(atlas)
    with atlas.sf() as s:
        expired = count_prunable(s, tid, 365)
        assert expired > 0
        assert prune_history(s, tid, 365, batch=2) == expired  # 分批也要刪乾淨
        assert count_prunable(s, tid, 365) == 0
    assert history_runs(atlas) == before - {first}


def test_zero_days_keeps_history_forever(aged):
    atlas, first = aged
    tid = target_id(atlas)
    with atlas.sf() as s:
        assert count_prunable(s, tid, 0) == 0
        assert prune_history(s, tid, 0) == 0
    assert first in history_runs(atlas)


def test_history_days_validation():
    with pytest.raises(ValueError):
        TargetConfig(name="t", root=".", history_days=-1)
    assert TargetConfig(name="t", root=".").history_days == 365


def test_worker_prunes_once_per_day(aged):
    atlas, first = aged
    w = Worker(atlas.sf, atlas.settings)
    now = utcnow()
    assert w.tick(now)["history_pruned"] > 0
    assert first not in history_runs(atlas)
    assert "history_pruned" not in w.tick(now + timedelta(hours=23))
    assert w.tick(now + timedelta(days=1))["history_pruned"] == 0


def test_worker_respects_per_target_setting(aged):
    atlas, first = aged
    atlas.reconfigure(history_days=0)
    assert Worker(atlas.sf, atlas.settings).prune_history() == 0
    atlas.reconfigure(history_days=500)
    assert Worker(atlas.sf, atlas.settings).prune_history() == 0
    assert first in history_runs(atlas)


def test_cli_prune_dry_run_and_audit(aged, tmp_path, monkeypatch):
    atlas, first = aged
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets:\n  - name: t\n    root: {atlas.root.as_posix()}\n",
                   encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)

    def run(*args):
        return CliRunner().invoke(app, ["-c", str(cfg), "history", "prune", *args])

    r = run("t", "--dry-run")
    assert r.exit_code == 0 and "會清除" in r.output, r.output
    assert first in history_runs(atlas)
    r = run()
    assert r.exit_code == 0 and "已清除" in r.output, r.output
    assert first not in history_runs(atlas)
    assert run("nope").exit_code == 1
    with atlas.sf() as s:
        rows = [(a.tool, a.status) for a in s.scalars(select(AuditLog).where(AuditLog.interface == "cli"))]
    assert rows == [("history.prune", "ok"), ("history.prune", "ok"), ("history.prune", "error")]
