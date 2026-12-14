"""M15a 的 Executor 變更：安全移除改到 .fileatlasdelete（D41）。"""

from __future__ import annotations

from sqlalchemy import select

from fileatlas.executor import quarantine
from fileatlas.store.models import QuarantineItem
from tests.integration.test_executor_m12 import ws  # noqa: F401 — ws 是 fixture


def test_safe_remove_goes_to_fileatlasdelete_keeping_the_layout(ws):
    atlas, root, plan, configure = ws
    ex = configure()
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    assert ex.execute(pid) == "succeeded"
    assert (root / ".fileatlasdelete" / str(pid) / "inbox" / "a.txt").exists()
    atlas.scan()
    assert not any(p.startswith(".fileatlasdelete") for p in atlas.paths())


def test_items_in_the_old_quarantine_dir_stay_restorable_after_upgrade(ws):
    atlas, root, plan, configure = ws
    ex = configure(quarantine_dir=".fileatlas-quarantine")  # 升級前的預設位置
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    assert ex.execute(pid) == "succeeded"
    configure()  # 升級後：預設改為 .fileatlasdelete
    atlas.scan()
    # 舊目錄不會被當成新檔案掃回索引
    assert not any(p.startswith(".fileatlas-quarantine") for p in atlas.paths())
    with atlas.sf() as s:
        item_id = s.scalar(select(QuarantineItem.id))
    quarantine.restore(atlas.sf, atlas.settings, item_id)
    assert (root / "inbox" / "a.txt").exists() and atlas.entry("inbox/a.txt") is not None
