"""掃描期間其他人仍能查詢與寫入；中途中斷後索引一致、下次接續；樣式的各種寫法與連結都不能繞過排除規則。"""

from __future__ import annotations

import errno
import logging
import os
import shutil
import tracemalloc
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from fileatlas.app.targets import TargetsFile
from fileatlas.config import Settings, TargetConfig, clean_pattern
from fileatlas.extractors import pipeline
from fileatlas.platform import fs
from fileatlas.store.db import create_db_engine, session_factory
from fileatlas.store.models import Entry, EntryHistory, Feature, ScanError, ScanPendingDeletion, ScanRun, ScanTarget
from fileatlas.store.targets import sync_targets
from fileatlas.surveyor import runner as runner_mod
from fileatlas.surveyor.moves import Rec, match_moves
from fileatlas.surveyor.rules import Rules
from fileatlas.surveyor.runner import ScanRunner
from fileatlas.worker import Worker
from tests.conftest import link_dir, write_file
from tests.integration.test_review_fixes import _can_write

NFC, NFD = "caf\u00e9", "cafe\u0301"


def history(atlas) -> list[tuple]:
    with atlas.sf() as s:
        return sorted((tuple(r) for r in s.execute(select(
            EntryHistory.change_type, EntryHistory.old_rel_path, EntryHistory.new_rel_path, EntryHistory.old_hash,
            EntryHistory.new_hash, EntryHistory.via_parent_move))), key=str)


# ---- 寫入鎖 ---------------------------------------------------------------


def test_big_folder_is_written_in_parts_with_pauses(tmp_path, make_atlas, monkeypatch):
    # 一個資料夾裡有幾十萬個檔案時，寫到一半也要讓查詢寫得進 audit_log
    root = tmp_path / "root"
    for i in range(10):
        write_file(root / "big" / f"{i}.txt", str(i))
    atlas = make_atlas(root)
    if not atlas.db_url.startswith("sqlite"):
        pytest.skip("只有 SQLite 是整個資料庫一把寫入鎖")
    monkeypatch.setattr(runner_mod, "WRITE_CHUNK", 2)
    monkeypatch.setattr(runner_mod, "MAX_LOCK_SECONDS", -1)
    seen: list[tuple[bool, int]] = []

    def paused(_seconds):
        with atlas.sf() as s:
            seen.append((_can_write(atlas.db_url), s.scalar(select(func.count()).select_from(Entry))))

    monkeypatch.setattr(runner_mod.time, "sleep", paused)
    assert atlas.scan().status == "succeeded"
    assert all(free for free, _ in seen)
    assert {4, 6, 8, 10, 12} <= {n for _, n in seen}, "同一個資料夾分成好幾段提交"


def test_moves_and_deletions_are_applied_in_parts_with_pauses(tmp_path, make_atlas, monkeypatch):
    # 有人一次改名或刪掉大量檔案後，掃描收尾時查詢也要能寫 audit_log
    root = tmp_path / "root"
    for i in range(10):
        write_file(root / "old" / f"{i}.txt", f"move {i}")
        write_file(root / "gone" / f"{i}.txt", f"gone {i}")
    atlas = make_atlas(root, delete_threshold=1.0)
    if not atlas.db_url.startswith("sqlite"):
        pytest.skip("只有 SQLite 是整個資料庫一把寫入鎖")
    atlas.scan()
    (root / "old").rename(root / "new")
    shutil.rmtree(root / "gone")
    for name in ("WRITE_CHUNK", "DELETE_CHUNK"):
        monkeypatch.setattr(runner_mod, name, 4)
    monkeypatch.setattr(runner_mod, "MAX_LOCK_SECONDS", -1)
    left: list[int] = []

    def paused(_seconds):
        assert _can_write(atlas.db_url)
        left.append(len([p for p in atlas.paths() if p.startswith(("old/", "gone/"))]))

    monkeypatch.setattr(runner_mod.time, "sleep", paused)
    run = atlas.scan()
    assert (run.moved, run.deleted, run.added) == (11, 11, 0)
    assert {16, 12, 8, 4, 0} <= set(left), "一次只套用一小段"


# ---- 中斷後接續 -----------------------------------------------------------


