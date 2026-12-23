"""目錄白名單（M15a，D39）：白名單外的項目對該 key 完全不存在。"""

from __future__ import annotations

import json
import shutil

import pytest
from sqlalchemy import select

from fileatlas.services.errors import BadRequest, Forbidden, NotFound
from fileatlas.store.models import Entry, ScanTarget
from tests.integration.test_service import env  # noqa: F401 — env 是 fixture

HIDDEN = ["人事資料", "薪資", "併購", "acquisition", "2024.pdf", "員工名冊"]


def call(svc, tool, key, **params):
    return svc.invoke(tool, key, "test", **params)


def everything(svc, k, masked: bool = False) -> str:
    """把一把 key 能呼叫的所有查詢都跑一次，合成一個字串檢查有沒有洩漏。"""
    out = [
        call(svc, "list_targets", k),
        call(svc, "get_tree", k, target="t", depth=6),
        call(svc, "get_tree", k, target="t", depth=6, max_children=1),
        call(svc, "search_files", k, target="t", kind="any", limit=200),
        *([] if masked else [call(svc, "search_files", k, target="t", name_contains="acq")]),
        call(svc, "find_duplicates", k, target="t"),
        call(svc, "get_changes", k, target="t", since="2000-01-01T00:00:00Z", include_children=True),
        call(svc, "get_stats", k, target="t"),
        call(svc, "get_scan_status", k, target="t"),
    ]
    return json.dumps(out, ensure_ascii=False)


def test_items_outside_the_scope_do_not_exist(env):
    atlas, svc, key = env
    k = key("pub", scope={"t": ["public"]})
    dump = everything(svc, k)
    assert not [h for h in HIDDEN if h in dump]
    assert "readme.txt" in dump  # 白名單內照常可見

    t = call(svc, "list_targets", k)["items"][0]
    pub = atlas.entry("public")
    # 數量與大小只算白名單內：public 本身與底下 8 個檔案
    assert (t["files"], t["dirs"], t["size"]) == (8, 1, pub.subtree_size)
    # 重複檔的另一份在白名單外：對這把 key 不算重複
    assert call(svc, "find_duplicates", k, target="t")["total_groups"] == 0
    # 白名單外的 id 與路徑：和不存在一樣回 not_found，不是 forbidden
    secret = atlas.entry("人事資料/併購計畫書.docx")
    for kw in ({"id": secret.id}, {"path": "人事資料/併購計畫書.docx"}):
        with pytest.raises(NotFound):
            call(svc, "get_file_info", k, target="t", **kw)
    with pytest.raises(NotFound):
        call(svc, "get_tree", k, target="t", path="人事資料")


def test_folder_differing_only_in_case_is_outside_the_scope(env):
    # 區分大小寫的系統上 public 與 Public 是兩個資料夾；SQLite 的 LIKE 不分大小寫，不能只靠它判斷
    atlas, svc, key = env
    with atlas.sf() as s:  # Windows 建不出這兩個資料夾，直接改索引
        s.scalar(select(ScanTarget)).case_sensitive = True
        for e in s.scalars(select(Entry)):
            if e.rel_path.startswith("人事資料"):
                e.rel_path = e.rel_path.replace("人事資料", "Public", 1)
        s.commit()
    k = key("pub", scope={"t": ["public"]})
    dump = everything(svc, k)
    assert not [h for h in HIDDEN if h in dump]
    assert "readme.txt" in dump
    full = call(svc, "search_files", key("all"), target="t", path="public", kind="any", limit=200)
    assert {i["path"].split("/")[0] for i in full["items"]} == {"public"}  # 限定資料夾的搜尋也一樣


def test_parent_folders_are_only_for_navigation(env):
    atlas, svc, key = env
    k = key("pay", scope={"t": ["人事資料/薪資"]})
    tree = call(svc, "get_tree", k, target="t", depth=1, path="人事資料")["tree"]
    # 上層資料夾只列出通往白名單的子項，大小只算白名單內
    assert [c["name"] for c in tree["children"]] == ["薪資"]
    assert tree["size"] == atlas.entry("人事資料/薪資").subtree_size
    assert "併購計畫書" not in json.dumps(call(svc, "search_files", k, target="t", kind="any"), ensure_ascii=False)
    stats = call(svc, "get_stats", k, target="t", path="人事資料")
    assert {f["name"] for f in stats["largest"]} == {"2024.pdf", "notes-acquisition.txt"}


def test_plans_cannot_reach_outside_the_scope(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="full")
    k = key("pub", mode="full", scope={"t": ["public"]})

    def propose(ops):
        return call(svc, "propose_plan", k, target="t", title="t", ops=ops)

    assert propose([{"op": "mkdir", "dest_dir": "public", "name": "jpg"}])["status"] == "pending_approval"
    # 根目錄只供瀏覽：不能把檔案搬出白名單、也不能在根目錄建資料夾
    with pytest.raises(Forbidden, match="白名單"):
        propose([{"op": "move", "source": "public/readme.txt", "dest_dir": ""}])
    with pytest.raises(Forbidden, match="白名單"):
        propose([{"op": "mkdir", "dest_dir": "", "name": "x"}])
    with pytest.raises(Forbidden, match="白名單"):  # 搬動上層資料夾等於動到白名單外的內容
        propose([{"op": "rename", "source": "public", "name": "pub2"}])
    with pytest.raises(NotFound):
        propose([{"op": "remove", "source": "人事資料/薪資/2024.pdf"}])


