"""M10 部署共通基礎：大小寫實測與來源、profile、讀寫分離掛載（exec_root，D33）、CLI 顯示。"""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from fileatlas.cli import app
from fileatlas.config import Settings, TargetConfig
from fileatlas.executor import quarantine
from fileatlas.executor.runner import Executor, ExecutorError, OpFailed
from fileatlas.platform.fs import probe_case_sensitive
from fileatlas.services import plan_admin
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import create_key
from fileatlas.services.masking import Masker
from fileatlas.store.models import Plan, QuarantineItem, ScanTarget
from fileatlas.store.targets import sync_targets
from tests.conftest import write_file


def target_row(atlas) -> ScanTarget:
    with atlas.sf() as s:
        return s.query(ScanTarget).filter_by(name="t").one()


# ---- 大小寫（D34）-----------------------------------------------------------


def test_scan_detects_case_sensitivity_and_sync_keeps_it(tmp_path, make_atlas):
    root = tmp_path / "root"
    write_file(root / "Photos" / "a.jpg")
    atlas = make_atlas(root)
    assert target_row(atlas).case_source == "platform"
    atlas.scan()
    row = target_row(atlas)
    assert (row.case_sensitive, row.case_source) == (probe_case_sensitive(str(root)), "detected")
    atlas.reconfigure()  # 重新同步 YAML 不會蓋掉實測值
    assert target_row(atlas).case_source == "detected"


def test_explicit_setting_and_nas_profile_win_over_detection(tmp_path, make_atlas):
    root = tmp_path / "root"
    write_file(root / "Photos" / "a.jpg")
    atlas = make_atlas(root, case_sensitive=True)
    atlas.scan()
    assert (target_row(atlas).case_sensitive, target_row(atlas).case_source) == (True, "target")

    atlas.settings = Settings(database_url=atlas.db_url, profile="nas",
                              targets=[TargetConfig(name="t", root=root)])
    with atlas.sf() as s:
        sync_targets(s, atlas.settings)
    atlas.scan()
    assert (target_row(atlas).case_sensitive, target_row(atlas).case_source) == (False, "profile")


def test_builtin_excludes_apply_during_scan(tmp_path, make_atlas):
    root = tmp_path / "root"
    write_file(root / "a.txt")
    write_file(root / "#recycle" / "old.txt")
    write_file(root / "docs" / "~$draft.docx")
    write_file(root / "docs" / "draft.docx")
    atlas = make_atlas(root)
    atlas.scan()
    assert atlas.paths() == {"a.txt", "docs", "docs/draft.docx"}
    atlas.reconfigure(builtin_exclude=False)
    atlas.scan()
    assert {"#recycle/old.txt", "docs/~$draft.docx"} <= atlas.paths()


# ---- 讀寫分離掛載（D33）------------------------------------------------------


@pytest.fixture
def ws(tmp_path, make_atlas):
    root = tmp_path / "ws"
    write_file(root / "inbox" / "a.txt", "aaa")
    write_file(root / "keep.txt", "keep")
    atlas = make_atlas(root, max_mode="full")
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, key = create_key(s, "agent", None, "full", "clear", False)

    def plan(ops):
        r = svc.invoke("propose_plan", key, "test", target="t", title="t", ops=ops)
        with atlas.sf() as s:
            plan_admin.approve(s, r["plan_id"])
        return r["plan_id"]

    def use_exec_root(exec_root):
        atlas.reconfigure(max_mode="full", exec_root=exec_root)
        return Executor(atlas.sf, atlas.settings)

    return atlas, root, plan, use_exec_root


def plan_status(atlas, pid):
    with atlas.sf() as s:
        p = s.get(Plan, pid)
        return p.status, p.notes


def test_executor_writes_through_exec_root(ws):
    atlas, root, plan, use_exec_root = ws
    # 同一個資料夾的另一種寫法，代表「同一份資料的另一個掛載點」
    ex = use_exec_root(root / ".")
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    assert ex.execute(pid) == "succeeded"
    assert (root / "a.txt").read_text() == "aaa"
    assert atlas.entry("a.txt") is not None
    assert ex.undo(pid) == "undone"
    assert (root / "inbox" / "a.txt").exists()


def test_mismatched_exec_root_fails_before_touching_anything(ws, tmp_path):
    atlas, root, plan, use_exec_root = ws
    other = tmp_path / "other"
    write_file(other / "unrelated.txt")
    ex = use_exec_root(other)
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    assert ex.execute(pid) == "failed"
    status, notes = plan_status(atlas, pid)
    assert "exec_root" in notes
    assert (root / "inbox" / "a.txt").exists() and not (other / ".fileatlas-quarantine").exists()


def test_undo_and_quarantine_refuse_a_mismatched_exec_root_without_changing_state(ws, tmp_path):
    atlas, root, plan, use_exec_root = ws
    ex = use_exec_root(None)
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    assert ex.execute(pid) == "succeeded"

    other = tmp_path / "other"
    write_file(other / "unrelated.txt")
    ex = use_exec_root(other)
    with pytest.raises(ExecutorError, match="exec_root"):
        ex.undo(pid)
    assert plan_status(atlas, pid)[0] == "succeeded"  # 鎖沒有被取走
    with atlas.sf() as s:
        item_id = s.query(QuarantineItem).one().id
    with pytest.raises(OpFailed, match="exec_root"):
        quarantine.restore(atlas.sf, atlas.settings, item_id)
    assert not (root / "inbox" / "a.txt").exists()


# ---- CLI ------------------------------------------------------------------


def test_targets_list_shows_effective_values_and_sources(tmp_path, make_atlas, monkeypatch):
    root = tmp_path / "root"
    write_file(root / "Photos" / "a.jpg")
    atlas = make_atlas(root)
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\nprofile: nas\ntargets:\n  - name: t\n    root: {root.as_posix()}\n"
                   f"    exec_root: {(tmp_path / 'rw').as_posix()}\n", encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)
    run = CliRunner().invoke(app, ["-c", str(cfg), "targets", "sync"])
    assert run.exit_code == 0, run.output
    out = CliRunner().invoke(app, ["-c", str(cfg), "targets", "list"]).output
    assert "profile：nas" in out
    assert "大小寫=不分（profile）" in out
    assert (tmp_path / "rw").as_posix() in out.replace("\\", "/")
    assert "內建排除=開" in out
