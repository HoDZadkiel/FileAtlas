"""完整程式碼審查發現的問題：跟隨連結、讀取失敗、雲端佔位檔、大型中日文文字檔、依大小找資料夾、空的 --targets。"""

from __future__ import annotations

import dataclasses
import os
import shutil

import pytest
from sqlalchemy import select

from fileatlas.extractors.plugins import hashing, office
from fileatlas.store.models import ApiKey, EntryHistory, EntryText, Feature, WebUser
from fileatlas.surveyor import runner as runner_mod
from tests.conftest import link_dir, write_file
from tests.integration.test_executor import ws  # noqa: F401 — ws 是 fixture
from tests.integration.test_executor_safety import cli  # noqa: F401 — cli 是 fixture
from tests.integration.test_service import call, env  # noqa: F401 — env 是 fixture

NEW_NS = 1_700_000_000 * 10**9

# ---- 跟隨連結 -------------------------------------------------------------


def test_followed_link_ignores_case_for_sensitive_files(tree, make_atlas, monkeypatch):
    # 敏感規則一律不分大小寫：在區分大小寫的 target，經由連結讀到 SERVER.KEY 也不能擷取內容
    atlas = make_atlas(tree, follow_symlinks=True, case_sensitive=True)
    real_link, real_path = os.path.islink, os.path.realpath
    monkeypatch.setattr(os.path, "islink", lambda p: str(p).endswith("readme.txt") or real_link(p))
    monkeypatch.setattr(os.path, "realpath", lambda p, **k: real_path(
        str(p)[: -len("readme.txt")] + "SERVER.KEY" if str(p).endswith("readme.txt") else p, **k))
    atlas.scan()
    e = atlas.entry("readme.txt")
    assert e.is_sensitive and e.hash_xx is None and not atlas.entry("docs/a.txt").is_sensitive


def test_files_below_a_link_to_a_sensitive_folder_are_sensitive(tree, tmp_path, make_atlas):
    # 樣式比對到的是資料夾本身：它底下的檔案不論從哪條路徑看到都是敏感檔
    write_file(tmp_path / "private" / "2026" / "plan.txt", "p")
    link_dir(tree / "shared", tmp_path / "private")
    atlas = make_atlas(tree, follow_symlinks=True, sensitive=["**/private"])
    atlas.scan()
    e = atlas.entry("shared/2026/plan.txt")
    assert e.is_sensitive and e.hash_xx is None and not atlas.entry("docs/a.txt").is_sensitive


@pytest.mark.parametrize("target", ["docs", "docs/deep"])
def test_real_folders_win_over_links_to_them(tree, make_atlas, target):
    # 連結排在前面也不能取代真正的資料夾，否則真正的路徑底下什麼都查不到
    link_dir(tree / "a_link", tree / target)
    atlas = make_atlas(tree, follow_symlinks=True)
    atlas.scan()
    paths = atlas.paths()
    assert {"docs/a.txt", "docs/deep/c.txt"} <= paths
    assert not [p for p in paths if p.startswith("a_link/")]


def test_link_to_the_root_is_not_indexed_again(tree, make_atlas):
    link_dir(tree / "docs" / "up", tree)
    atlas = make_atlas(tree, follow_symlinks=True)
    atlas.scan()
    assert not [p for p in atlas.paths() if p.startswith("docs/up/")]


def test_entries_below_a_link_move_to_the_real_folder(tree, tmp_path, make_atlas):
    # 原本從連結索引的項目，之後改由真正的資料夾索引：舊路徑不能一直留著
    ext = tmp_path / "ext"
    write_file(ext / "x.txt", "linked content")
    link_dir(tree / "a_link", ext)
    atlas = make_atlas(tree, follow_symlinks=True)
    atlas.scan()
    old = atlas.entry("a_link/x.txt")
    os.rmdir(tree / "a_link") if os.name == "nt" else os.unlink(tree / "a_link")
    shutil.move(ext, tree / "real")
    link_dir(tree / "a_link", tree / "real")
    atlas.scan()
    assert atlas.entry("a_link/x.txt") is None and atlas.entry("real/x.txt").id == old.id


# ---- 內容變了，但沒有讀到新內容 ---------------------------------------------


def test_failed_hash_read_does_not_keep_the_old_hash(tree, make_atlas, monkeypatch):
    # 舊 hash 配上新的大小與時間，會讓重複檔與搬移配對用錯內容，而且之後都不會重讀
    atlas = make_atlas(tree)
    atlas.scan()
    old = atlas.entry("docs/a.txt").hash_xx
    write_file(tree / "docs" / "a.txt", "changed!!", mtime_ns=NEW_NS)
    real = hashing.content_hash

    def unreadable(reader, size, *args, **kw):
        if size == len("changed!!"):
            raise OSError(5, "I/O error")
        return real(reader, size, *args, **kw)

    with monkeypatch.context() as m:
        m.setattr(hashing, "content_hash", unreadable)
        run = atlas.scan()
    e = atlas.entry("docs/a.txt")
    assert e.hash_xx is None and e.needs_recheck
    with atlas.sf() as s:
        h = s.scalar(select(EntryHistory).where(EntryHistory.run_id == run.id, EntryHistory.change_type == "modified"))
        assert (h.old_hash, h.new_hash) == (old, None)
    atlas.scan()  # 讀得到之後，一般的增量掃描就要補上
    e = atlas.entry("docs/a.txt")
    assert e.hash_xx not in (None, old) and not e.needs_recheck


