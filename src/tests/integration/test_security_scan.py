"""掃描的穩健性：單一檔案、名稱、日期或資料夾有問題，只能影響它自己；沒掃到的不能當成已刪除。"""

from __future__ import annotations

import os
import random
import shutil
import threading
import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import event, func, insert, inspect, select, update
from sqlalchemy.exc import OperationalError

from fileatlas.platform import fs
from fileatlas.platform.fs import to_os_path
from fileatlas.platform.names import restore_name
from fileatlas.store.tree import bounded_sum
from fileatlas.store.db import upgrade
from fileatlas.store.models import Entry, ScanError, ScanRun
from fileatlas.surveyor import queue
from fileatlas.surveyor import runner as runner_mod
from fileatlas.surveyor.moves import Rec, match_moves
from fileatlas.surveyor.queue import enqueue
from fileatlas.surveyor.runner import ScanRunner, recompute_aggregates, subtree_rows
from fileatlas.surveyor.safety import drop_unknown
from fileatlas.worker import Worker
from tests.conftest import link_dir, write_file


def errors(atlas, run) -> list[tuple[str, str]]:
    with atlas.sf() as s:
        return [tuple(r) for r in s.execute(select(ScanError.rel_path, ScanError.error_type)
                                            .where(ScanError.run_id == run.id).order_by(ScanError.id))]




# ---- 全量掃描的策略 -------------------------------------------------------


def _runs(atlas) -> list[ScanRun]:
    with atlas.sf() as s:
        return list(s.scalars(select(ScanRun).order_by(ScanRun.id)))


def test_upgrade_after_the_policy_check_is_checked_again_when_the_run_starts(tree, make_atlas, monkeypatch):
    # 輪詢開始時的判斷之後，排在後面的增量仍可能被升級；策略是管理者限制 agent 重讀內容的唯一方法
    atlas = make_atlas(tree, full_policy={"min_interval_hours": 999})
    atlas.scan(full=True)
    w = Worker(atlas.sf, atlas.settings)
    first = w.enqueue_scan("t")
    checked = w.apply_full_policy

    def upgraded_afterwards(now=None):
        checked(now)
        assert w.enqueue_scan("t", trigger="mcp", full=True) == first

    monkeypatch.setattr(w, "apply_full_policy", upgraded_afterwards)
    w.tick()
    run = _runs(atlas)[-1]
    assert (run.id, run.status, run.mode) == (first, "succeeded", "incremental") and "未達策略" in run.notes


def test_full_scan_whose_turn_comes_after_the_window_waits(tree, make_atlas):
    atlas = make_atlas(tree, full_policy={"window": "01:00-06:00"})
    with atlas.sf() as s:
        run_id = enqueue(s, 1, "manual", full=True).run.id
    noon = datetime(2026, 1, 5, 12, tzinfo=UTC)
    ScanRunner(atlas.sf, atlas.settings).run("t", queued_run_id=run_id, now=noon, tz=UTC)
    run = _runs(atlas)[-1]
    assert (run.status, run.mode, run.started_at) == ("deferred", "full", None) and atlas.paths() == set()


