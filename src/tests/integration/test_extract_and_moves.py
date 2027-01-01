"""M2 整合測試：特徵擷取接入掃描流程、移動偵測。"""

from __future__ import annotations

import dataclasses
import os
import shutil

import pytest
from sqlalchemy import delete, event, select, update

from fileatlas.store.models import Entry, EntryHistory, Feature, ScanError
from fileatlas.surveyor import runner as runner_mod
from fileatlas.surveyor.runs import approve_run, pending_paths, reject_run
from tests.conftest import write_file


def features(atlas, rel: str) -> dict[str, Feature]:
    e = atlas.entry(rel)
    with atlas.sf() as s:
        return {f.extractor: f for f in s.scalars(select(Feature).where(Feature.entry_id == e.id))}


def history(atlas, run_id: int) -> list[EntryHistory]:
    with atlas.sf() as s:
        return list(s.scalars(select(EntryHistory).where(EntryHistory.run_id == run_id)))


def count_jobs(monkeypatch) -> list:
    calls = []
    real = runner_mod.run_job

    def spy(job, extractors, opts, *args):
        calls.append(job.meta.rel_path)
        return real(job, extractors, opts, *args)

    monkeypatch.setattr(runner_mod, "run_job", spy)
    return calls


# ---- 擷取 -----------------------------------------------------------------


