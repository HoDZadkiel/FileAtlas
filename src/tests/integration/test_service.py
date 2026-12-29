"""AtlasService：驗證、權限、遮罩、分頁、audit。"""

from __future__ import annotations

import json
import os
import shutil
import zipfile

import pytest
from pypdf import PdfWriter
from sqlalchemy import select

from fileatlas.perms import PRESETS
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import AuthContext, create_key, effective_access, revoke_key
from fileatlas.services.errors import BadRequest, Forbidden, NotFound, Unauthorized
from fileatlas.services.masking import Masker
from fileatlas.store.models import AuditLog, PlanOp, ScanError, ScanRun, ScanTarget
from tests.conftest import OLD_NS, write_file

# 這些字串出現在真實檔名、資料夾名或文件標題中；masked 模式下任何回傳都不得包含
SECRETS = ["人事資料", "薪資", "併購計畫書", "機密併購案", "王董事長", "員工名冊", "acquisition"]


def _docx(path, title, author):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w/>")
        z.writestr("docProps/core.xml",
                   '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"'
                   f' xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title>'
                   f"<dc:creator>{author}</dc:creator></cp:coreProperties>")
    os.utime(path, ns=(OLD_NS, OLD_NS))


@pytest.fixture
def env(tmp_path, make_atlas):
    root = tmp_path / "corp"
    _docx(root / "人事資料" / "併購計畫書.docx", "機密併購案", "王董事長")
    w = PdfWriter()
    w.add_blank_page(100, 100)
    w.add_metadata({"/Title": "員工名冊", "/Author": "王董事長"})
    (root / "人事資料" / "薪資").mkdir(parents=True)
    with open(root / "人事資料" / "薪資" / "2024.pdf", "wb") as f:
        w.write(f)
    write_file(root / "人事資料" / "薪資" / "notes-acquisition.txt", "same content")
    write_file(root / "public" / "readme.txt", "same content")  # 與上面內容相同 → 重複檔
    for i in range(7):
        write_file(root / "public" / f"img{i}.jpg", f"jpg{i}" * (i + 1))
    atlas = make_atlas(root)
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))

    def key(name, **kw):
        with atlas.sf() as s:
            _, plaintext = create_key(s, name, kw.get("targets"), kw.get("mode", "observe"),
                                      kw.get("display", "clear"), kw.get("scan", False),
                                      kw.get("rename"), kw.get("remove"), kw.get("scope"))
        return plaintext

    return atlas, svc, key


def call(svc, tool, key, **params):
    return svc.invoke(tool, key, "test", **params)


def audits(atlas):
    with atlas.sf() as s:
        return list(s.scalars(select(AuditLog).order_by(AuditLog.id)))


# ---- 驗證與權限 -----------------------------------------------------------


def test_missing_or_wrong_key_is_rejected_and_audited(env):
    atlas, svc, key = env
    key("real")
    with pytest.raises(Unauthorized):
        call(svc, "list_targets", None)
    with pytest.raises(Unauthorized):
        call(svc, "list_targets", "fa_not-a-real-key")
    statuses = [a.status for a in audits(atlas)]
    assert statuses == ["unauthorized", "unauthorized"]


def test_revoked_key_stops_working(env):
    atlas, svc, key = env
    k = key("temp")
    call(svc, "list_targets", k)
    with atlas.sf() as s:
        assert revoke_key(s, "temp")
    with pytest.raises(Unauthorized):
        call(svc, "list_targets", k)
    with pytest.raises(Unauthorized):
        call(svc, "list_targets", k[:-4] + "xxxx")  # 開頭相同但不是這把 key：不能記成它
    with atlas.sf() as s:  # 撤銷後還有人在用，要看得出是哪一把
        rows = list(s.scalars(select(AuditLog).where(AuditLog.status == "unauthorized").order_by(AuditLog.id)))
    assert [(r.caller, r.api_key_id is not None) for r in rows] == [("temp", True), (None, False)]