@pytest.fixture
def reorganized(tmp_path, monkeypatch):
    """掃描過一次、之後整理過的資料夾。回傳的函式每次都從同一份資料庫開始（資料夾只讀，可以重複使用）。"""
    root = tmp_path / "root"
    write_file(root / "keep.txt", "keep")
    for i in range(3):
        write_file(root / "old" / "sub" / f"{i}.txt", f"sub {i}")
        write_file(root / "old" / f"{i}.txt", f"old {i}")
        write_file(root / "gone" / "deep" / f"{i}.txt", f"gone {i}")
    write_file(root / "old" / "sub" / "removed.txt", "not moved")
    write_file(root / "swap" / "a.txt", "swap")
    write_file(root / "change.txt", "before")
    base = tmp_path / "base.db"
    first = _open(base, root, create=True)
    first.scan()
    first.engine.dispose()

    (root / "new").mkdir()
    shutil.move(root / "old", root / "new" / "home")
    (root / "new" / "home" / "sub" / "removed.txt").unlink()
    write_file(root / "new" / "home" / "extra.txt", "brand new file")  # 大小和刪掉的不同：inode 可能馬上被重用
    shutil.rmtree(root / "gone")
    shutil.rmtree(root / "swap")
    write_file(root / "swap", "now a file")
    write_file(root / "change.txt", "after!!", mtime_ns=1_700_000_000 * 10**9)
    os.link(root / "keep.txt", root / "hardlink.txt")
    for name in ("WRITE_CHUNK", "DELETE_CHUNK"):
        monkeypatch.setattr(runner_mod, name, 2)
    monkeypatch.setattr(runner_mod, "MAX_LOCK_SECONDS", -1)
    monkeypatch.setattr(runner_mod, "LOCK_PAUSE", 0)
    opened = []

    def start(n: int, **kw):
        shutil.copy(base, tmp_path / f"{n}.db")
        opened.append(_open(tmp_path / f"{n}.db", root, delete_threshold=1.0, **kw))
        return opened[-1]

    yield start
    for a in opened:
        a.engine.dispose()


def _open(db: Path, root: Path, create: bool = False, **kw):
    from tests.conftest import Atlas

    url = f"sqlite:///{db.as_posix()}"
    if create:
        return Atlas(url, root, **kw)
    a = Atlas.__new__(Atlas)
    a.root, a.db_url, a.engine = root, url, create_db_engine(url)
    a.sf = session_factory(a.engine)
    a.reconfigure(**kw)
    return a


def _state(atlas) -> dict[str, tuple]:
    with atlas.sf() as s:
        with_features = set(s.scalars(select(Feature.entry_id)))
        return {e.rel_path: (e.first_seen_run_id == 1, e.id if e.first_seen_run_id == 1 else None, e.hash_xx,
                             e.extract_sig, e.id in with_features, e.subtree_files, e.needs_recheck)
                for e in s.scalars(select(Entry))}


def _strays(atlas) -> list[str]:
    parent = aliased(Entry)
    with atlas.sf() as s:
        return [p for p, name, above in s.execute(select(Entry.rel_path, Entry.name, parent.rel_path)
                                                  .join(parent, Entry.parent_id == parent.id))
                if p != (f"{above}/{name}" if above else name)]


@pytest.mark.parametrize("inode_stable", [True, False])
def test_scan_killed_at_any_commit_is_continued_by_the_next_one(reorganized, monkeypatch, inode_stable):
    # 分批提交後，任何一次提交之後都可能中斷：搬移仍要認得出來，每個變更在歷史中剛好一筆
    whole = reorganized(0, inode_stable=inode_stable)
    assert whole.scan().status == "succeeded"
    expected, changes = _state(whole), history(whole)
    assert {("moved", "old", "new/home"), ("moved", "old/sub", "new/home/sub")} <= {h[:3] for h in changes}
    real = runner_mod._Scan._commit
    for n in range(1, 500):
        atlas, left = reorganized(n, inode_stable=inode_stable), [n]

        def dying(self):
            real(self)
            left[0] -= 1
            if left[0] == 0:
                raise KeyboardInterrupt

        with monkeypatch.context() as m:
            m.setattr(runner_mod._Scan, "_commit", dying)
            try:
                atlas.scan()
                break  # 沒有那麼多次提交
            except KeyboardInterrupt:
                pass
        assert _strays(atlas) == [], n
        assert atlas.scan().status == "succeeded", n
        assert _state(atlas) == expected, n
        assert history(atlas) == changes, n
    assert n > 20


