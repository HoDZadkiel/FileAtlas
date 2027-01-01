"""只列清單的掃描、補讀內容、錯過排程時的補掃（D63）。"""

from __future__ import annotations

import os
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update

from fileatlas.platform.activity import Activity
from fileatlas.services.errors import BadRequest, Forbidden
from fileatlas.store.models import (
    CONTENT_PENDING,
    Entry,
    EntryHistory,
    EntryTag,
    EntryText,
    Feature,
    Plan,
    ScanRun,
    pending_content,
    utcnow,
)
from fileatlas.surveyor import content, runner
from fileatlas.surveyor.content import MAX_WAIT, ContentReader
from fileatlas.surveyor.queue import enqueue
from fileatlas.surveyor.runner import ScanRunner
from fileatlas.worker import SETTLE, WOKE_AFTER, Worker
from tests.conftest import OLD_NS, write_file
from tests.integration.test_index_warning import age
from tests.integration.test_service import call, env  # noqa: F401 — env 是 fixture

LATER_NS = OLD_NS + 10**12


def state(idle):
    return Activity(lambda: idle)


def list_scan(atlas, trigger="agent") -> ScanRun:
    run_id = ScanRunner(atlas.sf, atlas.settings, state(True)).run("t", trigger=trigger, mode="list")
    with atlas.sf() as s:
        return s.get(ScanRun, run_id)


def read(atlas, idle=True, **kw):
    return ContentReader(atlas.sf, atlas.settings, state(idle)).run(**kw)


def pending(atlas) -> set[str]:
    with atlas.sf() as s:
        return set(s.scalars(select(Entry.rel_path).where(Entry.extract_sig == CONTENT_PENDING)))


@pytest.fixture
def no_reading(monkeypatch):
    def fail(job, *a):
        pytest.fail(f"不該開啟檔案：{job.os_path}")
    monkeypatch.setattr(runner, "run_job", fail)


# ---- 只列清單 -------------------------------------------------------------


def test_list_scan_updates_the_listing_without_opening_files(tree, make_atlas, no_reading):
    atlas = make_atlas(tree)
    run = list_scan(atlas)
    assert (run.status, run.mode) == ("succeeded", "list")
    assert atlas.entry("docs/a.txt").size == 5 and atlas.entry("docs").subtree_files == 3
    assert atlas.entry("docs/a.txt").hash_xx is None
    # 敏感檔本來就不讀，不算待讀
    assert pending(atlas) == {"docs/a.txt", "docs/b.md", "docs/deep/c.txt", "photos/p1.jpg", "photos/p2.jpg", "readme.txt"}


def test_changed_file_loses_its_old_content(tree, make_atlas):
    atlas = make_atlas(tree, content_index=True)
    atlas.scan()
    old = atlas.entry("docs/a.txt")
    write_file(tree / "docs" / "a.txt", "changed!", LATER_NS)
    (tree / "docs" / "b.md").unlink()
    run = list_scan(atlas)
    assert (run.modified, run.deleted) == (1, 1) and pending(atlas) == {"docs/a.txt"}
    with atlas.sf() as s:
        e = s.get(Entry, old.id)
        assert (e.size, e.hash_xx) == (8, None)
        assert s.scalar(select(EntryText).where(EntryText.entry_id == old.id)) is None
        assert s.scalar(select(Feature).where(Feature.entry_id == old.id)) is None
        h = s.scalar(select(EntryHistory).where(EntryHistory.change_type == "modified"))
        assert (h.old_hash, h.new_hash) == (old.hash_xx, None)
    assert read(atlas) == (1, False) and pending(atlas) == set()
    e = atlas.entry("docs/a.txt")
    assert e.hash_xx and e.hash_xx != old.hash_xx
    with atlas.sf() as s:  # 之後補讀的 hash 補回同一次變更
        assert s.scalar(select(EntryHistory.new_hash).where(EntryHistory.change_type == "modified")) == e.hash_xx
        assert s.scalar(select(EntryText.text).where(EntryText.entry_id == e.id)) == "changed!"