def test_key_limited_to_other_target_cannot_see_this_one(env):
    atlas, svc, key = env
    with atlas.sf() as s:
        t = s.scalar(select(ScanTarget))
        s.add(ScanTarget(**{c.name: getattr(t, c.name) for c in ScanTarget.__table__.columns
                            if c.name not in ("id", "name")}, name="somewhere-else"))
        s.commit()
    k = key("other-only", targets=["somewhere-else"])
    assert [t["name"] for t in call(svc, "list_targets", k)["items"]] == ["somewhere-else"]
    # 不存在與無權限回同樣的錯誤，無法用來探測 target 名稱
    with pytest.raises(NotFound):
        call(svc, "get_tree", k, target="t")


def test_target_ceiling_downgrades_key_modes(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="observe", min_display="masked")
    k = key("strong", mode="full", display="clear")
    (item,) = call(svc, "list_targets", k)["items"]
    assert (item["op_mode"], item["display"]) == ("observe", "masked")


def test_trigger_scan_requires_permission_and_is_idempotent(env):
    atlas, svc, key = env
    with pytest.raises(Forbidden):
        call(svc, "trigger_scan", key("no-scan"), target="t")
    k = key("scanner", scan=True)
    first = call(svc, "trigger_scan", k, target="t")
    second = call(svc, "trigger_scan", k, target="t")
    assert first["status"] == "queued" and second["already_pending"] and second["run_id"] == first["run_id"]
    with atlas.sf() as s:
        assert s.get(ScanRun, first["run_id"]).trigger == "manual"


def test_unknown_parameter_is_bad_request_not_crash(env):
    atlas, svc, key = env
    with pytest.raises(BadRequest):
        call(svc, "get_tree", key("k"), target="t", bogus=1)
    assert audits(atlas)[-1].status == "bad_request"


# ---- 查詢內容 -------------------------------------------------------------


def test_tree_is_summarized_with_more_marker(env):
    atlas, svc, key = env
    r = call(svc, "get_tree", key("k"), target="t", path="public", max_children=3)
    tree = r["tree"]
    assert len(tree["children"]) == 3
    assert tree["more"]["count"] == 5  # readme + 7 張圖 - 3
    assert r["estimated_tokens"] > 0


