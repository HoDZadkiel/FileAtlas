"""M6a：內文擷取、全文搜尋、規則標籤（SQLite 與 PG 都跑）。"""

from __future__ import annotations

import json
import shutil

import pytest
from sqlalchemy import select

from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import create_key
from fileatlas.services.errors import BadRequest
from fileatlas.services.masking import Masker
from fileatlas.store.models import Entry, EntryTag, EntryText
from fileatlas.store.search import (
    drop_search_index,
    ensure_search_index,
    rebuild_search_index,
)
from fileatlas.surveyor.tags import recompute_rule_tags
from tests import doc_samples
from tests.conftest import write_file

TAG_RULES = [
    {"tag": "文件", "ext": ["docx", "pdf", "txt"]},
    {"tag": "image", "mime": ["image/*"]},
    {"tag": "機密專案", "glob": ["projects/secret/**"]},
]
BODY = "本季營收報告：Quarterly Revenue 成長 12%"


@pytest.fixture
def idx(tmp_path, make_atlas):
    root = tmp_path / "root"
    write_file(root / "notes" / "meeting.txt", BODY)
    doc_samples.docx(root / "projects" / "secret" / "併購計畫.docx", "併購對象：Acme Corp", "預算 3 億")
    doc_samples.pdf_with_text(root / "reports" / "q1.pdf", "Quarterly revenue grew")
    write_file(root / "photos" / "cat.png", "not really a png")
    write_file(root / ".env", "SECRET=Quarterly")  # 敏感檔：內容不得被索引
    atlas = make_atlas(root, content_index=True, tag_rules=TAG_RULES)
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))

    def key(display="clear"):
        with atlas.sf() as s:
            return create_key(s, f"k-{display}", None, "observe", display, False)[1]

    def search(k, **kw):
        res = svc.invoke("search_files", k, "test", target="t", **kw)
        return sorted(i["path"] if "path" in i else i["id"] for i in res["items"]), res

    return atlas, svc, key, search


def texts(atlas) -> dict[str, str]:
    with atlas.sf() as s:
        rows = s.execute(select(Entry.rel_path, EntryText.text).join(EntryText, EntryText.entry_id == Entry.id))
        return {path: text for path, text in rows}


# ---- 內文擷取 ----------------------------------------------------------------


def test_scan_stores_content_text_but_never_for_sensitive_files(idx):
    atlas, *_ = idx
    t = texts(atlas)
    assert t["notes/meeting.txt"] == BODY
    assert "併購對象：Acme Corp\n預算 3 億" == t["projects/secret/併購計畫.docx"]
    assert "Quarterly revenue grew" in t["reports/q1.pdf"]
    assert ".env" not in t and "photos/cat.png" not in t


def test_content_index_is_opt_in_and_turning_it_off_removes_text(idx):
    atlas, *_ = idx
    atlas.reconfigure(tag_rules=TAG_RULES)  # content_index 回到預設 false
    atlas.scan()
    assert texts(atlas) == {}


def test_text_search_is_refused_as_soon_as_it_is_turned_off(idx):
    """關閉後要等下次掃描才會清掉舊的內文：這段時間也不能搜尋。回 0 筆會讓 agent 以為真的沒有符合的檔案。"""
    atlas, svc, key, search = idx
    k, m = key(), key("masked")
    listed = lambda plain: svc.invoke("list_targets", plain, "rest")["items"][0]["text_search"]  # noqa: E731
    assert search(k, text="Acme")[0] and listed(k) and not listed(m)
    atlas.reconfigure(tag_rules=TAG_RULES)
    assert texts(atlas)  # 舊的內文還在
    with pytest.raises(BadRequest, match="沒有開啟內文搜尋"):
        search(k, text="Acme")
    assert not listed(k)
    assert search(k, name_contains="q1")[0]  # 其他條件照常


def test_text_follows_file_changes_moves_and_deletes(idx):
    atlas, _, key, search = idx
    k = key()
    root = atlas.root
    write_file(root / "notes" / "meeting.txt", "改成討論預算", mtime_ns=1_700_000_000 * 10**9)
    shutil.move(root / "reports" / "q1.pdf", root / "q1-moved.pdf")
    (root / "projects" / "secret" / "併購計畫.docx").unlink()
    atlas.scan()
    assert search(k, text="討論預算")[0] == ["notes/meeting.txt"]
    assert search(k, text="營收報告")[0] == []
    assert search(k, text="revenue grew")[0] == ["q1-moved.pdf"]  # 搬移沿用同一個 id，內文跟著走
    assert search(k, text="Acme")[0] == []