def test_simultaneous_full_requests_queue_only_one_scan(tree, make_atlas, monkeypatch):
    # 查詢「有沒有排程」與新增之間讓另一個請求插隊：兩個都看到沒有，就會連續重讀整個 target 兩次
    atlas = make_atlas(tree)
    gate = threading.Barrier(2)

    def wait_for_the_other(_s):
        try:
            gate.wait(1)
        except threading.BrokenBarrierError:
            pass

    monkeypatch.setattr(queue, "notify_work", wait_for_the_other)

    def request():
        with atlas.sf() as s:
            enqueue(s, 1, "manual", full=True)

    threads = [threading.Thread(target=request) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert [r.mode for r in _runs(atlas)] == ["full"]


def test_asking_for_a_pending_scan_leaves_nothing_locked(tree, make_atlas):
    atlas = make_atlas(tree)
    with atlas.sf() as a, atlas.sf() as b:
        first = enqueue(a, 1, "manual").run.id
        again = enqueue(a, 1, "manual")
        assert again.already_pending and again.run.id == first
        if atlas.engine.dialect.name == "sqlite":
            b.connection().exec_driver_sql("PRAGMA busy_timeout=100")
        b.execute(update(ScanRun).values(notes="x"))  # a 還沒關閉，別人也要能寫入
        b.commit()


# ---- 很多項目時的比對 -----------------------------------------------------


def test_matching_many_identical_files_is_not_quadratic():
    n = 20_000
    old = [Rec(i, f"a/{i}", str(i), "file", 0, 0, "h", None, None) for i in range(n)]
    new = [Rec(n + i, f"b/{i}", str(i), "file", 0, 0, "h", None, None) for i in range(n)]
    t0 = time.perf_counter()
    matches = match_moves(old, new, use_inode=False)
    assert time.perf_counter() - t0 < 3
    assert {(m.old_id, m.new_id) for m in matches} == {(i, n + i) for i in range(n)}


def test_many_unreadable_paths_are_filtered_quickly_with_the_same_result():
    n = 50_000
    unknown = [f"locked/{i}" for i in range(n)]
    cands = [*unknown, "locked/1/inner/x", "locked", "locked/1x", "free/a"]
    t0 = time.perf_counter()
    assert drop_unknown(cands, unknown) == ["locked", "locked/1x", "free/a"]
    assert time.perf_counter() - t0 < 3
    assert drop_unknown(["a", "b/c"], [""]) == []  # 根目錄讀不到涵蓋全部


def test_many_missing_folders_are_looked_up_in_batches(tmp_path, make_atlas):
    # 逐一以路徑前綴查詢時，每個消失的資料夾都可能掃過整個 target
    root = tmp_path / "many"
    write_file(root / "keep.txt")
    for i in range(120):
        write_file(root / f"d{i}" / "sub" / "f.txt", str(i))
    atlas = make_atlas(root, delete_threshold=1.0)
    atlas.scan()
    for i in range(120):
        shutil.rmtree(root / f"d{i}")
    seen: list[str] = []
    event.listen(atlas.engine, "before_cursor_execute", lambda c, cur, sql, *a: seen.append(sql))
    run = atlas.scan()
    assert (run.status, run.deleted) == ("succeeded", 360) and atlas.paths() == {"keep.txt"}
    assert len(seen) < 60
    assert not [q for q in seen if "LIKE" in q]


def test_subtree_lookup_does_not_confuse_similar_names(tree, make_atlas):
    write_file(tree / "docs2" / "x.txt")
    write_file(tree / "do_s" / "y.txt")
    atlas = make_atlas(tree)
    atlas.scan()
    with atlas.sf() as s:
        rows = subtree_rows(s, 1, ["docs", "docs/deep", "do_s"])  # 互相包含也不重複計算
    assert sorted(r.rel_path for r in rows) == ["do_s", "do_s/y.txt", "docs", "docs/a.txt", "docs/b.md", "docs/deep",
                                                "docs/deep/c.txt"]


# ---- 路徑長度與層數 -------------------------------------------------------


def _deep_dir(root, names: list[str]) -> str:
    path = to_os_path(str(root))
    for n in names:
        path = os.path.join(path, n)
    os.makedirs(path)
    with open(os.path.join(path, "leaf.txt"), "w", encoding="utf-8") as f:
        f.write("x")
    return path


@pytest.mark.skipif(os.name != "nt", reason="POSIX 的 makedirs 受 PATH_MAX 限制；test_long_paths.py 涵蓋")
def test_long_random_path_is_indexed_and_can_be_deleted(tmp_path, make_atlas):
    # 隨機字元壓縮不了：PostgreSQL 的 btree 索引放不下這種路徑（約 2.7 KB）
    rnd = random.Random(1)
    names = ["".join(rnd.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=200)) for _ in range(20)]
    root = tmp_path / "long"
    write_file(root / "top.txt")
    _deep_dir(root, names)
    atlas = make_atlas(root, delete_threshold=1.0)
    run = atlas.scan()
    assert (run.status, run.errors) == ("succeeded", 0)
    assert atlas.entry("/".join([*names, "leaf.txt"])).hash_xx
    shutil.rmtree(to_os_path(str(root / names[0])))
    assert atlas.scan().status == "succeeded" and atlas.paths() == {"top.txt"}


