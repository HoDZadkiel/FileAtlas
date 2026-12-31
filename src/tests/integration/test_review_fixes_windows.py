"""程式碼審查的修正中與 Windows 檔案系統有關的部分：用真實的唯讀檔、junction 與 NTFS 的改名確認，不模擬。"""

from __future__ import annotations

import os
import stat
import subprocess
import sys

import pytest

from fileatlas.executor import fsops, quarantine
from fileatlas.executor import runner as runner_mod
from fileatlas.executor.export import export_script
from fileatlas.executor.runner import OpFailed
from tests.conftest import link_dir, write_file
from tests.integration.test_executor import op_states, ws  # noqa: F401 — ws 是 fixture
from tests.integration.test_executor_m15 import pws  # noqa: F401 — fixture
from tests.integration.test_executor_safety import crash_at, make_stale, run_until_crash
from tests.integration.test_review_fixes_executor import item_of, purge
from tests.integration.test_security_exec import error_of
from tests.integration.test_security_export import suggest  # noqa: F401 — fixture

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 的唯讀屬性、junction 與檔名大小寫")


@pytest.fixture
def outside(tmp_path):
    write_file(tmp_path / "outside" / "important.txt", "不能刪")
    yield tmp_path / "outside"
    assert (tmp_path / "outside" / "important.txt").read_text(encoding="utf-8") == "不能刪"


# ---- 唯讀 -----------------------------------------------------------------------


@pytest.mark.parametrize("source", ["inbox/a.txt", "inbox/sub"])
def test_read_only_items_can_be_purged(ws, source):  # noqa: F811
    atlas, root, plan, ex = ws
    for p in (root / "inbox" / "a.txt", root / "inbox" / "sub" / "c.txt", root / "inbox" / "sub"):
        p.chmod(stat.S_IREAD)
    atlas.scan()
    assert ex.execute(plan([{"op": "remove", "source": source}])) == "succeeded"
    item = item_of(atlas)
    assert purge(atlas, item.id) is True
    assert not os.path.lexists(root / item.quarantine_rel_path) and item_of(atlas).purged_at is not None


def test_read_only_folder_can_be_removed_permanently(pws):  # noqa: F811
    atlas, root, propose, approve, ex = pws
    (root / "inbox" / "sub" / "c.txt").chmod(stat.S_IREAD)
    atlas.scan()
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 2")
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
    assert not os.path.lexists(root / "inbox" / "sub")


def test_file_in_use_is_kept_and_reported(ws):  # noqa: F811
    """「清掉唯讀再試一次」不能把使用中的檔案當成已刪除。"""
    atlas, root, plan, ex = ws
    ex.execute(plan([{"op": "remove", "source": "inbox/a.txt"}]))
    item = item_of(atlas)
    q = root / item.quarantine_rel_path
    with open(q, "rb"), pytest.raises(OSError):
        purge(atlas, item.id)
    assert q.exists() and item_of(atlas).purged_at is None
    assert purge(atlas, item.id) is True


# ---- junction --------------------------------------------------------------------


def test_quarantined_junction_is_purged_without_touching_its_target(ws, outside):  # noqa: F811
    atlas, root, plan, ex = ws
    link_dir(root / "inbox" / "j", outside)
    atlas.scan()
    assert ex.execute(plan([{"op": "remove", "source": "inbox/j"}])) == "succeeded"
    item = item_of(atlas)
    assert item.kind == "symlink" and os.path.isjunction(root / item.quarantine_rel_path)
    assert purge(atlas, item.id) is True and not os.path.lexists(root / item.quarantine_rel_path)


def test_quarantined_junction_can_be_restored(ws, outside):  # noqa: F811
    atlas, root, plan, ex = ws
    link_dir(root / "inbox" / "j", outside)
    atlas.scan()
    ex.execute(plan([{"op": "remove", "source": "inbox/j"}]))
    quarantine.restore(atlas.sf, atlas.settings, item_of(atlas).id)
    assert os.path.isjunction(root / "inbox" / "j") and (root / "inbox" / "j" / "important.txt").exists()