# ---- 搜尋 ----------------------------------------------------------------------


def test_text_search_is_case_insensitive_substring_and_returns_no_content(idx):
    _, _, key, search = idx
    k = key()
    paths, res = search(k, text="quarterly", kind="any")
    assert paths == ["notes/meeting.txt", "reports/q1.pdf"]  # 敏感檔 .env 內含 Quarterly 也不會命中
    assert search(k, text="營收報")[0] == ["notes/meeting.txt"]
    assert search(k, text="營收")[0] == ["notes/meeting.txt"]  # 少於 3 個字退回 LIKE
    assert search(k, text="100%")[0] == []  # LIKE 萬用字元被跳脫
    blob = json.dumps(res, ensure_ascii=False)
    assert "營收報告" not in blob and "Revenue 成長" not in blob  # 只回傳命中的項目，不回傳內文


def test_name_search_uses_index_for_cjk_and_short_queries(idx):
    _, _, key, search = idx
    k = key()
    assert search(k, name_contains="併購計")[0] == ["projects/secret/併購計畫.docx"]
    assert search(k, name_contains="併購")[0] == ["projects/secret/併購計畫.docx"]
    assert search(k, name_contains="MEETING")[0] == ["notes/meeting.txt"]


def test_masked_cannot_search_text_and_sees_only_type_tags(idx):
    _, svc, key, search = idx
    m = key("masked")
    with pytest.raises(BadRequest, match="內文"):
        search(m, text="Acme")
    assert search(m, tag="機密專案")[0] == []  # 依路徑產生的標籤不能用來搜尋
    ids, res = search(m, tag="文件")
    assert len(ids) == 3
    doc = next(i for i in res["items"] if i["ext"] == "docx")
    info = svc.invoke("get_file_info", m, "test", target="t", id=doc["id"])["entry"]
    assert info["tags"] == ["文件"]
    assert "機密專案" not in json.dumps(info, ensure_ascii=False)


# ---- 標籤 ----------------------------------------------------------------------


def test_rule_tags_by_extension_mime_and_path(idx):
    _, svc, key, search = idx
    k = key()
    assert search(k, tag="文件")[0] == ["notes/meeting.txt", "projects/secret/併購計畫.docx", "reports/q1.pdf"]
    assert search(k, tag="機密專案")[0] == ["projects/secret/併購計畫.docx"]
    assert search(k, tag="image")[0] == ["photos/cat.png"]  # 內容判斷不出型別時退回副檔名
    info = svc.invoke("get_file_info", k, "test", target="t", path="projects/secret/併購計畫.docx")["entry"]
    assert info["tags"] == ["文件", "機密專案"]


def test_rule_tags_follow_moves_and_rule_changes(idx):
    atlas, _, key, search = idx
    k = key()
    shutil.move(atlas.root / "projects" / "secret" / "併購計畫.docx", atlas.root / "notes" / "併購計畫.docx")
    atlas.scan()
    assert search(k, tag="機密專案")[0] == []
    atlas.reconfigure(content_index=True, tag_rules=[{"tag": "筆記", "glob": ["notes/**"]}])
    atlas.scan()
    assert search(k, tag="筆記")[0] == ["notes/meeting.txt", "notes/併購計畫.docx"]
    assert search(k, tag="文件")[0] == []
    with atlas.sf() as s:
        assert {t.tag for t in s.scalars(select(EntryTag))} == {"筆記"}


def test_recompute_keeps_llm_tags(idx):
    atlas, *_ = idx
    e = atlas.entry("notes/meeting.txt")
    with atlas.sf() as s:
        s.add(EntryTag(entry_id=e.id, tag="會議", source="llm"))
        s.commit()
        recompute_rule_tags(s, e.target_id, atlas.settings.target("t").model_copy(update={"tag_rules": []}))
        s.commit()
        assert [(t.tag, t.source) for t in s.scalars(select(EntryTag))] == [("會議", "llm")]


# ---- 索引維護 ------------------------------------------------------------------


def test_search_index_can_be_dropped_rebuilt_and_falls_back_to_like(idx):
    atlas, _, key, search = idx
    k = key()
    with atlas.engine.begin() as conn:
        drop_search_index(conn)
    assert search(k, text="Acme")[0] == ["projects/secret/併購計畫.docx"]  # 沒有索引仍可搜尋
    with atlas.engine.begin() as conn:
        assert ensure_search_index(conn) is True
        assert rebuild_search_index(conn) is True
    assert search(k, text="Acme")[0] == ["projects/secret/併購計畫.docx"]
    assert search(k, name_contains="meeting")[0] == ["notes/meeting.txt"]
