"""POSIX 完整路徑上限：Executor 以完整路徑操作，超過 PATH_MAX 就失敗，所以在核准之前就擋下，
而不是讓核准後的 Plan 才在執行時失敗。agent 只會知道相對路徑本身太長；剛好多長會超過取決於根目錄的長度，
只告訴使用者（D46）。上限以 monkeypatch 縮小，Windows 上也能驗證判斷邏輯。"""

from __future__ import annotations

import errno
import os
import shutil

import pytest

from fileatlas.config import QUARANTINE_DIR
from fileatlas.executor import runner as runner_mod
from fileatlas.services import plans
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import create_key
from fileatlas.services.errors import BadRequest
from fileatlas.services.masking import Masker
from fileatlas.services.plan_admin import PlanStateError
from tests.conftest import OLD_NS, write_file
from tests.integration.test_executor_m12 import plan_row, ws  # noqa: F401 — ws 是 fixture
from tests.integration.test_executor_m15 import pws  # noqa: F401 — pws 是 fixture


def limit(monkeypatch, root, rel_bytes: int) -> None:
    """讓「根目錄 + / + rel_bytes 位元組」是剛好還能操作的最長路徑。"""
    monkeypatch.setattr(plans, "PATH_MAX", len(os.fsencode(str(root))) + 1 + rel_bytes + 1)


def test_destination_beyond_the_limit_cannot_be_approved(ws, monkeypatch):
    _atlas, root, plan, _configure = ws
    limit(monkeypatch, root, len("inbox/a.txt"))
    with pytest.raises(PlanStateError, match="完整路徑超過系統上限"):
        plan([{"op": "rename", "source": "inbox/a.txt", "name": "a-much-longer-name.txt"}])
    with pytest.raises(PlanStateError, match="完整路徑超過系統上限"):
        plan([{"op": "mkdir", "dest_dir": "inbox", "name": "new-folder"}])
    plan([{"op": "rename", "source": "inbox/a.txt", "name": "b.txt"}])  # 同長度仍可以


def test_source_beyond_the_limit_is_refused_even_when_the_destination_is_short(ws, monkeypatch):
    _atlas, root, plan, _configure = ws
    limit(monkeypatch, root, len("inbox/a.txt"))
    with pytest.raises(PlanStateError, match="來源的完整路徑超過系統上限"):
        plan([{"op": "move", "source": "inbox/sub/c.txt", "dest_dir": ""}])  # 來源本身就開不起來


def test_agent_is_only_told_when_the_relative_path_itself_is_too_long(ws, monkeypatch):
    """回應不能隨根目錄的長度改變：逐一加長名稱、看從哪個長度開始不同，就能算出根目錄有多長。"""
    atlas, root, _plan, _configure = ws
    monkeypatch.setattr(plans, "PATH_MAX", 200)
    atlas.reconfigure(max_mode="full", auto_approve_organize=True)
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, key = create_key(s, "k", None, "full", "clear", False)

    def answers() -> list[str]:
        out = []
        for n in range(130, 220, 5):
            try:
                out.append(svc.invoke("propose_plan", key, "test", target="t", title="t",
                                      ops=[{"op": "mkdir", "name": "x" * n}])["status"])
            except BadRequest as exc:
                assert str(root) not in str(exc)
                out.append("refused")
        return out

    results = []
    for size in (10, 45):  # 都短於替根目錄預留的長度（200 的四分之一）
        monkeypatch.setattr(plans, "_root_bytes", lambda _cfg, size=size: size)
        results.append(answers())
    assert results[0] == results[1]
    # 短的照設定自動核准；接近上限的改由使用者核准；相對路徑本身超過的直接拒絕
    assert results[0] == ["approved"] * 4 + ["pending_approval"] * 10 + ["refused"] * 4


def test_remove_counts_the_longer_path_inside_the_quarantine(ws, monkeypatch):
    _atlas, root, plan, _configure = ws
    limit(monkeypatch, root, len("inbox/keep.txt"))
    plan([{"op": "move", "source": "keep.txt", "dest_dir": "inbox"}])  # 原地與搬移都在上限內
    with pytest.raises(PlanStateError, match="來源的完整路徑超過系統上限"):
        plan([{"op": "remove", "source": "inbox/a.txt"}])  # .fileatlasdelete/<plan id>/inbox/a.txt 超過


def test_permanent_folder_remove_needs_every_file_inside_to_be_reachable(pws, monkeypatch):
    atlas, root, propose, approve, _ex = pws
    deep = "inbox/sub/" + "x" * 60 + ".txt"
    write_file(root / deep, "deep")
    os.utime(root / "inbox" / "sub", ns=(OLD_NS, OLD_NS))
    atlas.scan()
    q = f"{QUARANTINE_DIR}/{'9' * plans.PLAN_ID_RESERVE}/inbox/sub"
    limit(monkeypatch, root, len(q))  # 資料夾本身移入隔離區沒問題，但刪除前要逐檔比對 hash
    approve(propose([{"op": "remove", "source": "inbox/sub"}], key="full")["plan_id"])  # 安全移除不逐檔開啟，可以
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    with pytest.raises(PlanStateError, match=r"來源的完整路徑超過系統上限：inbox/sub"):
        approve(pid, "DELETE 3")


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