def test_paths_over_the_limit_are_reported_not_dropped(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    before = atlas.paths()
    monkeypatch.setattr(runner_mod, "MAX_PATH_BYTES", len("docs/a.txt") - 1)
    write_file(tree / "docs" / "new-long-name.txt")
    run = atlas.scan()
    assert (run.status, run.deleted, run.pending_deletions) == ("succeeded", 0, 0)
    assert atlas.paths() == before  # 先前索引過的保留，新的不加入
    assert ("docs", "too_long") in errors(atlas, run)


def test_built_in_depth_limit_reports_and_keeps_existing_entries(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    before = atlas.paths()
    monkeypatch.setattr(runner_mod, "DEFAULT_MAX_DEPTH", 2)
    run = atlas.scan()
    assert (run.status, run.deleted, run.pending_deletions) == ("succeeded", 0, 0) and atlas.paths() == before
    assert errors(atlas, run) == [("docs/deep", "too_long")]
    atlas.reconfigure(max_depth=5)  # 使用者明確設定時以設定為準
    assert atlas.scan().errors == 0


def test_migration_for_long_paths_round_trips(tree, make_atlas):
    from alembic import command

    from fileatlas.store.db import alembic_config

    atlas = make_atlas(tree)
    atlas.scan()
    before = atlas.paths()

    def names() -> set[str]:
        i = inspect(atlas.engine)
        return ({x["name"] for x in i.get_indexes("entries")}
                | {x["name"] for x in i.get_unique_constraints("entries")})

    pg = atlas.engine.dialect.name == "postgresql"
    assert ("uq_entries_target_path_sha" in names(), "uq_entries_target_path" in names()) == (pg, not pg)
    command.downgrade(alembic_config(atlas.db_url), "0020")
    assert "uq_entries_target_path" in names() and "uq_entries_target_path_sha" not in names()
    upgrade(atlas.db_url)
    assert atlas.paths() == before and atlas.scan().status == "succeeded"


def test_same_path_cannot_be_stored_twice(tree, make_atlas):
    from sqlalchemy.exc import IntegrityError

    atlas = make_atlas(tree)
    atlas.scan()
    for rel in ("docs", "back\\slash", "\\x41"):  # 反斜線是合法的 POSIX 檔名
        row = dict(target_id=1, kind="file", rel_path=rel, name=rel, depth=1, mtime_ns=0)
        with atlas.sf() as s, pytest.raises(IntegrityError):
            s.execute(insert(Entry), [row, row])


# ---- 數值上限 -------------------------------------------------------------


def test_huge_declared_sizes_do_not_break_totals(tree, make_atlas):
    # 稀疏檔不占空間，卻可以宣告接近 2^63 的大小
    atlas = make_atlas(tree)
    atlas.scan()
    with atlas.sf() as s:
        s.execute(update(Entry).where(Entry.rel_path.in_(["docs/a.txt", "docs/b.md"])).values(size=2**63 - 1))
        recompute_aggregates(s, 1)
        s.commit()
        assert s.scalar(select(bounded_sum(Entry.size)).where(Entry.kind == "file")) == 2**63 - 1
        assert s.scalar(select(func.coalesce(bounded_sum(Entry.size), 0)).where(Entry.rel_path == "none")) == 0
        assert s.scalar(select(bounded_sum(Entry.size)).where(Entry.rel_path.like("photos/%"))) == 8
    assert atlas.entry("docs").subtree_size == 2**63 - 1 and atlas.entry("photos").subtree_size == 8


def test_future_modification_time_is_read_only_once(tree, make_atlas, monkeypatch):
    # 日期設在未來的檔案內容沒有變：每次都重讀的話，少數幾個大檔就能讓 worker 一直忙
    far = time.time_ns() + 10 * 365 * 86400 * 10**9
    os.utime(tree / "docs" / "a.txt", ns=(far, far))
    soon = time.time_ns() + 60 * 10**9  # 時鐘略快的伺服器剛寫入的檔案：仍要再確認
    os.utime(tree / "docs" / "b.md", ns=(soon, soon))
    atlas = make_atlas(tree)
    atlas.scan()
    assert not atlas.entry("docs/a.txt").needs_recheck and atlas.entry("docs/b.md").needs_recheck
    read: list[str] = []
    real = runner_mod.run_job
    monkeypatch.setattr(runner_mod, "run_job", lambda j, *a: read.append(j.meta.rel_path) or real(j, *a))
    atlas.scan()
    assert read == ["docs/b.md"]


# ---- 正規化後同名 ---------------------------------------------------------

NFC, NFD = "caf\u00e9", "cafe\u0301"


@pytest.mark.parametrize("original", [NFC, NFD])
@pytest.mark.parametrize("backwards", [False, True])
def test_twin_name_never_takes_over_an_indexed_folder(tmp_path, make_atlas, monkeypatch, original, backwards):
    # 使用者核准的是索引中看到的內容；項目若改指到另一個資料夾，實際搬走的就不是核准的那個
    root = tmp_path / "root"
    write_file(root / original / "mine.txt", "mine")
    atlas = make_atlas(root)
    atlas.scan()
    entry_id = atlas.entry(NFC).id
    twin = NFD if original == NFC else NFC
    write_file(root / twin / "junk.txt", "junk")
    if len(os.listdir(root)) == 1:
        pytest.skip("這個檔案系統不區分正規化形式")
    real = runner_mod.list_dir

    def ordered(path, *args):
        entries, errs = real(path, *args)
        return sorted(entries, key=lambda e: e.os_name, reverse=backwards), errs

    monkeypatch.setattr(runner_mod, "list_dir", ordered)
    for _ in range(2):
        run = atlas.scan()
        e = atlas.entry(NFC)
        assert e.id == entry_id and restore_name(e.name, e.name_raw) == original
        assert atlas.paths() == {NFC, f"{NFC}/mine.txt"} and errors(atlas, run) == [(NFC, "encoding")]


def test_twin_does_not_replace_an_original_that_is_unreadable_this_time(tmp_path, make_atlas, monkeypatch):
    root = tmp_path / "root"
    write_file(root / NFC / "mine.txt", "mine")
    write_file(root / "other.txt")
    atlas = make_atlas(root)
    atlas.scan()
    write_file(root / NFD / "junk.txt", "junk")
    if len(os.listdir(root)) == 2:
        pytest.skip("這個檔案系統不區分正規化形式")
    real = runner_mod.list_dir

    def denied(path, *args):
        entries, errs = real(path, *args)
        hidden = [e for e in entries if e.os_name == NFC]
        errs += [fs.EntryError(e.os_name, "permission", "denied") for e in hidden]
        return [e for e in entries if e not in hidden], errs

    monkeypatch.setattr(runner_mod, "list_dir", denied)
    run = atlas.scan()
    assert run.deleted == 0 and atlas.paths() == {NFC, f"{NFC}/mine.txt", "other.txt"}


def test_renaming_to_another_spelling_updates_the_stored_name(tmp_path, make_atlas):
    root = tmp_path / "root"
    write_file(root / NFD / "mine.txt", "mine")
    atlas = make_atlas(root)
    atlas.scan()
    before = atlas.entry(NFC)
    os.rename(root / NFD, root / NFC)
    run = atlas.scan()
    after = atlas.entry(NFC)
    assert (after.id, after.name_raw, run.added, run.deleted) == (before.id, None, 0, 0)


# ---- 掃描紀錄 -------------------------------------------------------------


def test_old_scan_errors_are_pruned_but_recent_ones_stay(tree, make_atlas, monkeypatch):
    write_file(tree / "bad.docx", "not a zip")
    atlas = make_atlas(tree)
    monkeypatch.setattr(runner_mod, "KEEP_ERROR_RUNS", 3)
    runs = [atlas.scan(full=True) for _ in range(6)]
    assert all(r.errors for r in runs)
    with atlas.sf() as s:
        kept = set(s.scalars(select(ScanError.run_id)))
    assert kept == {r.id for r in runs[2:]}  # 這次的，加上之前最近 3 次


def test_recorded_errors_per_run_are_capped_with_the_real_count(tree, make_atlas, monkeypatch):
    for i in range(5):
        write_file(tree / f"bad{i}.docx", "not a zip")  # 加上 tree 裡兩個假的 jpg
    monkeypatch.setattr(runner_mod, "MAX_RUN_ERRORS", 2)
    atlas = make_atlas(tree)
    run = atlas.scan()
    assert run.status == "succeeded" and run.errors == 7 and len(errors(atlas, run)) == 2
    assert "錯誤共 7 筆" in run.notes


def test_database_error_note_has_no_sql_parameters(tree, make_atlas, monkeypatch):
    # run 的備註會經由 API 回傳，擷取的內文不能從這裡流出
    def full_disk(self, results):
        raise OperationalError("INSERT INTO entry_text", {"text": "SECRET-TEXT"}, Exception("full: SECRET-TEXT"))

    monkeypatch.setattr(runner_mod._Scan, "_save_results", full_disk)
    atlas = make_atlas(tree)
    with pytest.raises(OperationalError):
        atlas.scan()
    run = _runs(atlas)[-1]
    assert run.status == "failed" and "資料庫錯誤" in run.notes
    assert "SECRET" not in run.notes and "INSERT" not in run.notes


def test_database_exceptions_hide_parameters(make_atlas, tree):
    atlas = make_atlas(tree)
    with atlas.sf() as s, pytest.raises(Exception) as ei:
        s.execute(insert(ScanRun), [{"target_id": 1, "trigger": "x", "status": None, "notes": "SECRET-TEXT"}])
    assert "SECRET-TEXT" not in str(ei.value)


def test_extractor_error_message_is_not_copied_into_the_scan_log(tree, make_atlas, monkeypatch):
    class Leaky:
        name, version, max_read = "leaky", 1, None

        def applies(self, meta):
            return meta.name == "a.txt"

        def extract(self, reader, meta, opts):
            raise ValueError("invalid literal: 'SECRET-TEXT'")

    real = runner_mod.load_extractors
    monkeypatch.setattr(runner_mod, "load_extractors", lambda: [*real(), Leaky()])
    atlas = make_atlas(tree)
    run = atlas.scan()
    with atlas.sf() as s:
        [msg] = s.scalars(select(ScanError.message).where(ScanError.run_id == run.id, ScanError.rel_path == "docs/a.txt"))
    assert msg == "leaky: ValueError"


# ---- 連結與網路 -----------------------------------------------------------


def test_followed_link_to_a_sensitive_file_is_sensitive(tree, make_atlas):
    link = tree / "notes.txt"
    try:
        link.symlink_to(tree / ".env")
    except OSError:
        pytest.skip("沒有建立檔案連結的權限")
    atlas = make_atlas(tree, follow_symlinks=True)
    atlas.scan()
    e = atlas.entry("notes.txt")
    assert e.is_sensitive and e.hash_xx is None and not atlas.entry("readme.txt").is_sensitive


def test_link_name_is_checked_against_its_real_target(tree, make_atlas, monkeypatch):
    # 同上，但不需要建立連結的權限
    atlas = make_atlas(tree, follow_symlinks=True)
    real_link, real_path = os.path.islink, os.path.realpath
    monkeypatch.setattr(os.path, "islink", lambda p: str(p).endswith("readme.txt") or real_link(p))
    monkeypatch.setattr(os.path, "realpath", lambda p, **k: real_path(
        str(p)[: -len("readme.txt")] + ".env" if str(p).endswith("readme.txt") else p, **k))
    atlas.scan()
    assert atlas.entry("readme.txt").is_sensitive and atlas.entry("readme.txt").hash_xx is None
    assert not atlas.entry("docs/a.txt").is_sensitive


def test_files_below_a_linked_folder_use_the_real_location(tree, tmp_path, make_atlas):
    write_file(tmp_path / "private" / "plan.txt", "p")
    link_dir(tree / "shared", tmp_path / "private")
    atlas = make_atlas(tree, follow_symlinks=True, sensitive=["**/private/*"])
    atlas.scan()
    assert atlas.entry("shared/plan.txt").is_sensitive and not atlas.entry("docs/a.txt").is_sensitive


def test_large_but_progressing_directory_is_not_a_timeout(tmp_path, monkeypatch):
    # 逾時是為了偵測卡住的連線；只是檔案很多的資料夾不能讓整個 target 都掃不了
    for i in range(8):
        write_file(tmp_path / f"{i}.txt")
    real = fs._to_entry

    def slow(*args):
        time.sleep(0.1)
        return real(*args)

    monkeypatch.setattr(fs, "_to_entry", slow)
    entries, errs = fs.list_dir_timeout(str(tmp_path), 0.3)
    assert len(entries) == 8 and errs == []
