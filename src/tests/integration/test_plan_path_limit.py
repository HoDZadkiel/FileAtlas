"""POSIX 完整路徑上限：Executor 以完整路徑操作，超過 PATH_MAX 就失敗，所以提出 Plan 時就拒絕，
而不是讓核准後的 Plan 才在執行時失敗。上限以 monkeypatch 縮小，Windows 上也能驗證判斷邏輯。"""

from __future__ import annotations

import errno
import os
import shutil

import pytest

from fileatlas.config import QUARANTINE_DIR
from fileatlas.executor import runner as runner_mod
from fileatlas.services import plans
from fileatlas.services.errors import BadRequest
from tests.conftest import OLD_NS, write_file
from tests.integration.test_executor_m12 import plan_row, ws  # noqa: F401 — ws 是 fixture
from tests.integration.test_executor_m15 import pws  # noqa: F401 — pws 是 fixture


def limit(monkeypatch, root, rel_bytes: int) -> None:
    """讓「根目錄 + / + rel_bytes 位元組」是剛好還能操作的最長路徑。"""
    monkeypatch.setattr(plans, "PATH_MAX", len(os.fsencode(str(root))) + 1 + rel_bytes + 1)


def test_destination_beyond_the_limit_is_refused_at_proposal(ws, monkeypatch):
    _atlas, root, plan, _configure = ws
    limit(monkeypatch, root, len("inbox/a.txt"))
    with pytest.raises(BadRequest, match="完整路徑超過系統上限"):
        plan([{"op": "rename", "source": "inbox/a.txt", "name": "a-much-longer-name.txt"}])
    with pytest.raises(BadRequest, match="完整路徑超過系統上限"):
        plan([{"op": "mkdir", "dest_dir": "inbox", "name": "new-folder"}])
    plan([{"op": "rename", "source": "inbox/a.txt", "name": "b.txt"}])  # 同長度仍可以


def test_source_beyond_the_limit_is_refused_even_when_the_destination_is_short(ws, monkeypatch):
    _atlas, root, plan, _configure = ws
    limit(monkeypatch, root, len("inbox/a.txt"))
    with pytest.raises(BadRequest, match="完整路徑超過系統上限"):
        plan([{"op": "move", "source": "inbox/sub/c.txt", "dest_dir": ""}])  # 來源本身就開不起來


def test_remove_counts_the_longer_path_inside_the_quarantine(ws, monkeypatch):
    _atlas, root, plan, _configure = ws
    limit(monkeypatch, root, len("inbox/keep.txt"))
    plan([{"op": "move", "source": "keep.txt", "dest_dir": "inbox"}])  # 原地與搬移都在上限內
    with pytest.raises(BadRequest, match="移入隔離區後的完整路徑"):
        plan([{"op": "remove", "source": "inbox/a.txt"}])  # .fileatlasdelete/<plan id>/inbox/a.txt 超過


def test_permanent_folder_remove_needs_every_file_inside_to_be_reachable(pws, monkeypatch):
    atlas, root, propose, _approve, _ex = pws
    deep = "inbox/sub/" + "x" * 60 + ".txt"
    write_file(root / deep, "deep")
    os.utime(root / "inbox" / "sub", ns=(OLD_NS, OLD_NS))
    atlas.scan()
    q = f"{QUARANTINE_DIR}/{'9' * plans.PLAN_ID_RESERVE}/inbox/sub"
    limit(monkeypatch, root, len(q))  # 資料夾本身移入隔離區沒問題，但刪除前要逐檔比對 hash
    propose([{"op": "remove", "source": "inbox/sub"}], key="full")  # 安全移除不逐檔開啟，可以
    with pytest.raises(BadRequest, match=r"inbox/sub 的完整路徑超過系統上限"):
        propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])


def test_unreadable_item_in_the_mount_comparison_fails_the_plan_instead_of_leaving_it_executing(ws, tmp_path,
                                                                                                monkeypatch):
    atlas, root, plan, configure = ws
    copy = tmp_path / "copy"
    shutil.copytree(root, copy)
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])

    def too_long(*_a, **_kw):
        raise OSError(errno.ENAMETOOLONG, "File name too long")

    monkeypatch.setattr(runner_mod, "item_mismatch", too_long)
    assert configure(exec_root=copy, inode_stable=False).execute(pid) == "failed"
    status, notes = plan_row(atlas, pid)
    assert status == "failed" and "未執行" in notes and "too_long" in notes
    assert (copy / "inbox" / "a.txt").exists() and not (copy / "a.txt").exists()