def test_plan_moved_entry_keeps_its_id_after_an_interrupted_scan(tree, make_atlas, monkeypatch):
    # 還原 Plan 要靠項目的 id：中斷的掃描新增、之後被 Plan 動過的項目不能併入別的項目
    atlas = make_atlas(tree, inode_stable=False, delete_threshold=1.0)
    atlas.scan()
    shutil.move(tree / "docs" / "a.txt", tree / "photos" / "a.txt")

    def killed(self, total):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(runner_mod._Scan, "_finalize", killed)
        with pytest.raises(KeyboardInterrupt):
            atlas.scan()
    entry_id = atlas.entry("photos/a.txt").id
    with atlas.sf() as s:
        s.add(EntryHistory(entry_id=entry_id, target_id=1, plan_id=7, change_type="moved", kind="file"))
        s.commit()
    run = atlas.scan()
    assert atlas.entry("photos/a.txt").id == entry_id and (run.moved, run.deleted) == (0, 1)


# ---- 搬移比對的記憶體 --------------------------------------------------------


def test_folder_votes_do_not_grow_with_depth():
    # 每條新的資料夾鏈都從每條舊的鏈各拿一個檔案：票數只能和檔案數有關，不能再乘上層數
    chains, depth = 40, 60
    ids = iter(range(10**6))

    def chain(top: str) -> list[Rec]:
        path, out = top, []
        for i in range(depth):
            path = path if i == 0 else f"{path}/a"
            out.append(Rec(next(ids), path, path.rpartition("/")[2], "dir", 0, 0, None, None, None))
        return out

    def files(top: str, names) -> list[Rec]:
        base = top + "/a" * (depth - 1)
        return [Rec(next(ids), f"{base}/{f}", f, "file", 1, 0, f, None, None) for f in names]

    old, new = [], []
    for i in range(chains):
        old += chain(f"o{i}") + files(f"o{i}", [f"{i}-{j}" for j in range(chains)])
        new += chain(f"n{i}") + files(f"n{i}", [f"{j}-{i}" for j in range(chains)])
    tracemalloc.start()
    matches = match_moves(old, new, use_inode=False)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert len(matches) == chains**2 and peak < 8 * 2**20


# ---- 讀取時間的上限 ----------------------------------------------------------


def _two_folders(atlas, tmp_path, **kw) -> Worker:
    other = write_file(tmp_path / "other" / "x.txt", "x").parent
    first = atlas.settings.target("t").model_copy(update=kw)
    atlas.settings = Settings(database_url=atlas.db_url, targets=[first, TargetConfig(name="other", root=other)])
    atlas.settings.extract_workers = atlas.settings.extract_batch = 1
    with atlas.sf() as s:
        sync_targets(s, atlas.settings)
    return Worker(atlas.sf, atlas.settings)


def _runs(atlas, name: str) -> list[ScanRun]:
    with atlas.sf() as s:
        return list(s.scalars(select(ScanRun).join(ScanTarget).where(ScanTarget.name == name).order_by(ScanRun.id)))


@pytest.fixture
def short_budget(monkeypatch):
    """每次掃描讀完第一個檔案就超過時間，之後每個檔案都會看一次有沒有別人在等。"""
    monkeypatch.setattr(runner_mod, "READ_BUDGET_SECONDS", 0.05)
    monkeypatch.setattr(runner_mod, "YIELD_CHECK_SECONDS", 0)
    real, read = runner_mod.run_job, []

    def slow(job, *args):
        read.append(job.meta.rel_path)
        runner_mod.time.sleep(0.06)
        return real(job, *args)

    monkeypatch.setattr(runner_mod, "run_job", slow)
    return read


def test_long_reading_gives_way_to_others_and_is_continued(tree, tmp_path, make_atlas, short_budget):
    atlas = make_atlas(tree)
    w = _two_folders(atlas, tmp_path)
    w.enqueue_scan("t")
    w.enqueue_scan("other")
    w.tick()
    first, waiting = _runs(atlas, "t")
    assert (first.status, waiting.status, first.added) == ("succeeded", "queued", 10) and "未讀" in first.notes
    assert _runs(atlas, "other")[0].status == "succeeded"
    unread = [p for p in ("docs/a.txt", "docs/b.md", "docs/deep/c.txt", "photos/p1.jpg", "photos/p2.jpg", "readme.txt")
              if atlas.entry(p).hash_xx is None]
    assert unread and all(atlas.entry(p).extract_sig is None for p in unread), "沒讀的不能看起來像讀過"
    w.tick()  # 沒有別人在等：一次讀完
    assert all(atlas.entry(p).hash_xx for p in unread)
    assert [r.status for r in _runs(atlas, "t")] == ["succeeded", "succeeded"]
    assert sorted(short_budget) == sorted({*short_budget}), "已經讀過的不重讀"