def test_scan_records_hash_mime_and_features(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    a = atlas.entry("docs/a.txt")
    assert a.hash_xx and a.mime == "text/plain" and a.extract_sig
    assert features(atlas, "docs/a.txt")["text"].data["line_count"] == 0  # "hello" 沒有換行
    assert set(features(atlas, "docs/a.txt")) == {"mime", "hash", "text"}


def test_sensitive_file_gets_no_content_features(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    env = atlas.entry(".env")
    assert env.hash_xx is None and env.extract_sig is None
    assert features(atlas, ".env") == {}


def test_file_becoming_sensitive_has_its_features_purged(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    assert atlas.entry("readme.txt").hash_xx
    atlas.reconfigure(sensitive=["readme.txt"])
    atlas.scan()
    assert atlas.entry("readme.txt").hash_xx is None
    assert features(atlas, "readme.txt") == {}


def test_unchanged_files_are_not_reread(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    jobs = count_jobs(monkeypatch)
    atlas.scan()
    assert jobs == []  # 增量掃描的重點：沒變的檔案不重讀


def test_changing_extract_options_reextracts_existing_files(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    atlas.reconfigure(text_snippet=True)
    jobs = count_jobs(monkeypatch)
    atlas.scan()
    assert "docs/a.txt" in jobs
    assert features(atlas, "docs/a.txt")["text"].data["snippet"] == "hello"


def test_full_scan_rereads_every_readable_file(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    jobs = count_jobs(monkeypatch)
    run = atlas.scan(full=True)
    assert run.mode == "full" and run.modified == 0
    # 敏感檔與排除的檔案仍不讀
    assert sorted(jobs) == ["docs/a.txt", "docs/b.md", "docs/deep/c.txt", "photos/p1.jpg", "photos/p2.jpg",
                            "readme.txt"]


def test_full_scan_catches_content_change_that_kept_size_and_mtime(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    old = atlas.entry("docs/a.txt")
    write_file(tree / "docs" / "a.txt", "HELLO")  # 同大小、還原 mtime：metadata 看不出來
    assert atlas.scan().modified == 0  # 增量看不到
    run = atlas.scan(full=True)
    assert run.modified == 1
    new = atlas.entry("docs/a.txt")
    assert new.id == old.id and new.hash_xx != old.hash_xx and new.last_changed_run_id == run.id
    h = [h for h in history(atlas, run.id) if h.change_type == "modified"]
    assert len(h) == 1 and (h[0].old_hash, h[0].new_hash) == (old.hash_xx, new.hash_xx)
    with atlas.sf() as s:  # 同一輪還有假 jpg 的 extractor 錯誤，寫入順序取決於擷取執行緒，所以只比對內容變更
        errs = list(s.scalars(select(ScanError).where(ScanError.run_id == run.id,
                                                       ScanError.error_type == "content_changed")))
    assert [e.rel_path for e in errs] == ["docs/a.txt"]


def test_full_scan_after_option_change_does_not_report_false_changes(tree, make_atlas):
    # 擷取設定改變（例如部分 hash 門檻）時 hash 不可比較，不能當成內容變更
    atlas = make_atlas(tree)
    atlas.scan()
    atlas.reconfigure(partial_hash_threshold_mib=1, partial_hash_chunk_mib=1, hash_sha256=True)
    assert atlas.scan(full=True).modified == 0


def test_cloud_placeholder_is_never_read(tree, make_atlas, monkeypatch):
    real = runner_mod.list_dir

    def as_placeholder(os_dir, follow=False, *args):
        entries, errs = real(os_dir, follow, *args)
        return [dataclasses.replace(e, is_placeholder=e.name == "p1.jpg") for e in entries], errs

    monkeypatch.setattr(runner_mod, "list_dir", as_placeholder)
    jobs = count_jobs(monkeypatch)
    atlas = make_atlas(tree)
    atlas.scan()
    assert "photos/p1.jpg" not in jobs  # 讀內容會觸發雲端下載
    p1 = atlas.entry("photos/p1.jpg")
    assert p1.is_placeholder and p1.hash_xx is None and p1.mime == "image/jpeg"  # 只有副檔名推定


def test_modified_history_records_old_and_new_hash(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    old_hash = atlas.entry("docs/a.txt").hash_xx
    write_file(tree / "docs" / "a.txt", "changed!", mtime_ns=1_700_000_000 * 10**9)
    run = atlas.scan()
    (h,) = [h for h in history(atlas, run.id) if h.change_type == "modified"]
    assert h.old_hash == old_hash and h.new_hash == atlas.entry("docs/a.txt").hash_xx != old_hash


def test_failed_open_clears_stale_features_and_next_scan_recovers(tree, make_atlas, monkeypatch):
    # 回歸測試：開檔失敗後舊 features 若殘留，下次擷取會撞主鍵
    atlas = make_atlas(tree)
    atlas.scan()
    write_file(tree / "docs" / "a.txt", "changed", mtime_ns=1_700_000_000 * 10**9)
    real = runner_mod.run_job

    def locked(job, extractors, opts, *args):
        if job.meta.rel_path == "docs/a.txt":
            return dataclasses.replace(real(job, [], opts), open_error=("permission", "locked"), features=[])
        return real(job, extractors, opts)

    monkeypatch.setattr(runner_mod, "run_job", locked)
    run = atlas.scan()
    assert run.errors == 1
    assert atlas.entry("docs/a.txt").hash_xx is None and features(atlas, "docs/a.txt") == {}
    monkeypatch.setattr(runner_mod, "run_job", real)
    atlas.scan()  # 檔案可讀了，應能重新擷取而不出錯
    assert atlas.entry("docs/a.txt").hash_xx and "text" in features(atlas, "docs/a.txt")


# ---- 移動偵測 -------------------------------------------------------------


def test_rename_keeps_entry_id_and_features(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    before = atlas.entry("docs/a.txt")
    os.rename(tree / "docs" / "a.txt", tree / "docs" / "renamed.txt")
    run = atlas.scan()
    after = atlas.entry("docs/renamed.txt")
    assert after.id == before.id and after.first_seen_run_id == before.first_seen_run_id
    assert (run.moved, run.added, run.deleted) == (1, 0, 0)
    assert "hash" in features(atlas, "docs/renamed.txt")
    (h,) = history(atlas, run.id)
    assert (h.change_type, h.old_rel_path, h.new_rel_path) == ("moved", "docs/a.txt", "docs/renamed.txt")


def test_directory_move_is_one_logical_move(tree, make_atlas):
    atlas = make_atlas(tree)
    atlas.scan()
    docs_id = atlas.entry("docs").id
    c_id = atlas.entry("docs/deep/c.txt").id
    (tree / "archive").mkdir()
    shutil.move(str(tree / "docs"), str(tree / "archive" / "docs2024"))
    run = atlas.scan()
    assert run.deleted == 0 and run.added == 1  # 只有 archive 是新的
    assert atlas.entry("archive/docs2024").id == docs_id
    assert atlas.entry("archive/docs2024/deep/c.txt").id == c_id
    moved = {h.new_rel_path: h for h in history(atlas, run.id) if h.change_type == "moved"}
    assert moved["archive/docs2024"].via_parent_move is False
    assert moved["archive/docs2024/deep/c.txt"].via_parent_move is True
    # 彙總跟著搬過去
    assert atlas.entry("archive").subtree_files == 3


def test_reorganizing_most_files_is_not_mistaken_for_mass_deletion(tree, make_atlas):
    # 把 80% 的內容搬進新資料夾：若沒有移動偵測，安全閥會把它當成大量刪除擋下來
    atlas = make_atlas(tree)
    atlas.scan()
    (tree / "sorted").mkdir()
    shutil.move(str(tree / "docs"), str(tree / "sorted" / "docs"))
    shutil.move(str(tree / "photos"), str(tree / "sorted" / "photos"))
    run = atlas.scan()
    assert run.status == "succeeded"
    assert run.deleted == 0 and run.moved == 8


def test_move_detected_by_hash_when_inodes_are_unstable(tree, make_atlas):
    atlas = make_atlas(tree, inode_stable=False)  # 例如 SMB 掛載沒有 serverino
    atlas.scan()
    before = atlas.entry("photos/p1.jpg").id
    os.rename(tree / "photos" / "p1.jpg", tree / "p1-moved.jpg")
    run = atlas.scan()
    assert run.moved == 1 and atlas.entry("p1-moved.jpg").id == before
    (h,) = [h for h in history(atlas, run.id) if h.change_type == "moved"]
    assert h.move_method == "hash"


def test_sensitive_file_moves_with_its_folder(tmp_path, make_atlas):
    root = tmp_path / "r"
    write_file(root / "cfg" / "app.yaml", "a: 1")
    write_file(root / "cfg" / ".env", "SECRET=1")
    atlas = make_atlas(root)
    atlas.scan()
    env_id = atlas.entry("cfg/.env").id
    os.rename(root / "cfg", root / "config")
    run = atlas.scan()
    assert atlas.entry("config/.env").id == env_id  # 沒有 hash，靠父資料夾一起認出
    assert run.deleted == 0


# ---- 大量搬移：整批寫入 --------------------------------------------------


def test_applying_moves_takes_the_same_number_of_statements_however_many_files(tmp_path, make_atlas, monkeypatch):
    # 每筆搬移各自往返資料庫時，搬一萬個檔案要多等一分鐘；語句數不能隨檔案數增加
    root = tmp_path / "r"
    for i in range(45):
        write_file(root / ("few" if i < 5 else "many") / f"f{i}.txt", f"content {i}")
    atlas = make_atlas(root)
    atlas.scan()
    statements: list[str] = []
    event.listen(atlas.engine, "before_cursor_execute", lambda c, cur, sql, *a: statements.append(sql))
    counts = []
    cls = next(c for c in vars(runner_mod).values() if isinstance(c, type) and hasattr(c, "_apply_moves"))
    real = cls._apply_moves

    def spy(self, moves):
        n = len(statements)
        real(self, moves)
        counts.append((len(moves), len(statements) - n))

    monkeypatch.setattr(cls, "_apply_moves", spy)
    for folder in ("few", "many"):
        for p in list((root / folder).iterdir()):
            os.rename(p, p.with_name(f"new-{p.name}"))
        assert atlas.scan().deleted == 0
    assert [moved for moved, _ in counts] == [5, 40]
    assert counts[0][1] == counts[1][1]


def test_finishing_a_scan_does_not_query_every_missing_file(tmp_path, make_atlas, monkeypatch):
    # 檔案沒有子項，不需要各查一次子樹；在 PostgreSQL 上每次約 3 ms，是大量搬移、刪除的主要成本
    root = tmp_path / "r"
    for i in range(90):
        write_file(root / ("few" if i < 10 else "many") / f"f{i}.txt", f"content {i}")
    atlas = make_atlas(root, delete_threshold=1)
    atlas.scan()
    statements: list[str] = []
    event.listen(atlas.engine, "before_cursor_execute", lambda c, cur, sql, *a: statements.append(sql))
    counts = []
    cls = next(c for c in vars(runner_mod).values() if isinstance(c, type) and hasattr(c, "_finalize"))
    real = cls._finalize

    def spy(self, total_before):
        n = len(statements)
        real(self, total_before)
        counts.append(len(statements) - n)

    monkeypatch.setattr(cls, "_finalize", spy)
    for folder in ("few", "many"):  # 一半搬走、一半刪除
        files = sorted((root / folder).iterdir())
        for p in files[::2]:
            os.rename(p, p.with_name(f"new-{p.name}"))
        for p in files[1::2]:
            p.unlink()
        run = atlas.scan()
        assert (run.moved, run.deleted) == (len(files) // 2, len(files) // 2)
    assert counts[0] == counts[1]


@pytest.mark.parametrize("chunk", [1, 2, 500])
def test_nested_move_is_the_same_whether_parent_and_child_share_a_batch(tree, make_atlas, monkeypatch, chunk):
    # 父資料夾與子項可能落在同一批或不同批；兩種情況子項都要指到沿用的舊 id，否則目錄樹會斷掉
    monkeypatch.setattr(runner_mod, "DELETE_CHUNK", chunk)
    atlas = make_atlas(tree)
    atlas.scan()
    rels = ["docs", "docs/a.txt", "docs/deep", "docs/deep/c.txt"]
    ids = [atlas.entry(r).id for r in rels]
    os.rename(tree / "docs", tree / "papers")
    run = atlas.scan()
    assert run.deleted == 0 and run.added == 0
    moved = [atlas.entry(r.replace("docs", "papers", 1)) for r in rels]
    assert [e.id for e in moved] == ids
    assert [e.parent_id for e in moved[1:]] == [ids[0], ids[0], ids[2]]
    assert {h.change_type for h in history(atlas, run.id)} == {"moved"}


def test_swapping_two_folders_leaves_the_index_matching_the_disk(tree, make_atlas):
    # 兩邊的檔案同時搬到對方的資料夾；整批更新不能撞到路徑的唯一限制
    atlas = make_atlas(tree)
    atlas.scan()
    a, b, tmp = tree / "docs", tree / "photos", tree / "swap"
    os.rename(a, tmp)
    os.rename(b, a)
    os.rename(tmp, b)
    run = atlas.scan()
    assert run.status == "succeeded"
    with atlas.sf() as s:
        indexed = {r for r in s.scalars(select(Entry.rel_path)) if r}
    on_disk = {p.relative_to(tree).as_posix() for p in tree.rglob("*")}
    assert indexed == {r for r in on_disk if not r.startswith("node_modules")}  # 預設排除


def test_linking_and_moving_a_file_together_keeps_features_on_both(tree, make_atlas):
    # 複製特徵的來源要選舊列：選到本輪新增、稍後被併掉的那一列，另一個名稱就會少掉特徵直到下一輪
    atlas = make_atlas(tree)
    atlas.scan()
    os.rename(tree / "docs" / "a.txt", tree / "docs" / "m1.txt")
    os.link(tree / "docs" / "m1.txt", tree / "photos" / "m2.txt")
    run = atlas.scan()
    assert (run.moved, run.added, run.deleted) == (1, 1, 0)
    for rel in ("docs/m1.txt", "photos/m2.txt"):
        assert atlas.entry(rel).extract_sig is not None
        assert "hash" in features(atlas, rel)


def test_only_replaced_leftovers_need_no_confirmation(tree, make_atlas):
    # 沒有任何項目要等確認時，不能還標成 suspicious 要使用者核准 0 筆
    for i in range(10):
        write_file(tree / "docs" / f"more{i}.txt", f"more {i}")
    atlas = make_atlas(tree, delete_threshold=0.01)
    atlas.scan()
    os.rename(tree / "docs", tree / "papers")
    (tree / "papers" / "a.txt").unlink()
    os.rename(tree / "readme.txt", tree / "papers" / "a.txt")
    run = atlas.scan()
    assert (run.status, run.pending_deletions, run.notes) == ("succeeded", 0, None)
    assert_paths_follow_parents(atlas)


def test_sqlite_finds_children_and_subtrees_by_index(tree, make_atlas):
    # 沒用到索引時，每筆搬移都會掃過整張 entries，索引越大越慢（兩萬筆時慢六倍）
    atlas = make_atlas(tree)
    if atlas.engine.dialect.name != "sqlite":
        pytest.skip("檢查 SQLite 的查詢計畫")
    with atlas.sf() as s:
        queries = [
            select(Entry.id).where(Entry.target_id == 1, Entry.parent_id.in_([1, 2])),
            select(Entry.id).where(Entry.target_id == 1, Entry.rel_path.in_(["docs", "photos"])),
            update(Entry.__table__).where(Entry.__table__.c.parent_id == 1).values(parent_id=2),
            delete(Entry.__table__).where(Entry.__table__.c.parent_id == 1),
        ]
        for q in queries:
            sql = str(q.compile(atlas.engine, compile_kwargs={"literal_binds": True}))
            plan = [r[3] for r in s.connection().exec_driver_sql("EXPLAIN QUERY PLAN " + sql)]
            assert "parent_id=?" in plan[0] or "rel_path=?" in plan[0], (sql, plan)


# ---- 資料夾搬走，裡面的檔案同時被刪，刪除還在等人工確認 -------------------


def move_docs_and_lose_a_file(tree, make_atlas):
    """docs 搬成 papers，其中 a.txt 被刪；門檻很低，所以刪除要等人工確認。"""
    atlas = make_atlas(tree, delete_threshold=0.01)
    atlas.scan()
    file_id = atlas.entry("docs/a.txt").id
    os.rename(tree / "docs", tree / "papers")
    (tree / "papers" / "a.txt").unlink()
    run = atlas.scan()
    assert (run.status, run.pending_deletions) == ("suspicious", 1)
    return atlas, run, file_id


def assert_paths_follow_parents(atlas) -> None:
    with atlas.sf() as s:
        rows = {e.id: e for e in s.scalars(select(Entry))}
    for e in rows.values():
        if e.parent_id is not None:
            parent = rows[e.parent_id].rel_path
            assert e.rel_path == (f"{parent}/{e.name}" if parent else e.name)
            assert e.depth == e.rel_path.count("/") + 1


def test_pending_deletion_follows_its_moved_folder(tree, make_atlas):
    atlas, run, file_id = move_docs_and_lose_a_file(tree, make_atlas)
    assert_paths_follow_parents(atlas)
    assert atlas.entry("papers/a.txt").id == file_id
    (h,) = [h for h in history(atlas, run.id) if h.entry_id == file_id]
    assert (h.change_type, h.old_rel_path, h.new_rel_path) == ("moved", "docs/a.txt", "papers/a.txt")
    with atlas.sf() as s:
        assert pending_paths(s, run.id) == ["papers/a.txt"]  # 人工確認時看到的是真正會刪的項目
        assert approve_run(s, run.id) == 1
    assert atlas.entry("papers/a.txt") is None and atlas.entry("papers/b.md") is not None


def test_file_returning_to_its_old_path_does_not_break_scanning(tree, make_atlas):
    # 待刪列若還佔著舊路徑，新增同路徑的檔案會撞到唯一限制，之後每次掃描都失敗
    atlas, _, _ = move_docs_and_lose_a_file(tree, make_atlas)
    write_file(tree / "docs" / "a.txt", "a different file")
    assert atlas.scan().status == "suspicious"
    assert atlas.entry("docs/a.txt") is not None
    assert_paths_follow_parents(atlas)


def test_moved_folder_with_a_pending_deletion_can_itself_be_removed(tree, make_atlas):
    # 待刪列的路徑不在資料夾底下時，刪資料夾會漏掉它而違反外鍵
    atlas, run, _ = move_docs_and_lose_a_file(tree, make_atlas)
    with atlas.sf() as s:
        reject_run(s, run.id)
    shutil.rmtree(tree / "papers")
    run = atlas.scan()
    with atlas.sf() as s:
        approve_run(s, run.id)
    assert not [p for p in atlas.paths() if p.startswith(("docs", "papers"))]


def test_index_already_stuck_in_this_state_recovers_on_the_next_scan(tree, make_atlas):
    atlas, _, file_id = move_docs_and_lose_a_file(tree, make_atlas)
    with atlas.sf() as s:  # 舊版程式留下的狀態
        s.execute(update(Entry).where(Entry.id == file_id).values(rel_path="docs/a.txt"))
        s.commit()
    write_file(tree / "docs" / "a.txt", "a different file")
    assert atlas.scan().status == "suspicious"
    assert_paths_follow_parents(atlas)


def test_pending_deletion_gives_way_when_its_new_path_is_taken(tree, make_atlas):
    # 另一個檔案已經佔了「資料夾的新位置＋同檔名」：舊列無處可去，比照同路徑被換掉的項目直接移除
    for i in range(10):  # 夠多檔案一起搬，才會判定成整個資料夾搬移
        write_file(tree / "docs" / f"more{i}.txt", f"more {i}")
    atlas = make_atlas(tree, delete_threshold=0.01)
    atlas.scan()
    old_id, readme_id = atlas.entry("docs/a.txt").id, atlas.entry("readme.txt").id
    os.rename(tree / "docs", tree / "papers")
    (tree / "papers" / "a.txt").unlink()
    os.rename(tree / "readme.txt", tree / "papers" / "a.txt")
    (tree / "photos" / "p1.jpg").unlink()
    run = atlas.scan()
    assert run.status == "suspicious"
    assert atlas.entry("papers/a.txt").id == readme_id
    assert [h.change_type for h in history(atlas, run.id) if h.entry_id == old_id] == ["deleted"]
    with atlas.sf() as s:
        assert pending_paths(s, run.id) == ["photos/p1.jpg"]
    assert_paths_follow_parents(atlas)


# ---- 搬移預配對：搬過去的檔案不再重讀 -----------------------------------------


def text_of(atlas, rel: str) -> str | None:
    from fileatlas.store.models import EntryText

    with atlas.sf() as s:
        t = s.get(EntryText, atlas.entry(rel).id)
        return t.text if t else None


def test_moved_files_are_not_reread_and_keep_features_and_text(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree, content_index=True)
    atlas.scan()
    before = atlas.entry("docs/a.txt")
    feats = {k: f.data for k, f in features(atlas, "docs/a.txt").items()}
    (tree / "archive").mkdir()
    shutil.move(str(tree / "docs"), str(tree / "archive" / "docs"))
    os.rename(tree / "readme.txt", tree / "README-renamed.txt")
    jobs = count_jobs(monkeypatch)
    run = atlas.scan()
    assert jobs == []  # 4 個被搬移的檔案一個都沒重讀
    assert (run.moved, run.deleted) == (6, 0)  # docs、deep 兩個資料夾 + 4 個檔案
    after = atlas.entry("archive/docs/a.txt")
    assert after.id == before.id and (after.hash_xx, after.mime, after.extract_sig) == (
        before.hash_xx, before.mime, before.extract_sig)
    assert {k: f.data for k, f in features(atlas, "archive/docs/a.txt").items()} == feats
    assert text_of(atlas, "archive/docs/a.txt") == "hello"
    moved = {h.new_rel_path: h for h in history(atlas, run.id) if h.change_type == "moved"}
    assert moved["README-renamed.txt"].move_method == "inode"
    assert moved["README-renamed.txt"].new_hash == atlas.entry("README-renamed.txt").hash_xx
    assert not [h for h in history(atlas, run.id) if h.change_type == "modified"]


def test_moved_files_without_a_device_number_are_still_recognised(tree, make_atlas, monkeypatch):
    """有些檔案系統不提供裝置編號（記成 NULL）：一樣不必重讀。"""
    from fileatlas.platform import fs

    real = fs._to_entry
    monkeypatch.setattr(fs, "_to_entry", lambda *a: dataclasses.replace(real(*a), device=None))
    atlas = make_atlas(tree)
    atlas.scan()
    assert atlas.entry("readme.txt").device is None
    os.rename(tree / "readme.txt", tree / "docs" / "readme.txt")
    jobs = count_jobs(monkeypatch)
    assert atlas.scan().moved == 1 and jobs == []


def test_hard_link_reuses_content_and_keeps_both_entries(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    os.link(tree / "docs" / "a.txt", tree / "a-link.txt")
    jobs = count_jobs(monkeypatch)
    run = atlas.scan()
    assert jobs == [] and (run.added, run.moved) == (1, 0)
    assert atlas.entry("a-link.txt").hash_xx == atlas.entry("docs/a.txt").hash_xx
    assert set(features(atlas, "a-link.txt")) == {"mime", "hash", "text"}
    (h,) = [h for h in history(atlas, run.id) if h.change_type == "added"]
    assert h.new_hash == atlas.entry("a-link.txt").hash_xx


def test_reextracts_when_reuse_is_not_safe(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    os.rename(tree / "docs" / "a.txt", tree / "docs" / "a.md")  # 副檔名改變：mime 等可能不同
    write_file(tree / "photos" / "p1.jpg", "jpg1-changed")  # 先修改再搬移：大小與 mtime 都不同
    os.rename(tree / "photos" / "p1.jpg", tree / "p1.jpg")
    jobs = count_jobs(monkeypatch)
    run = atlas.scan()
    assert sorted(jobs) == ["docs/a.md", "p1.jpg"]
    assert run.moved == 1  # a.md 仍認得出是搬移；p1.jpg 內容已變，照既有規則記成刪除 + 新增


def test_looking_for_moved_files_does_not_read_the_whole_index(tree, make_atlas):
    """每個有新檔案的資料夾都查一次：讀過整個 target 的話，檔案越多，首次掃描就越慢。"""
    atlas = make_atlas(tree)
    if atlas.engine.dialect.name != "sqlite":
        pytest.skip("資料少時 PostgreSQL 一律循序讀取")
    seen = []
    event.listen(atlas.engine, "before_cursor_execute", lambda c, cur, sql, params, *a: seen.append((sql, params)))
    atlas.scan()
    lookups = [(sql, p) for sql, p in seen if "entries.extract_sig = ?" in sql and "entries.inode IN" in sql]
    assert lookups
    with atlas.engine.connect() as c:
        for sql, p in lookups:
            plan = str(c.exec_driver_sql(f"EXPLAIN QUERY PLAN {sql}", p).all())
            assert "ix_entries_target_inode (target_id=? AND device=? AND inode=?)" in plan


def test_full_scan_and_unstable_inodes_do_not_reuse(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    os.rename(tree / "readme.txt", tree / "readme2.txt")
    jobs = count_jobs(monkeypatch)
    atlas.scan(full=True)
    assert "readme2.txt" in jobs
    atlas.reconfigure(inode_stable=False)
    os.rename(tree / "readme2.txt", tree / "readme3.txt")
    jobs.clear()
    atlas.scan()
    assert jobs == ["readme3.txt"]