def test_unchanged_files_keep_their_content(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    before = {p: atlas.entry(p).hash_xx for p in atlas.paths()}
    list_scan(atlas)
    assert {p: atlas.entry(p).hash_xx for p in atlas.paths()} == before and pending(atlas) == set()


def test_an_ordinary_scan_reads_what_the_list_scan_left(tree, make_atlas):
    atlas = make_atlas(tree)
    list_scan(atlas)
    run = atlas.scan()
    assert (run.added, run.modified) == (0, 0) and pending(atlas) == set()
    with atlas.sf() as s:
        assert s.scalar(select(EntryHistory.new_hash).where(EntryHistory.new_rel_path == "docs/a.txt")) \
            == atlas.entry("docs/a.txt").hash_xx


def test_file_that_turned_sensitive_is_never_read(tree, make_atlas):
    atlas = make_atlas(tree)
    list_scan(atlas)
    atlas.reconfigure(sensitive=["readme.txt"])
    list_scan(atlas)
    assert "readme.txt" not in pending(atlas)


# ---- 搬移 -----------------------------------------------------------------


@pytest.mark.parametrize("stable", [True, False])
def test_moves_are_still_recognised(tree, make_atlas, monkeypatch, stable):
    """inode 可靠時不必開檔；不可靠時只讀大小相同的候選，不會把搬移記成刪除與新增。"""
    atlas = make_atlas(tree, inode_stable=stable)
    atlas.scan()
    old = atlas.entry("docs/a.txt")
    os.makedirs(tree / "new")
    os.rename(tree / "docs" / "a.txt", tree / "new" / "renamed.txt")
    write_file(tree / "new" / "other.bin", "另一個大小不同的檔案")
    opened = []
    real = runner.run_job
    monkeypatch.setattr(runner, "run_job", lambda job, *a: opened.append(job.meta.name) or real(job, *a))
    run = list_scan(atlas)
    assert (run.moved, run.deleted) == (1, 0)
    e = atlas.entry("new/renamed.txt")
    assert (e.id, e.hash_xx) == (old.id, old.hash_xx)
    assert opened == ([] if stable else ["renamed.txt"]) and pending(atlas) == {"new/other.bin"}


def test_too_much_to_read_falls_back_to_delete_and_add(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree, inode_stable=False)
    atlas.scan()
    monkeypatch.setattr(runner, "MOVE_READ_BYTES", 4)
    monkeypatch.setattr(runner, "run_job", lambda job, *a: pytest.fail("超過上限不該讀"))
    os.rename(tree / "docs" / "a.txt", tree / "photos" / "a.txt")  # 5 bytes
    run = list_scan(atlas)
    assert (run.moved, run.deleted, run.added) == (0, 1, 1) and pending(atlas) == {"photos/a.txt"}


def test_unread_files_count_against_a_folder_move(tree, make_atlas):
    """新資料夾裡只有一個檔案是搬來的、其他都是新檔案：不能當成整個資料夾搬移。"""
    atlas = make_atlas(tree)
    write_file(tree / "src" / "one.txt", "moved")
    write_file(tree / "src" / "stay.txt", "stay here")
    atlas.scan()
    src = atlas.entry("src").id
    os.makedirs(tree / "mixed")
    os.rename(tree / "src" / "one.txt", tree / "mixed" / "one.txt")
    (tree / "src" / "stay.txt").unlink()
    (tree / "src").rmdir()
    for i in range(4):
        write_file(tree / "mixed" / f"new{i}.txt", f"brand new {i}")
    list_scan(atlas)
    assert atlas.entry("mixed").id != src


# ---- 補讀 -----------------------------------------------------------------


def test_nothing_is_read_while_someone_is_using_the_computer(tree, make_atlas, no_reading):
    atlas = make_atlas(tree)
    list_scan(atlas)
    assert read(atlas, idle=False) == (0, False) and len(pending(atlas)) == 6


def test_waiting_longer_than_a_day_is_read_anyway(tree, make_atlas):
    atlas = make_atlas(tree)
    list_scan(atlas)
    assert read(atlas, idle=False, now=utcnow() + MAX_WAIT - timedelta(minutes=1)) == (0, False)
    assert read(atlas, idle=False, now=utcnow() + MAX_WAIT + timedelta(minutes=1)) == (6, False)


@pytest.mark.parametrize(("idle", "slow"), [(True, False), (None, True)])
def test_speed_depends_on_whether_the_computer_is_idle(tree, make_atlas, monkeypatch, idle, slow):
    atlas = make_atlas(tree)
    list_scan(atlas)
    rates = []
    from fileatlas.extractors import reader
    monkeypatch.setattr(reader.Throttle, "consume", lambda self, n: rates.append(self._rate))
    assert read(atlas, idle=idle)[0] == 6
    assert (set(rates) == {reader.BUSY_BYTES_PER_S}) if slow else rates == []


def test_reading_gives_way_and_continues_where_it_stopped(tree, make_atlas):
    atlas = make_atlas(tree)
    list_scan(atlas)
    atlas.settings.extract_batch = 2
    r = ContentReader(atlas.sf, atlas.settings, state(True))
    assert r.run(interrupted=lambda: True) == (2, True) and len(pending(atlas)) == 4
    # 重新啟動後從資料庫接著讀
    assert read(atlas) == (4, False) and pending(atlas) == set()


@pytest.mark.parametrize("blocker", ["scan", "plan"])
def test_reading_waits_for_scans_and_plans(tree, make_atlas, no_reading, blocker):
    atlas = make_atlas(tree)
    list_scan(atlas)
    with atlas.sf() as s:
        s.add(ScanRun(target_id=1, trigger="manual", status="running", started_at=utcnow()) if blocker == "scan"
              else Plan(target_id=1, title="x", status="executing", mode_at_submit="organize", rename_at_submit=True,
                   remove_at_submit="none", display_at_submit="clear", heartbeat_at=utcnow()))
        s.commit()
    assert read(atlas) == (0, False)


def test_file_changed_after_listing_is_not_stored(tree, make_atlas):
    """內容和索引記的大小、時間對不上：不留，下次掃描更新那一筆時再讀。"""
    atlas = make_atlas(tree)
    list_scan(atlas)
    write_file(tree / "docs" / "a.txt", "完全不同的內容", LATER_NS)
    (tree / "docs" / "b.md").unlink()
    read(atlas)
    assert pending(atlas) == set()  # 不會每次 tick 都重試
    a, b = atlas.entry("docs/a.txt"), atlas.entry("docs/b.md")
    assert a.hash_xx is None and a.needs_recheck and b.hash_xx is None
    atlas.scan()
    assert atlas.entry("docs/a.txt").hash_xx and atlas.entry("docs/b.md") is None


def test_row_changed_while_reading_is_left_alone(tree, make_atlas, monkeypatch):
    """讀檔期間，別的行程掃描到新的大小：舊內容的結果不能寫進去。"""
    atlas = make_atlas(tree)
    list_scan(atlas)
    real = runner.run_job

    def slow(job, *a):
        res = real(job, *a)
        if job.meta.name == "a.txt":
            with atlas.sf() as s:
                s.execute(update(Entry).where(Entry.rel_path == "docs/a.txt").values(size=999))
                s.commit()
        return res

    monkeypatch.setattr(runner, "run_job", slow)
    atlas.settings.extract_workers = 1
    ContentReader(atlas.sf, atlas.settings, state(True)).run(interrupted=lambda: True)
    assert pending(atlas) == {"docs/a.txt"} and atlas.entry("docs/a.txt").hash_xx is None


def test_missing_drive_keeps_files_waiting(tree, make_atlas, no_reading):
    atlas = make_atlas(tree)
    list_scan(atlas)
    os.rename(tree, tree.with_name("unplugged"))
    clock = [0.0]
    r = ContentReader(atlas.sf, atlas.settings, state(True), clock=lambda: clock[0])
    assert r.run() == (0, False) and len(pending(atlas)) == 6
    os.rename(tree.with_name("unplugged"), tree)
    assert r.run() == (0, False)  # 還沒到重試的時間
    clock[0] = content.RETRY_AFTER
    with pytest.raises(pytest.fail.Exception):  # 會再試（no_reading 讓讀檔失敗）
        r.run()


@pytest.mark.parametrize("change", [{"sensitive": ["docs/**"]}, {"exclude": ["docs"]}])
def test_rules_changed_after_listing_are_respected(tree, make_atlas, monkeypatch, change):
    """列清單之後才設成敏感或排除，還沒重新掃描：補讀也不能打開這些檔案。"""
    atlas = make_atlas(tree)
    list_scan(atlas)
    atlas.reconfigure(**change)
    opened, real = [], runner.run_job
    monkeypatch.setattr(runner, "run_job", lambda job, *a: opened.append(job.meta.rel_path) or real(job, *a))
    read(atlas)
    assert sorted(opened) == ["photos/p1.jpg", "photos/p2.jpg", "readme.txt"] and pending(atlas) == set()
    assert atlas.entry("docs/a.txt").hash_xx is None and atlas.entry("readme.txt").hash_xx


def test_link_retargeted_to_a_sensitive_file_is_not_read(tree, make_atlas):
    atlas = make_atlas(tree, follow_symlinks=True)
    write_file(tree / ".env", "TOKEN=1")
    try:
        os.symlink(tree / "readme.txt", tree / "link.txt")
    except OSError:
        pytest.skip("這個環境不能建立符號連結")
    list_scan(atlas)
    (tree / "link.txt").unlink()
    os.symlink(tree / ".env", tree / "link.txt")
    read(atlas)
    assert atlas.entry("link.txt").hash_xx is None


def test_replaced_root_folder_is_not_read(tree, make_atlas, no_reading, monkeypatch):
    atlas = make_atlas(tree)
    list_scan(atlas)
    monkeypatch.setattr(content, "root_moved", lambda row: True)
    assert read(atlas) == (0, False) and len(pending(atlas)) == 6


def test_file_moved_to_the_cloud_after_listing_is_not_downloaded(tree, make_atlas, no_reading, monkeypatch):
    atlas = make_atlas(tree)
    list_scan(atlas)
    monkeypatch.setattr(content, "is_placeholder", lambda st: True)
    read(atlas)
    assert pending(atlas) == set()


def test_looking_for_unread_files_does_not_read_the_whole_index(tree, make_atlas):
    """每次查詢與 worker 每次輪詢都會問一次。"""
    atlas = make_atlas(tree)
    with atlas.sf() as s:
        if s.get_bind().dialect.name != "sqlite":
            pytest.skip("資料少時 PostgreSQL 一律循序讀取")
        sql = str(select(Entry.id).where(pending_content(1)).limit(1).compile(
            s.get_bind(), compile_kwargs={"literal_binds": True}))
        assert "ix_entries_pending" in str(s.execute(text(f"EXPLAIN QUERY PLAN {sql}")).all())


def test_recheck_is_left_for_a_scan_that_reads_content(tree, make_atlas):
    """剛寫入的檔案要複查內容：只列清單的掃描沒有讀，不能把複查的標記清掉。"""
    atlas = make_atlas(tree)
    atlas.scan()
    with atlas.sf() as s:
        s.execute(update(Entry).where(Entry.rel_path == "docs/a.txt").values(needs_recheck=True))
        s.commit()
    (tree / "docs" / "a.txt").write_bytes(b"HELLO")  # 大小與時間都沒變
    os.utime(tree / "docs" / "a.txt", ns=(OLD_NS, OLD_NS))
    old = atlas.entry("docs/a.txt")
    list_scan(atlas)
    e = atlas.entry("docs/a.txt")
    assert e.needs_recheck and e.hash_xx == old.hash_xx and pending(atlas) == set()
    atlas.scan()
    assert atlas.entry("docs/a.txt").hash_xx != old.hash_xx


def test_tags_follow_the_detected_type(tree, make_atlas):
    atlas = make_atlas(tree, tag_rules=[{"tag": "圖", "mime": ["image/png"]}])
    (tree / "photos" / "real").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
    os.utime(tree / "photos" / "real", ns=(OLD_NS, OLD_NS))
    list_scan(atlas)
    read(atlas)
    with atlas.sf() as s:
        assert s.scalars(select(EntryTag.entry_id).where(EntryTag.tag == "圖")).all() == [atlas.entry("photos/real").id]


@pytest.mark.skipif(os.name == "nt" or os.uname().sysname == "Darwin", reason="檔案系統會改寫名稱")
def test_names_are_restored_when_opening_files(tree, make_atlas):
    atlas = make_atlas(tree)
    write_file(tree / "cafe\u0301" / "re\u0301sume\u0301.txt", "nfd")  # 磁碟上是 NFD，索引存 NFC
    list_scan(atlas)
    read(atlas)
    assert atlas.entry("caf\u00e9/r\u00e9sum\u00e9.txt").hash_xx


# ---- 觸發與排隊 ------------------------------------------------------------


def test_agent_chooses_the_mode(env):
    atlas, svc, key = env
    k = key("s", scan=True)
    r = call(svc, "trigger_scan", k, target="t")
    assert (r["mode"], r["already_pending"]) == ("list", False)
    up = call(svc, "trigger_scan", k, target="t", mode="incremental")
    assert (up["run_id"], up["mode"], up["already_pending"]) == (r["run_id"], "incremental", True)  # 還沒開始：直接升級
    assert call(svc, "trigger_scan", k, target="t", mode="list")["mode"] == "incremental"  # 較完整的涵蓋較輕的
    full = call(svc, "trigger_scan", k, target="t", full=True)  # 舊寫法
    assert (full["run_id"], full["mode"]) == (r["run_id"], "full") and "policy" in full
    for bad in ({"mode": "everything"}, {"mode": "list", "full": True}):
        with pytest.raises(BadRequest):
            call(svc, "trigger_scan", k, target="t", **bad)
    for mode in ("list", "incremental", "full"):
        with pytest.raises(Forbidden):
            call(svc, "trigger_scan", key(f"no-{mode}"), target="t", mode=mode)


@pytest.mark.parametrize(("running", "wanted", "covered"), [
    ("list", "list", True), ("list", "incremental", False),
    ("incremental", "list", True), ("incremental", "incremental", True), ("full", "incremental", True),
])
def test_running_scan_covers_only_equal_or_lighter_requests(env, running, wanted, covered):
    atlas, _, _ = env
    with atlas.sf() as s:
        first = enqueue(s, 1, "agent", mode=running).run
        first.status = "running"
        first.started_at = first.heartbeat_at = utcnow()
        s.commit()
        got = enqueue(s, 1, "agent", mode=wanted)
        assert (got.run.id == first.id) is covered and got.run.mode == (running if covered else wanted)


def test_user_request_takes_over_a_background_one(env):
    atlas, _, _ = env
    with atlas.sf() as s:
        enqueue(s, 1, "agent", mode="list")
        run = enqueue(s, 1, "manual").run  # 使用者按「立即掃描」：不再限速
        assert (run.trigger, run.mode) == ("manual", "incremental")
        run = enqueue(s, 1, "agent", mode="incremental").run
        assert run.trigger == "manual"


def test_deferred_full_scan_does_not_swallow_the_content_of_a_queued_list_scan(env):
    from tests.integration.test_worker import NIGHT, NOON

    atlas, _, _ = env
    atlas.reconfigure(full_policy={"window": "01:00-06:00", "min_interval_hours": 24})
    w = Worker(atlas.sf, atlas.settings)
    from datetime import UTC
    w.tz = UTC
    with atlas.sf() as s:
        full = enqueue(s, 1, "cron", full=True).run.id
    w.apply_full_policy(NOON)
    atlas.scan(full=True)
    with atlas.sf() as s:
        enqueue(s, 1, "agent", mode="list")
    w.apply_full_policy(NIGHT)
    with atlas.sf() as s:  # 距上次全量太近：改做增量，不能因為有一筆只列清單的在排隊就略過
        assert (s.get(ScanRun, full).status, s.get(ScanRun, full).mode) == ("queued", "incremental")


@pytest.mark.parametrize(("trigger", "limited"), [("agent", True), ("catchup", True), ("manual", False), ("cron", False)])
def test_only_background_scans_are_slowed_down(tree, make_atlas, monkeypatch, trigger, limited):
    from fileatlas.extractors import reader
    atlas = make_atlas(tree)
    rates = []
    monkeypatch.setattr(reader.Throttle, "consume", lambda self, n: rates.append(self._rate))
    ScanRunner(atlas.sf, atlas.settings, state(False)).run("t", trigger=trigger)
    assert bool(rates) is limited


# ---- 補掃 -----------------------------------------------------------------


@pytest.fixture
def missed(tree, make_atlas):
    """上次掃描是三天前的 worker，已在常駐模式執行。時間由測試給定。"""
    atlas = make_atlas(tree)
    atlas.scan()
    age(atlas, days=3)
    w = Worker(atlas.sf, atlas.settings)
    w.background = True
    w.activity._probe = lambda: True
    return atlas, w


def runs(atlas):
    with atlas.sf() as s:
        return [(r.trigger, r.mode, r.status) for r in s.scalars(select(ScanRun).order_by(ScanRun.id).offset(1))]


def pass_time(w, start, minutes):
    """服務持續執行：每分鐘一次 tick。"""
    for i in range(minutes + 1):
        w.tick(now=start + timedelta(minutes=i))


def test_missed_schedule_is_caught_up_once_with_a_list_scan(missed, tree):
    atlas, w = missed
    write_file(tree / "new.txt", "while you were away")
    now = utcnow()
    pass_time(w, now, 9)
    assert runs(atlas) == []  # 剛開機先不動
    pass_time(w, now + timedelta(minutes=10), 0)
    assert runs(atlas) == [("catchup", "list", "succeeded")] and "new.txt" in atlas.paths()
    assert pending(atlas) == set()  # 電腦閒置：接著就讀了內容
    pass_time(w, now + timedelta(minutes=11), 5)
    assert len(runs(atlas)) == 1


def test_waking_from_sleep_also_settles_first(missed):
    atlas, w = missed
    now = utcnow()
    w.tick(now=now - timedelta(hours=8))
    w.tick(now=now)  # 睡了八小時
    assert w._settled_at == now + SETTLE and WOKE_AFTER < timedelta(hours=8)
    pass_time(w, now, 10)
    assert len(runs(atlas)) == 1


def test_failed_catch_up_waits_for_the_next_schedule(missed, tree):
    atlas, w = missed
    os.rename(tree, tree.with_name("unplugged"))
    pass_time(w, utcnow(), 15)
    assert runs(atlas) == [("catchup", "list", "failed")]


def test_no_catch_up_when_nothing_was_missed_or_not_resident(tree, make_atlas):
    atlas = make_atlas(tree)
    w = Worker(atlas.sf, atlas.settings)
    w.background = True
    pass_time(w, utcnow(), 12)  # 從沒掃描過：第一次由使用者決定時間
    with atlas.sf() as s:
        assert s.scalar(select(ScanRun.id)) is None
    far = utcnow() + timedelta(days=180)
    atlas.reconfigure(cron=f"0 3 1 {far.month} *")
    atlas.scan()
    w = Worker(atlas.sf, atlas.settings)
    w.background = True
    age(atlas, days=3)
    pass_time(w, utcnow() + timedelta(hours=1), 12)  # 一年一次的排程，三天前掃過
    assert runs(atlas) == []
    atlas.reconfigure(cron="0 3 * * *")
    idle = Worker(atlas.sf, atlas.settings)  # 臨時模式
    pass_time(idle, utcnow(), 12)
    assert runs(atlas) == []


def test_only_the_resident_service_does_background_work(tree, make_atlas):
    atlas = make_atlas(tree)
    for cron in (True, False):
        w = Worker(atlas.sf, atlas.settings)
        sched = w.start(poll_seconds=3600, cron=cron)
        try:
            assert w.background is cron
        finally:
            w.stop(sched)
