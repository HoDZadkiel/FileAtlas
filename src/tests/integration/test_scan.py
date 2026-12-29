"""掃描器整合測試：真實的假檔案樹 + 真實 DB（SQLite；設定 FILEATLAS_TEST_PG_URL 時也跑 PostgreSQL）。"""

from __future__ import annotations

import os
import shutil
import time
import unicodedata

import pytest
from sqlalchemy import select

from fileatlas.platform.fs import to_os_path
from fileatlas.platform.names import restore_name
from fileatlas.store.models import Entry, EntryHistory, ScanError, ScanRun
from fileatlas.surveyor import runner as runner_mod
from fileatlas.surveyor.runs import approve_run, reject_run
from tests.conftest import OLD_NS, write_file

BASE_PATHS = {
    "docs", "docs/a.txt", "docs/b.md", "docs/deep", "docs/deep/c.txt",
    "photos", "photos/p1.jpg", "photos/p2.jpg", ".env", "readme.txt",
}


def history(atlas, run_id: int) -> list[tuple[str, str]]:
    with atlas.sf() as s:
        rows = s.execute(
            select(EntryHistory.change_type, EntryHistory.old_rel_path, EntryHistory.new_rel_path)
            .where(EntryHistory.run_id == run_id)
        ).all()
    return sorted((c, n or o) for c, o, n in rows)


# ---- 首次掃描與彙總 -------------------------------------------------------


def test_first_scan_indexes_tree_respecting_rules(tree, make_atlas):
    atlas = make_atlas(tree)
    run = atlas.scan()
    assert run.status == "succeeded"
    # node_modules 被 exclude，整棵都不該進索引
    assert atlas.paths() == BASE_PATHS
    assert run.added == len(BASE_PATHS)
    assert atlas.entry(".env").is_sensitive
    assert not atlas.entry("readme.txt").is_sensitive
    assert atlas.entry("docs/deep/c.txt").depth == 3
    assert atlas.entry("photos/p1.jpg").ext == "jpg"