def test_folder_put_in_place_of_a_quarantined_junction_is_not_purged(ws, outside):  # noqa: F811
    atlas, root, plan, ex = ws
    link_dir(root / "inbox" / "j", outside)
    atlas.scan()
    ex.execute(plan([{"op": "remove", "source": "inbox/j"}]))
    item = item_of(atlas)
    q = root / item.quarantine_rel_path
    os.rmdir(q)  # 只移除 junction 本身
    write_file(q / "new.txt", "別的檔案")
    with pytest.raises(OpFailed, match="類型"):
        purge(atlas, item.id)
    assert (q / "new.txt").exists()


def _run_ps1(atlas, pid, tmp_path):
    script = tmp_path / "plan.ps1"
    with atlas.sf() as s:
        script.write_bytes(export_script(s, pid, "ps1"))
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                          capture_output=True, check=False)


def test_ps1_script_moves_the_junction_itself(suggest, tmp_path, outside):  # noqa: F811
    atlas, root, plan = suggest
    for n in ("j1", "j2", "j3"):
        link_dir(root / "inbox" / n, outside)
    pid = plan([{"op": "move", "source": "inbox/j1", "dest_dir": "out"},
                {"op": "rename", "source": "inbox/j2", "name": "J2"},
                {"op": "remove", "source": "inbox/j3"},
                {"op": "move", "source": "inbox/a.txt", "dest_dir": "out"}])
    r = _run_ps1(atlas, pid, tmp_path)
    assert r.returncode == 0, (r.stdout, r.stderr)
    for p in (root / "out" / "j1", root / "inbox" / "J2", root / ".fileatlasdelete" / str(pid) / "inbox" / "j3"):
        assert os.path.isjunction(p) and (p / "important.txt").exists()
    assert sorted(os.listdir(root / "inbox")) == ["J2"] and (root / "out" / "a.txt").exists()


@pytest.mark.parametrize("was", ["dir", "junction"])
def test_ps1_script_stops_when_a_junction_and_a_folder_were_swapped(suggest, tmp_path, outside, was):  # noqa: F811
    atlas, root, plan = suggest
    p = root / "inbox" / "x"
    p.mkdir() if was == "dir" else link_dir(p, outside)
    pid = plan([{"op": "move", "source": "inbox/x", "dest_dir": "out"}])
    os.rmdir(p)
    link_dir(p, outside) if was == "dir" else p.mkdir()
    assert _run_ps1(atlas, pid, tmp_path).returncode != 0
    assert os.path.lexists(p) and not os.path.lexists(root / "out" / "x")


# ---- 只改大小寫的改名在中間中斷 ----------------------------------------------------


@pytest.mark.parametrize(("source", "name"), [("keep.txt", "KEEP.txt"), ("inbox", "Inbox")])
@pytest.mark.parametrize(("renames", "status"), [(0, "failed"), (1, "failed"), (2, "done")])
def test_case_only_rename_interrupted_on_ntfs(ws, monkeypatch, source, name, renames, status):  # noqa: F811, PLR0913
    """兩段式改名：還沒開始、停在暫存名稱、已完成但還沒記錄，都要依磁碟上實際的名稱判斷。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": source, "name": name}])
    if renames == 2:
        crash_at(monkeypatch, runner_mod, "record_op")
    else:
        crash_at(monkeypatch, fsops, "_rename", after_calls=renames)
    run_until_crash(ex, pid)
    monkeypatch.undo()
    if renames == 1:
        assert name + ".fa-tmp" in os.listdir(root)
    make_stale(atlas, pid)
    ex.recover()
    assert op_states(atlas, pid) == [("rename", status)]
    want = name if status == "done" else source
    assert [n for n in os.listdir(root) if n.lower().startswith(source.lower())] == [want]
    assert atlas.entry(want) is not None
    if status == "done":
        assert ex.undo(pid) == "undone" and source in os.listdir(root)