def test_reading_is_not_cut_short_when_nobody_waits(tree, tmp_path, make_atlas, short_budget):
    atlas = make_atlas(tree)
    w = _two_folders(atlas, tmp_path)
    w.enqueue_scan("t")
    w.tick()
    [run] = _runs(atlas, "t")
    assert run.notes is None and atlas.entry("photos/p2.jpg").hash_xx


def test_changed_and_moved_files_left_unread_are_settled_later(tree, tmp_path, make_atlas, short_budget):
    # 沒有 inode 的網路磁碟只能靠內容認出搬移：還沒讀到之前不能先當成刪除
    atlas = make_atlas(tree, inode_stable=False)
    atlas.scan()
    ids = {p: atlas.entry(p).id for p in ("docs", "docs/a.txt", "docs/deep", "docs/deep/c.txt")}
    short_budget.clear()
    shutil.move(tree / "docs", tree / "papers")
    write_file(tree / "photos" / "p1.jpg", "changed", mtime_ns=1_700_000_000 * 10**9)
    write_file(tree / "readme.txt", "changed", mtime_ns=1_700_000_000 * 10**9)
    w = _two_folders(atlas, tmp_path)
    for _ in range(12):
        w.enqueue_scan("t")
        w.enqueue_scan("other")
        w.tick()
        for p in ("photos/p1.jpg", "readme.txt"):
            e = atlas.entry(p)
            assert e.extract_sig is None or p in short_budget, "舊的 hash 不能配上新的大小與時間"
        if "未讀" not in (_runs(atlas, "t")[-2].notes or ""):
            break
    w.tick()
    assert {p: atlas.entry(p.replace("docs", "papers")).id for p in ids} == ids
    assert not [p for p in atlas.paths() if p.startswith("docs")]
    kinds = [h for h in history(atlas) if h[0] in ("deleted", "moved")]
    assert len(kinds) == 5 and all(h[0] == "moved" for h in kinds)
    assert {r.status for r in _runs(atlas, "t")} == {"succeeded"}
    with atlas.sf() as s:
        assert s.scalar(select(func.count()).select_from(ScanPendingDeletion)) == 0


def test_interrupted_full_scan_goes_on_with_the_rest(tree, tmp_path, make_atlas, short_budget):
    # 全量掃描讓出之後，接著的增量要把剩下的重讀完，否則排在後面的檔案永遠不會被確認
    atlas = make_atlas(tree)
    atlas.scan()
    before = atlas.entry("photos/p2.jpg").hash_xx
    short_budget.clear()
    w = _two_folders(atlas, tmp_path)
    w.enqueue_scan("t", full=True)
    w.enqueue_scan("other")
    w.tick()
    left = {p for p in atlas.paths() if atlas.entry(p).needs_recheck}
    assert left and atlas.entry("photos/p2.jpg").hash_xx == before, "內容沒變過的保留原本的結果"
    w.tick()
    assert set(short_budget) >= left and len(short_budget) == 7  # 六個檔案，加上另一個資料夾的一個
    assert not [p for p in atlas.paths() if atlas.entry(p).needs_recheck]
    assert not [h for h in history(atlas) if h[0] != "added"]


# ---- 單一檔案的錯誤 ----------------------------------------------------------