def test_plan_errors_do_not_reveal_what_exists_outside_the_scope(env):
    """白名單外的資料夾或名稱存在與否，從 Plan 的錯誤訊息都看不出來（D39）。"""
    atlas, svc, key = env
    atlas.reconfigure(max_mode="full")
    k = key("pub", mode="full", scope={"t": ["public"]})

    def error(ops, name) -> tuple[type, str]:
        """錯誤類型與訊息；訊息中原樣帶回的輸入名稱換成 <name>，只比較其餘部分。"""
        with pytest.raises((Forbidden, NotFound, BadRequest)) as exc:
            call(svc, "propose_plan", k, target="t", title="t", ops=ops)
        return type(exc.value), str(exc.value).replace(name, "<name>")

    def move_to(dest):
        return error([{"op": "move", "source": "public/readme.txt", "dest_dir": dest}], dest.split("/")[0])

    def mkdir_at_root(name):
        return error([{"op": "mkdir", "dest_dir": "", "name": name}], name)

    # 既有的白名單外資料夾與不存在的資料夾，錯誤完全相同
    assert move_to("人事資料") == move_to("不存在")
    assert move_to("人事資料/薪資") == move_to("不存在/薪資")
    # 在根目錄（只供導覽）建立與白名單外既有名稱相同的資料夾，也看不出那個名稱存在
    assert mkdir_at_root("人事資料") == mkdir_at_root("不存在")


def test_moved_in_from_outside_does_not_reveal_the_old_location(env):
    atlas, svc, key = env
    shutil.move(atlas.root / "人事資料" / "薪資" / "2024.pdf", atlas.root / "public" / "2024.pdf")
    atlas.scan()
    k = key("pub", scope={"t": ["public"]})
    items = call(svc, "get_changes", k, target="t", since="2000-01-01T00:00:00Z")["items"]
    moved = [i for i in items if i["change"] == "moved"]
    assert moved and moved[0]["path"] == "public/2024.pdf" and moved[0]["old_path"] is None
    assert "人事資料" not in json.dumps(items, ensure_ascii=False)
    info = call(svc, "get_file_info", k, target="t", path="public/2024.pdf")["entry"]
    # 只列白名單內發生的變更：在外面時的「新增」也不算，「搬入」不附原本的位置
    assert [(h["change"], h["from"], h["to"]) for h in info["recent_changes"]] == [("moved", None, "public/2024.pdf")]
    full = call(svc, "get_file_info", key("all"), target="t", path="public/2024.pdf")["entry"]["recent_changes"]
    assert full[0]["from"] == "人事資料/薪資/2024.pdf"  # 沒有白名單的 key 照常看得到


@pytest.mark.parametrize("form", ["{}", "/{}", "{}/", "//{}", "{}\\"])
def test_lookup_errors_do_not_reveal_what_exists_outside_the_scope(env, form):
    """白名單外的路徑存在與否，錯誤訊息必須完全相同，不論路徑怎麼寫（D39）。"""
    atlas, svc, key = env
    k = key("pub", scope={"t": ["public"]})

    def error(tool, name) -> str:
        with pytest.raises(NotFound) as exc:
            call(svc, tool, k, target="t", path=form.format(name))
        return str(exc.value).replace(name, "<name>")

    for tool in ("get_file_info", "get_tree", "get_stats", "search_files", "find_duplicates"):
        assert error(tool, "人事資料") == error(tool, "不存在")


def test_masked_scoped_key_cannot_guess_the_name_of_its_own_folder(env):
    """上層資料夾只能瀏覽：在那裡新增資料夾一律拒絕，猜中白名單目錄的名稱也一樣。"""
    atlas, svc, key = env
    k = key("paym", display="masked", scope={"t": ["人事資料/薪資"]})
    hr = atlas.entry("人事資料")
    dest = svc._masker.name(hr.target_id, hr.id, hr.kind, hr.ext)
    errors = []
    for guess in ("薪資", "差旅"):
        with pytest.raises(Forbidden) as exc:
            call(svc, "propose_plan", k, target="t", title="x", ops=[{"op": "mkdir", "dest_dir": dest, "name": guess}])
        errors.append(str(exc.value))
    assert errors[0] == errors[1]


def test_masked_scoped_key_still_leaks_nothing(env):
    atlas, svc, key = env
    k = key("pubm", display="masked", scope={"t": ["public"]})
    dump = everything(svc, k, masked=True)
    assert not [h for h in HIDDEN if h in dump]