def test_directory_aggregates_match_files_beneath(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    docs = atlas.entry("docs")
    # a.txt(5) + b.md(3) + deep/c.txt(1)
    assert (docs.subtree_size, docs.subtree_files, docs.subtree_dirs) == (9, 3, 1)
    root = atlas.entry("")
    assert root.subtree_files == 7 and root.subtree_dirs == 3
    assert root.subtree_size == 5 + 3 + 1 + 4 + 4 + len("SECRET=1") + 2


# ---- 增量 -----------------------------------------------------------------


def test_rescan_without_changes_writes_no_history(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    run = atlas.scan()
    assert (run.added, run.modified, run.meta_changed, run.deleted) == (0, 0, 0, 0)
    assert history(atlas, run.id) == []


def test_content_change_is_recorded_as_modified(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    write_file(tree / "docs" / "a.txt", "hello world", mtime_ns=OLD_NS + 10**9)
    run = atlas.scan()
    assert run.modified == 1
    assert history(atlas, run.id) == [("modified", "docs/a.txt")]
    assert atlas.entry("docs/a.txt").size == len("hello world")
    assert atlas.entry("docs").subtree_size == 9 - 5 + len("hello world")


def test_small_deletion_is_applied_with_subtree_history(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    shutil.rmtree(tree / "docs" / "deep")  # 2 筆 / 10 筆 = 20%，未超過門檻
    run = atlas.scan()
    assert run.status == "succeeded" and run.deleted == 2
    assert history(atlas, run.id) == [("deleted", "docs/deep"), ("deleted", "docs/deep/c.txt")]
    assert "docs/deep/c.txt" not in atlas.paths()


def test_new_exclude_rule_removes_entries_from_index(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    atlas.reconfigure(exclude=["**/node_modules", "*.md"])
    run = atlas.scan()
    assert "docs/b.md" not in atlas.paths()
    assert run.deleted == 1


def test_file_replaced_by_directory_with_same_name(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    os.remove(tree / "readme.txt")
    write_file(tree / "readme.txt" / "inner.txt", "i")
    run = atlas.scan()
    assert atlas.entry("readme.txt").kind == "dir"
    assert "readme.txt/inner.txt" in atlas.paths()
    assert ("deleted", "readme.txt") in history(atlas, run.id)


def test_file_modified_during_scan_is_rechecked_once_without_spurious_history(tree, make_atlas):
    atlas = make_atlas(tree)
    now = time.time_ns()
    write_file(tree / "fresh.txt", "new", mtime_ns=now)
    atlas.scan()
    # mtime 落在精度範圍內：這次讀到的可能是寫到一半的狀態，下一輪要再確認
    assert atlas.entry("fresh.txt").needs_recheck
    run = atlas.scan()
    # 複查後 size / mtime 都沒變，不該產生「modified」雜訊
    assert history(atlas, run.id) == []
    assert run.modified == 0


def test_max_depth_limits_indexing_and_prunes_deeper_entries(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    # 縮小深度會一次移除 60% 的紀錄；這是設定變更造成的，此處調高門檻
    atlas.reconfigure(max_depth=1, delete_threshold=1.0)
    atlas.scan()
    # 深度 1 的資料夾會被記錄但不展開；原本更深的紀錄要移除
    assert "docs" in atlas.paths()
    assert "docs/a.txt" not in atlas.paths()


# ---- 安全閥與異常 ---------------------------------------------------------


def test_mass_deletion_is_held_for_approval(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    shutil.rmtree(tree / "docs")
    shutil.rmtree(tree / "photos")  # 刪 8 / 10 筆，超過 30%
    run = atlas.scan()
    assert run.status == "suspicious"
    assert run.pending_deletions == 8 and run.deleted == 0
    assert "docs/a.txt" in atlas.paths()  # 索引維持原狀

    with atlas.sf() as s:
        assert approve_run(s, run.id) == 8
    assert atlas.paths() == {".env", "readme.txt"}
    with atlas.sf() as s:
        assert s.get(ScanRun, run.id).status == "succeeded"


def test_rejected_mass_deletion_keeps_index(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    shutil.rmtree(tree / "docs")
    shutil.rmtree(tree / "photos")
    run = atlas.scan()
    with atlas.sf() as s:
        reject_run(s, run.id)
    assert atlas.paths() == BASE_PATHS


def test_threshold_can_be_raised_per_target(tree, make_atlas):
    atlas = make_atlas(tree, delete_threshold=0.9)
    atlas.scan()
    shutil.rmtree(tree / "docs")
    shutil.rmtree(tree / "photos")
    assert atlas.scan().status == "succeeded"


def test_missing_root_fails_without_deleting_anything(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    shutil.rmtree(tree)
    run = atlas.scan()
    assert run.status == "failed"
    assert atlas.paths() == BASE_PATHS


def test_empty_root_is_treated_as_vanished_mount(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    shutil.rmtree(tree)
    tree.mkdir()
    run = atlas.scan()
    assert run.status == "failed" and "已連線" in run.notes
    assert atlas.paths() == BASE_PATHS


def test_unreadable_directory_keeps_its_entries_and_records_error(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    real = runner_mod.list_dir

    def flaky(os_dir, follow=False, *args):
        if os.path.basename(os_dir) == "photos":
            raise PermissionError(13, "Permission denied", os_dir)
        return real(os_dir, follow, *args)

    monkeypatch.setattr(runner_mod, "list_dir", flaky)
    run = atlas.scan()
    assert run.status == "succeeded" and run.errors == 1 and run.deleted == 0
    assert {"photos/p1.jpg", "photos/p2.jpg"} <= atlas.paths()
    with atlas.sf() as s:
        err = s.scalar(select(ScanError).where(ScanError.run_id == run.id))
    assert (err.rel_path, err.error_type) == ("photos", "permission")


def test_concurrent_run_is_skipped(tree, make_atlas):
    atlas = make_atlas(tree)
    first = atlas.scan()
    with atlas.sf() as s:  # 模擬另一個行程正在掃描
        s.get(ScanRun, first.id).status = "running"
        s.commit()
    run = atlas.scan()
    assert run.status == "skipped"


def test_approve_is_refused_when_a_newer_run_exists(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    shutil.rmtree(tree / "docs")
    shutil.rmtree(tree / "photos")
    suspicious = atlas.scan()
    atlas.scan()  # 新的一輪又被擋下，舊的那筆已過時
    with atlas.sf() as s:
        try:
            approve_run(s, suspicious.id)
        except Exception as exc:  # noqa: BLE001
            assert "過時" in str(exc)
        else:
            raise AssertionError("過時的 run 不應能核准")


def test_paths_longer_than_windows_max_path_are_indexed(tmp_path, make_atlas):
    root = tmp_path / "long"
    deep_rel = "/".join(["d" * 40] * 8) + "/leaf.txt"  # 超過 330 字元
    target = to_os_path(str(root / deep_rel))
    os.makedirs(os.path.dirname(target))
    with open(target, "w", encoding="utf-8") as f:
        f.write("x")
    os.utime(target, ns=(OLD_NS, OLD_NS))
    atlas = make_atlas(root)
    run = atlas.scan()
    assert run.errors == 0
    assert deep_rel in atlas.paths()


def test_nfd_filename_is_indexed_as_nfc_with_original_kept(tmp_path, make_atlas):
    root = tmp_path / "uni"
    nfd = unicodedata.normalize("NFD", "café.txt")
    write_file(root / nfd, "x")
    atlas = make_atlas(root)
    atlas.scan()
    e = atlas.entry("café.txt")  # 以 NFC 查得到
    assert e is not None
    if e.name_raw is not None:  # 檔案系統保留了 NFD 原名（NTFS / ext4）時才會有
        assert restore_name(e.name, e.name_raw) == nfd
    # 再掃一次不能因為正規化而誤判成刪除 + 新增
    run = atlas.scan()
    assert (run.added, run.deleted) == (0, 0)


def test_scanner_never_modifies_files(tree, make_atlas):
    # 唯讀原則：掃描前後每個檔案的內容與 mtime 都不變
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tree.rglob("*") if p.is_file()}
    atlas = make_atlas(tree)
    atlas.scan()
    atlas.scan()
    after = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tree.rglob("*") if p.is_file()}
    assert before == after
    with atlas.sf() as s:
        assert s.scalar(select(Entry).where(Entry.rel_path == "node_modules")) is None


# ---- 一個檔案不能讓整個 target 停止更新 ---------------------------------


@pytest.mark.parametrize("ns", [2**63 + 10**18, -(2**63) - 10**17])  # 約 2293 年、1674 年
def test_extreme_timestamps_do_not_stop_the_scan(make_atlas, tree, ns):
    from fileatlas.services.shaping import ns_to_iso

    bad = tree / "docs" / "a.txt"
    os.utime(bad, ns=(ns, ns))
    os.utime(tree, ns=(ns, ns))
    atlas = make_atlas(tree)
    assert atlas.scan().status == "succeeded"
    assert {"docs/a.txt", "photos/p1.jpg", "readme.txt"} <= atlas.paths()
    assert ns_to_iso(atlas.entry("docs/a.txt").mtime_ns)  # 查詢也要能顯示
    run = atlas.scan()
    assert (run.status, run.modified) == ("succeeded", 0)  # 夾到上下限後仍是同一個值，不能每次都算有變更


def test_unreadable_entry_with_an_undecodable_name_is_recorded(make_atlas, tree, monkeypatch):
    from fileatlas.platform.fs import EntryError
    from fileatlas.surveyor import runner

    real = runner.list_dir

    def with_error(path, *args):
        entries, errors = real(path, *args)
        if path.endswith("docs"):
            errors.append(EntryError("\udcff.txt", "permission", "denied: \udcff.txt"))
        return entries, errors

    monkeypatch.setattr(runner, "list_dir", with_error)
    atlas = make_atlas(tree)
    assert atlas.scan().status == "succeeded"
    with atlas.sf() as s:
        [e] = s.scalars(select(ScanError).where(ScanError.error_type == "permission"))
    assert e.rel_path == "docs/\\udcff.txt"  # 與一般項目相同的顯示方式


@pytest.mark.parametrize("result", ["data", "text", "error"])
def test_one_file_with_unstorable_features_does_not_stop_the_scan(make_atlas, tree, monkeypatch, result):
    from fileatlas.extractors.base import ExtractResult
    from fileatlas.surveyor import runner

    class Evil:
        name, version, max_read = "evil", 1, None

        def applies(self, meta):
            return meta.name == "a.txt"

        def extract(self, reader, meta, opts):
            if result == "error":
                raise ValueError("Unsupported filter /Foo\x00\ud800")
            return ExtractResult(data={"pages": b"\x01"}) if result == "data" else ExtractResult(text="x\ud800")

    real = runner.load_extractors
    monkeypatch.setattr(runner, "load_extractors", lambda: [*real(), Evil()])
    atlas = make_atlas(tree)
    assert atlas.scan().status == "succeeded"
    assert atlas.entry("readme.txt").hash_xx and atlas.entry("docs/a.txt").hash_xx
