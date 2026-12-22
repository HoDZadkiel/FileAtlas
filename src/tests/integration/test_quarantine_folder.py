"""清除隔離區的資料夾：移入之後才放進去或改過的檔案，不是使用者當初移除的東西，不能一起刪掉。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from fileatlas.executor import fsops, quarantine
from fileatlas.executor.runner import OpFailed
from fileatlas.store.models import Plan, QuarantineItem
from tests.conftest import write_file
from tests.integration.test_executor import ws  # noqa: F401 — fixture
from tests.integration.test_executor_safety import cli  # noqa: F401 — fixture


@pytest.fixture
def removed(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    write_file(root / "inbox" / "node_modules" / "x.js", "不在索引中，但會跟著資料夾移入")
    pid = plan([{"op": "remove", "source": "inbox"}])
    assert ex.execute(pid) == "succeeded"
    return atlas, root / ".fileatlasdelete" / str(pid) / "inbox"


def purge(atlas) -> None:
    with atlas.sf() as s:
        quarantine.purge(s, atlas.settings, s.scalar(select(QuarantineItem)))


def test_untouched_folder_is_purged(removed):
    atlas, q = removed
    assert (q / "node_modules" / "x.js").exists()
    purge(atlas)
    assert not q.exists()


@pytest.mark.parametrize("change", [
    lambda q: write_file(q / "sub" / "new.txt", "別人放進來的"),
    lambda q: write_file(q / "a.txt", "edited later"),
    lambda q: (q / "sub" / "c.txt").unlink(),
    lambda q: (q / "new-dir").mkdir(),
])
def test_folder_changed_in_quarantine_is_not_purged(removed, change):
    atlas, q = removed
    change(q)
    with pytest.raises(OpFailed, match="內容與移入時不同"):
        purge(atlas)
    assert (q / "b.txt").exists()


def test_files_the_os_drops_into_folders_do_not_block_purge(removed):
    """在檔案總管或 Finder 打開看一眼就會產生的檔案，不能讓資料夾再也清不掉。"""
    atlas, q = removed
    write_file(q / "Thumbs.db", "x")
    write_file(q / "sub" / ".DS_Store", "x")
    write_file(q / "@eaDir" / "a.txt" / "thumb.jpg", "x")
    purge(atlas)
    assert not q.exists()


def test_purge_that_failed_halfway_can_be_retried(removed, monkeypatch):
    atlas, q = removed
    real = fsops.purge_path

    def half(path, root):
        (q / "a.txt").unlink()
        raise PermissionError("檔案被鎖住")

    monkeypatch.setattr(fsops, "purge_path", half)
    with pytest.raises(PermissionError):
        purge(atlas)
    monkeypatch.setattr(fsops, "purge_path", real)
    purge(atlas)
    assert not q.exists()


def test_items_from_older_versions_can_be_purged_but_the_screen_says_they_are_not_compared(cli):  # noqa: F811
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "remove", "source": "inbox/sub"}], approve=False)
    with atlas.sf() as s:
        s.get(Plan, pid).status = "approved"
        s.commit()
    ex.execute(pid)
    with atlas.sf() as s:
        s.scalar(select(QuarantineItem)).hash = None
        s.commit()
    r = run("quarantine", "purge", "1", input="1\n")
    assert r.exit_code == 0 and "無法比對" in r.output