def test_search_pagination_returns_every_file_exactly_once(env):
    atlas, svc, key = env
    k = key("k")
    seen, cursor = [], None
    while True:
        r = call(svc, "search_files", k, target="t", sort="size", order="desc", limit=3, cursor=cursor)
        seen += [i["path"] for i in r["items"]]
        cursor = r["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == r["total"] == 11


def test_search_filters(env):
    atlas, svc, key = env
    k = key("k")
    assert {i["name"] for i in call(svc, "search_files", k, target="t", ext="pdf")["items"]} == {"2024.pdf"}
    assert call(svc, "search_files", k, target="t", name_contains="IMG")["total"] == 7  # 不分大小寫
    assert call(svc, "search_files", k, target="t", path="人事資料", kind="any")["total"] == 4


def test_duplicates_found_by_content_not_name(env):
    atlas, svc, key = env
    (group,) = call(svc, "find_duplicates", key("k"), target="t")["items"]
    assert {f["name"] for f in group["files"]} == {"notes-acquisition.txt", "readme.txt"}
    assert group["confidence"] == "exact" and group["wasted"] == len("same content")


def test_changes_summarize_folder_move(env):
    atlas, svc, key = env
    shutil.move(str(atlas.root / "public"), str(atlas.root / "archive"))
    atlas.scan()
    r = call(svc, "get_changes", key("k"), target="t")
    (moved,) = [i for i in r["items"] if i["change"] == "moved"]
    # 搬一個資料夾只出現一筆，子項目以數量表示，不會灌爆 agent 的 context
    assert moved["path"] == "archive" and moved["children_moved"] == 8


def test_file_info_includes_features(env):
    atlas, svc, key = env
    info = call(svc, "get_file_info", key("k"), target="t", path="人事資料/併購計畫書.docx")["entry"]
    assert info["features"]["office"]["title"] == "機密併購案"


# ---- masked 模式 ----------------------------------------------------------


def test_masked_mode_never_leaks_real_names_or_titles(env):
    atlas, svc, key = env
    k = key("masked", display="masked", scan=True)
    tree = call(svc, "get_tree", k, target="t", depth=6)
    results = [call(svc, "list_targets", k), tree]
    files = call(svc, "search_files", k, target="t", kind="any", limit=200)["items"]
    for f in files:
        results.append(call(svc, "get_file_info", k, target="t", path=f["path"]))
    results += [
        call(svc, "find_duplicates", k, target="t"),
        call(svc, "get_changes", k, target="t"),
        call(svc, "get_stats", k, target="t"),
        call(svc, "get_scan_status", k, target="t"),
    ]
    blob = json.dumps(results, ensure_ascii=False)
    leaked = [s for s in SECRETS if s in blob]
    assert leaked == []
    assert str(atlas.root) not in blob  # 根目錄路徑也不能出現
    # 但整理所需的資訊仍在：副檔名、大小、頁數
    pdf = next(r["entry"] for r in results if isinstance(r, dict) and r.get("entry", {}).get("ext") == "pdf")
    assert pdf["features"]["pdf"]["pages"] == 1 and pdf["name"].endswith(".pdf")


def test_masked_pseudonyms_are_stable_and_resolvable(env):
    atlas, svc, key = env
    k = key("masked", display="masked")
    first = call(svc, "search_files", k, target="t", ext="pdf")["items"][0]
    again = call(svc, "search_files", k, target="t", ext="pdf")["items"][0]
    assert first["path"] == again["path"]
    # 用假名路徑可以反查到同一個檔案
    info = call(svc, "get_file_info", k, target="t", path=first["path"])["entry"]
    assert info["id"] == first["id"]


def test_masked_pseudonym_survives_rename(env):
    atlas, svc, key = env
    k = key("masked", display="masked")
    before = call(svc, "search_files", k, target="t", ext="pdf")["items"][0]
    os.rename(atlas.root / "人事資料" / "薪資" / "2024.pdf", atlas.root / "人事資料" / "薪資" / "renamed.pdf")
    atlas.scan()
    after = call(svc, "search_files", k, target="t", ext="pdf")["items"][0]
    assert after["name"] == before["name"]  # 同一個檔案（entry id 不變）→ 同一個假名


def test_masked_mode_rejects_name_search(env):
    atlas, svc, key = env
    with pytest.raises(BadRequest):
        call(svc, "search_files", key("masked", display="masked"), target="t", name_contains="薪")


def test_every_call_is_audited_with_caller_and_size(env):
    atlas, svc, key = env
    k = key("agent-1")
    call(svc, "get_stats", k, target="t")
    a = audits(atlas)[-1]
    assert (a.caller, a.interface, a.tool, a.status) == ("agent-1", "test", "get_stats", "ok")
    assert a.params == {"target": "t"} and a.est_tokens > 0


def test_agents_never_learn_where_the_folder_is(env):
    """D46：能執行指令的 agent 拿到實際位置，就能不經過 Plan 直接改檔案。網頁帳號是使用者本人，照常看得到。"""
    atlas, svc, key = env
    k = key("clear", mode="organize")
    real = str(atlas.root)
    boom = str(PermissionError(13, "拒絕存取", os.path.join(real, "public", "readme.txt")))
    plan = call(svc, "propose_plan", k, target="t", title="p", ops=[{"op": "mkdir", "dest_dir": "", "name": "new"}])["plan_id"]
    with atlas.sf() as s:
        run = s.scalar(select(ScanRun).order_by(ScanRun.id.desc()))
        run.notes = f"根目錄無法列舉：{boom}"
        s.add(ScanError(run_id=run.id, rel_path="public/readme.txt", error_type="permission", message=boom))
        s.scalar(select(PlanOp).where(PlanOp.plan_id == plan)).error = boom
        s.commit()
    out = [call(svc, "list_targets", k), call(svc, "get_scan_status", k, target="t"),
           call(svc, "get_plan", k, target="t", plan_id=plan)]
    dump = json.dumps(out, ensure_ascii=False)
    assert dump.count("拒絕存取") == 3  # 原因要留著，只拿掉位置
    assert "readme.txt" in dump and "root" not in out[0]["items"][0]
    assert atlas.root.parent.name not in dump and atlas.root.name not in dump

    web = AuthContext(None, "me", "web", None, PRESETS["observe"], "clear", False, web_user_id=1)
    with atlas.sf() as s:
        assert effective_access(web, s.scalar(select(ScanTarget))).public_text(boom) == boom