def test_file_that_disappears_from_the_server_while_read_only_affects_itself(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    real, count = os.fstat, []

    def stale(fd):
        count.append(fd)
        if len(count) == 2:
            raise OSError(errno.ESTALE if hasattr(errno, "ESTALE") else errno.EIO, "stale file handle")
        return real(fd)

    class FakeOs:
        def __getattr__(self, name):
            return stale if name == "fstat" else getattr(os, name)

    monkeypatch.setattr(pipeline, "os", FakeOs())
    atlas.settings.extract_workers = 1
    assert atlas.scan().status == "succeeded" and len(count) == 6
    assert len([p for p in atlas.paths() if atlas.entry(p).needs_recheck]) == 1, "下次再確認"


def test_unexpected_error_while_reading_is_recorded_for_that_file(tree, make_atlas, monkeypatch):
    real = runner_mod.run_job

    def broken(job, *args):
        if job.meta.name == "a.txt":
            raise RuntimeError("SECRET-TEXT")
        return real(job, *args)

    monkeypatch.setattr(runner_mod, "run_job", broken)
    atlas = make_atlas(tree)
    run = atlas.scan()
    assert run.status == "succeeded" and atlas.entry("docs/b.md").hash_xx and atlas.entry("docs/a.txt").hash_xx is None
    with atlas.sf() as s:
        [msg] = s.scalars(select(ScanError.message).where(ScanError.rel_path == "docs/a.txt"))
    assert "RuntimeError" in msg and "SECRET" not in msg


# ---- 排除的項目 -------------------------------------------------------------


def test_unreadable_excluded_items_are_counted_without_their_names(tree, make_atlas, monkeypatch):
    # 掃描錯誤會回傳給 agent：使用者排除的名稱不能從這裡看到
    for name in ("layoffs.private", "secret", "open.txt"):
        write_file(tree / "docs" / name)
    atlas = make_atlas(tree, exclude=["*.private", "docs/secret"])
    real = runner_mod.list_dir

    def denied(path, *args):
        entries, errs = real(path, *args)
        bad = {"layoffs.private", "secret", "open.txt"}
        return ([e for e in entries if e.os_name not in bad],
                errs + [fs.EntryError(e.os_name, "permission", f"denied: {e.os_name}") for e in entries if e.os_name in bad])

    monkeypatch.setattr(runner_mod, "list_dir", denied)
    run = atlas.scan()
    with atlas.sf() as s:
        errs = [tuple(r) for r in s.execute(select(ScanError.rel_path, ScanError.message)
                                            .where(ScanError.run_id == run.id, ScanError.error_type == "permission"))]
    assert sorted(p for p, _ in errs) == ["docs", "docs/open.txt"]
    assert not [m for _, m in errs if "layoffs" in m or "secret" in m] and "2 個" in dict(errs)["docs"]


def test_links_into_excluded_folders_are_not_followed(tree, tmp_path, make_atlas):
    # 排除規則指名的是真正的位置：從連結的名稱看不出來
    write_file(tree / "private" / "2026" / "plan.txt", "p")
    write_file(tree / ".fileatlasdelete" / "3" / "old.txt", "o")
    write_file(tmp_path / "ext" / "fine.txt", "f")
    for name, to in (("whole", "private"), ("inner", "private/2026"), ("bin", ".fileatlasdelete/3")):
        link_dir(tree / "docs" / name, tree / to)
    link_dir(tree / "docs" / "ext", tmp_path / "ext")
    (tmp_path / "ext" / "back").mkdir()
    link_dir(tmp_path / "ext" / "back" / "again", tree / "private" / "2026")
    atlas = make_atlas(tree, follow_symlinks=True, exclude=["**/node_modules", "private"])
    run = atlas.scan()
    assert run.status == "succeeded"
    paths = atlas.paths()
    assert {"docs/a.txt", "docs/ext/fine.txt", "docs/ext/back"} <= paths
    assert not [p for p in paths if "plan.txt" in p or "old.txt" in p or p in ("docs/whole", "docs/inner", "docs/bin")]


def test_newly_excluded_folder_disappears_from_behind_a_link_too(tree, make_atlas):
    link_dir(tree / "zlink", tree / "docs" / "deep")
    atlas = make_atlas(tree, follow_symlinks=True, exclude=["docs/deep"], delete_threshold=1.0)
    atlas.scan()
    assert not [p for p in atlas.paths() if "c.txt" in p]


# ---- 樣式的寫法 -------------------------------------------------------------


@pytest.mark.parametrize("written", ["private/", "/private", "./private", "private\\", "\\private", f"{NFD}/", "a\\private",
                                     "/a/private/"])
def test_every_usual_spelling_of_a_folder_is_recognised(written):
    folder = NFC if NFD in written else ("a/private" if "a" in written.replace("private", "") else "private")
    for key in ("exclude", "sensitive"):
        t = TargetConfig(name="t", root=Path("."), **{key: [written]})
        v = Rules(t, True).evaluate(folder, "dir")
        assert v.excluded if key == "exclude" else v.sensitive, (key, written)


@pytest.mark.parametrize("pattern", ["*.key", ".env*", "**/.aws/credentials", "docs/**", "a//b", "\\[draft\\] *", "\\*x", "a\\\\b",
                                     "~$*", "#recycle", "[a-c]?.txt", "[\\]x]", "foo\\.txt", "\\#x", "", "/"])
def test_working_patterns_keep_their_meaning(pattern):
    assert clean_pattern(pattern) == pattern == clean_pattern(pattern, everywhere=False)


def test_rules_that_loosen_something_never_reach_further_than_written():
    # /notes.txt 只指最上層那一個；拿掉斜線會變成任何一層的 notes.txt，可被取代的檔案就變多了
    t = TargetConfig(name="t", root=Path("."), replaceable=[{"glob": ["/notes.txt", "/tmp/*.txt", "out\\*.log\\x"]}],
                     include=["/x.txt", "docs/*"])
    assert t.replaceable[0].glob == ["/notes.txt", "tmp/*.txt", "out/*.log/x"] and t.include == ["/x.txt", "docs/*"]


def test_normalized_config_survives_the_database_round_trip():
    t = TargetConfig(name="t", root=Path("."), exclude=[f"/{NFD}/", "a\\[1]\\b"], quarantine_dir=f"bin/{NFD}")
    again = TargetConfig.model_validate(t.model_dump(mode="json"))
    assert again == t and t.exclude == [NFC, "a/\\[1]/b"] and t.quarantine_dir == f"bin/{NFC}"


def test_saving_another_setting_keeps_the_written_patterns(tmp_path):
    # 設定檔由使用者維護：整理過的寫法只用在程式裡，沒動到的行不能被改寫
    path = tmp_path / "fileatlas.yaml"
    path.write_text(f"targets:\n  - name: work\n    root: {tmp_path.as_posix()}\n    exclude:\n"
                    "      - private/  # 主管\n      - 'a\\b'\n", encoding="utf-8")
    f = TargetsFile(path)
    new = f.edit(f.snapshot().digest, "work", {"exclude": ["private", "a/b", "tmp"]})
    text = path.read_text(encoding="utf-8")
    assert "- private/  # 主管\n" in text and "- 'a\\b'\n" in text and '- "tmp"\n' in text
    assert new.target("work").exclude == ["private", "a/b", "tmp"]
    f.edit(f.snapshot().digest, "work", {"exclude": ["a/b", "tmp"]})
    assert "private" not in path.read_text(encoding="utf-8")


def test_correcting_an_include_pattern_that_matched_nothing_is_saved(tmp_path):
    path = tmp_path / "fileatlas.yaml"
    path.write_text(f"targets:\n  - name: work\n    root: {tmp_path.as_posix()}\n    include:\n      - /x.txt\n      - docs/**\n",
                    encoding="utf-8")
    f = TargetsFile(path)
    assert f.edit(f.snapshot().digest, "work", {"include": ["docs/**", "x.txt"]}).target("work").include == ["docs/**", "x.txt"]


# ---- 掃描期間改設定 ----------------------------------------------------------


def test_tightened_config_reaches_queries_during_a_scan_without_changing_it(tree, tmp_path, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    config = tmp_path / "fileatlas.yaml"

    def save(extra: str) -> None:
        config.write_text(f"targets:\n  - name: t\n    root: {tree.as_posix()}\n    delete_threshold: 1.0\n{extra}", encoding="utf-8")

    def row() -> tuple:
        with atlas.sf() as s:
            return tuple(s.execute(select(ScanTarget.enabled, ScanTarget.min_display)).one())

    save("")
    w = Worker(atlas.sf, atlas.settings, config)
    seen = []
    real = runner_mod._Scan._process_dir

    def edited(self, d):
        if d.rel_path == "docs":
            self._release_lock()
            save("    enabled: false\n    min_display: masked\n    exclude: ['*.txt']\n")
            w.sync_config()  # 服務中由排程每 poll_seconds 執行一次
            seen.append(row())
        return real(self, d)

    monkeypatch.setattr(runner_mod._Scan, "_process_dir", edited)
    first, second = w.enqueue_scan("t"), None
    w.tick()
    assert seen == [(False, "masked")]
    assert _runs(atlas, "t")[0].status == "succeeded" and atlas.entry("docs/a.txt"), "進行中的掃描用開始時的規則"
    with atlas.sf() as s:
        s.add(ScanRun(target_id=1, trigger="manual", status="queued"))
        s.commit()
    w.tick()
    second = _runs(atlas, "t")[-1]
    assert second.id != first and second.status == "failed" and "停用" in second.notes


def test_target_disabled_while_an_earlier_scan_runs_is_not_scanned(tree, tmp_path, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    _two_folders(atlas, tmp_path)
    config = tmp_path / "fileatlas.yaml"

    def save(enabled: str) -> None:
        config.write_text(f"targets:\n  - name: t\n    root: {tree.as_posix()}\n  - name: other\n"
                          f"    root: {(tmp_path / 'other').as_posix()}\n    enabled: {enabled}\n", encoding="utf-8")

    save("true")
    w = Worker(atlas.sf, atlas.settings, config)
    w.enqueue_scan("t")
    w.enqueue_scan("other")
    real = w._scanner.run

    def run(name, **kw):
        save("false")
        return real(name, **kw)

    monkeypatch.setattr(w._scanner, "run", run)
    w.tick()
    assert (_runs(atlas, "t")[0].status, _runs(atlas, "other")[0].status) == ("succeeded", "failed")


def test_running_service_checks_the_config_on_its_own_schedule(tree, tmp_path, make_atlas):
    atlas = make_atlas(tree)
    config = tmp_path / "fileatlas.yaml"
    config.write_text(f"targets:\n  - name: t\n    root: {tree.as_posix()}\n", encoding="utf-8")
    w = Worker(atlas.sf, atlas.settings, config)
    sched = w.start(poll_seconds=3600, cron=False)
    try:
        assert sched.get_job("config").trigger.interval == timedelta(seconds=3600)
    finally:
        w.stop(sched)


# ---- 日誌 -----------------------------------------------------------------


def test_recovery_report_cannot_add_lines_to_the_log(tree, make_atlas, monkeypatch, caplog):
    # 報告含磁碟上的檔名；Linux 的檔名可以有換行與終端機控制碼
    atlas = make_atlas(tree)
    w = Worker(atlas.sf, atlas.settings)
    monkeypatch.setattr(w._executor, "recover", lambda: [("plan 1：a\n2026-01-01 INFO ok\x1b[2J.txt", None)])
    with caplog.at_level(logging.WARNING, "fileatlas.worker"):
        w.tick()
    [msg] = [r.getMessage() for r in caplog.records if "中斷復原" in r.getMessage()]
    assert "\n" not in msg and "\x1b" not in msg and "<U+000A>" in msg


def test_manual_scan_reads_everything(tree, make_atlas, monkeypatch):
    # 沒有 worker 可以接續：CLI 的掃描一次讀完
    monkeypatch.setattr(runner_mod, "READ_BUDGET_SECONDS", 0)
    atlas = make_atlas(tree)
    ScanRunner(atlas.sf, atlas.settings).run("t")
    assert atlas.entry("photos/p2.jpg").hash_xx


def test_index_does_not_count_as_matching_new_rules_while_deletions_are_postponed(tree, tmp_path, make_atlas, short_budget):
    """該排除的項目可能是搬走的檔案，要等內容讀完才刪除：在那之前查詢仍要逐筆比對規則。"""
    atlas = make_atlas(tree)
    atlas.scan()
    size = atlas.entry("docs/deep/c.txt").size

    def indexed() -> dict:
        with atlas.sf() as s:
            return s.scalar(select(ScanTarget).where(ScanTarget.name == "t")).config.get("indexed") or {}

    before = indexed()
    for i in range(4):  # 大小和消失的檔案相同，讀完之前不知道是不是它
        write_file(tree / f"new{i}.txt", str(i) * size)
    short_budget.clear()
    w = _two_folders(atlas, tmp_path, exclude=["deep"], delete_threshold=1)
    w.enqueue_scan("t")
    w.enqueue_scan("other")
    w.tick()
    assert "等內容讀完再判斷" in _runs(atlas, "t")[-2].notes and atlas.entry("docs/deep/c.txt") is not None
    assert indexed().get("rules") in (None, before["rules"])
    w.tick()
    assert atlas.entry("docs/deep/c.txt") is None and indexed()["rules"] != before["rules"]