def test_changed_cloud_placeholder_drops_the_old_content(tree, make_atlas, monkeypatch):
    real, cloud = runner_mod.list_dir, set()

    def listing(os_dir, follow=False, *args):
        entries, errs = real(os_dir, follow, *args)
        return [dataclasses.replace(e, is_placeholder=e.name in cloud) for e in entries], errs

    monkeypatch.setattr(runner_mod, "list_dir", listing)
    atlas = make_atlas(tree, content_index=True)
    atlas.scan()
    old_a, old_b = atlas.entry("docs/a.txt").hash_xx, atlas.entry("docs/b.md").hash_xx

    cloud |= {"a.txt", "b.md"}  # 兩個都釋放空間；a.txt 之後在別台電腦上改過
    write_file(tree / "docs" / "a.txt", "changed!!", mtime_ns=NEW_NS)
    atlas.scan()
    a = atlas.entry("docs/a.txt")
    assert a.hash_xx is None and a.extract_sig is None
    with atlas.sf() as s:
        assert s.get(EntryText, a.id) is None and s.scalar(select(Feature).where(Feature.entry_id == a.id)) is None
    assert atlas.entry("docs/b.md").hash_xx == old_b  # 內容沒變的仍沿用在本機時的結果

    cloud.clear()
    atlas.scan()
    assert atlas.entry("docs/a.txt").hash_xx not in (None, old_a)


# ---- 擷取 -----------------------------------------------------------------


@pytest.mark.parametrize("encoding", ["utf-8", "cp932"])
def test_large_cjk_text_is_not_treated_as_binary(tree, make_atlas, encoding):
    # 讀取上限（64 KiB、256 KiB）剛好切在一個字的中間時，仍要判斷得出編碼
    line = "これは日本語の長い文書です。テスト用の文章。\n"
    path = tree / "big.txt"
    for pad in ("", "a", "ab"):  # 至少有一種會切在字的中間
        path.write_bytes((pad + line * 9000).encode(encoding))
        atlas = make_atlas(tree, content_index=True)
        atlas.scan(full=True)
        e = atlas.entry("big.txt")
        with atlas.sf() as s:
            data = s.scalar(select(Feature.data).where(Feature.entry_id == e.id, Feature.extractor == "text"))
            text = s.get(EntryText, e.id)
        assert data["encoding"] is not None and data["line_count"] == 9000
        assert text is not None and "日本語の長い文書" in text.text


def test_utf8_titles_of_old_office_files_are_readable():
    # olefile 把 codepage 當成有號 16 位元整數，65001 會變成 -535
    assert office._decode("季度報告".encode(), 65001 - 65536) == "季度報告"


# ---- 查詢與權限 -------------------------------------------------------------


@pytest.mark.parametrize("kind", ["dir", "any"])
def test_folders_are_searched_by_the_size_that_is_shown(env, kind):  # noqa: F811
    atlas, svc, key = env
    k = key("k")
    found, cursor = [], None
    while True:
        r = call(svc, "search_files", k, target="t", kind=kind, sort="size", order="desc", limit=2, cursor=cursor)
        found += r["items"]
        cursor = r["next_cursor"]
        if cursor is None:
            break
    sizes = [i["size"] for i in found]
    assert sizes == sorted(sizes, reverse=True) and len({i["id"] for i in found}) == r["total"] == len(found)
    top = next(i for i in found if i["kind"] == "dir")
    big = call(svc, "search_files", k, target="t", kind="dir", min_size=top["size"])
    assert [i["id"] for i in big["items"]] == [top["id"]]
    small = call(svc, "search_files", k, target="t", kind="dir", max_size=top["size"] - 1)
    assert top["id"] not in {i["id"] for i in small["items"]} and small["total"] == 2


@pytest.mark.parametrize("value", ["", " , "])
def test_empty_targets_do_not_mean_every_target(cli, value):  # noqa: F811
    # 腳本的變數沒有值時，不能發出可以存取全部資料夾的 key 或帳號
    atlas, root, plan, ex, run = cli
    r = run("apikey", "create", "--name", "bot", "--targets", value)
    assert r.exit_code == 1 and "--targets" in r.output
    r = run("user", "add", "bob", "--targets", value, "--password-stdin", input="password-12345\n")
    assert r.exit_code == 1 and "--targets" in r.output
    with atlas.sf() as s:
        assert s.scalar(select(ApiKey).where(ApiKey.name == "bot")) is None
        assert s.scalar(select(WebUser).where(WebUser.name == "bob")) is None
    assert run("apikey", "create", "--name", "all").exit_code == 0  # 省略仍是全部
