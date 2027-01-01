"""查詢服務：設定收緊後立即生效、masked 不透露名稱與內容、白名單、次數與紀錄大小的上限。"""

from __future__ import annotations

import json
import random
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from fileatlas.config import TargetConfig
from fileatlas.services import atlas as atlas_module
from fileatlas.services import webauth
from fileatlas.services.auth import parse_scope
from fileatlas.services.errors import BadRequest, NotFound, TooManyRequests, Unauthorized
from fileatlas.store.models import Entry, EntryHistory, EntryText, Feature, ScanTarget
from fileatlas.surveyor.current_rules import MAX_INLINE_IDS, PathRules
from fileatlas.surveyor.rules import Rules
from tests.conftest import write_file
from tests.integration.test_service import audits, call, env  # noqa: F401 — env 是 fixture

ALWAYS = "2000-01-01T00:00:00Z"
CONTENT = {"content_index": True, "text_snippet": True}


def dump(*results) -> str:
    return json.dumps(results, ensure_ascii=False)


def history(svc, k, **kw):
    return call(svc, "get_changes", k, target="t", since=ALWAYS, include_children=True, limit=200, **kw)


def pages(svc, k, tool, **kw) -> list[dict]:
    items, cursor = [], None
    while True:
        r = call(svc, tool, k, target="t", **kw, **({"cursor": cursor} if cursor else {}))
        items += r["items"]
        cursor = r["next_cursor"]
        if not cursor:
            return items


# ---- 設定收緊後立即生效 ------------------------------------------------------------


def test_snippets_follow_the_current_setting(env):  # noqa: F811
    """摘要關閉或改短之後，下一次掃描前索引裡仍是舊的：回傳時以目前的設定為準。"""
    atlas, svc, key = env
    atlas.reconfigure(**CONTENT)
    atlas.scan()
    k = key("a")

    def text():
        return call(svc, "get_file_info", k, target="t", path="public/readme.txt")["entry"]["features"]["text"]

    assert text()["snippet"] == "same content"
    atlas.reconfigure(text_snippet=True, text_snippet_chars=4)
    assert text()["snippet"] == "same"
    atlas.reconfigure()
    assert "snippet" not in text() and text()["encoding"]


def test_cloud_files_lose_content_the_user_turned_off(env):  # noqa: F811
    """雲端檔不能重新讀取：掃描仍要移除不再允許的摘要與內文，並保留 hash；下載回本機後重新擷取。"""
    atlas, svc, key = env
    atlas.reconfigure(**CONTENT)
    atlas.scan()

    def as_cloud(monkey) -> None:
        import fileatlas.surveyor.runner as runner

        real = runner.list_dir

        def fake(*a, **kw):
            items, errs = real(*a, **kw)
            from dataclasses import replace
            return [replace(i, is_placeholder=i.name == "readme.txt") for i in items], errs

        monkey.setattr(runner, "list_dir", fake)

    def stored():
        e = atlas.entry("public/readme.txt")
        with atlas.sf() as s:
            f = s.get(Feature, (e.id, "text"))
            return e, f.data.get("snippet"), s.get(EntryText, e.id)

    with pytest.MonkeyPatch.context() as m:
        as_cloud(m)
        atlas.scan()
        e, snippet, text = stored()
        assert e.is_placeholder and snippet == "same content" and text is not None
        atlas.reconfigure()
        atlas.scan()
        after, snippet, text = stored()
        assert snippet is None and text is None and after.hash_xx == e.hash_xx
        atlas.scan()
        assert stored()[0].extract_sig == after.extract_sig  # 已經處理過的不再處理
        atlas.reconfigure(**CONTENT)
    atlas.scan()
    assert stored()[1:2] == ("same content",) and stored()[2] is not None


def test_newly_sensitive_files_are_protected_before_the_next_scan(env):  # noqa: F811
    atlas, svc, key = env
    atlas.reconfigure(**CONTENT)
    atlas.scan()
    k = key("a")
    path = "人事資料/薪資/notes-acquisition.txt"
    assert call(svc, "search_files", k, target="t", text="same content")["total"] == 2
    assert call(svc, "find_duplicates", k, target="t")["total_groups"] == 1
    atlas.reconfigure(**CONTENT, sensitive=["人事資料"])
    found = call(svc, "search_files", k, target="t", text="same content")
    assert found["total"] == 1 and [i["name"] for i in found["items"]] == ["readme.txt"]
    assert call(svc, "find_duplicates", k, target="t")["total_groups"] == 0
    info = call(svc, "get_file_info", k, target="t", path=path)["entry"]
    assert info["is_sensitive"] and info["hash"]["xxh3_128"] is None and info["features"] == {}
    with pytest.raises(Exception, match="敏感檔"):
        call(svc, "propose_plan", k, target="t", title="t", ops=[{"op": "remove", "source": path}])
    assert atlas.entry(path).is_sensitive is False  # 查詢不改索引，由掃描更新
    assert call(svc, "search_files", k, target="t", name_contains="notes")["total"] == 1  # 仍記錄存在


def everything(svc, k) -> str:
    return dump(call(svc, "get_tree", k, target="t", depth=6), history(svc, k),
                pages(svc, k, "search_files", kind="any", limit=3), call(svc, "get_stats", k, target="t"),
                call(svc, "find_duplicates", k, target="t"), call(svc, "get_scan_status", k, target="t"))


def test_excluded_items_disappear_before_and_after_the_next_scan(env):  # noqa: F811
    """「不要掃描」之後，索引與變更歷史都不再提供那些項目的名稱；歷史保留一年，不能只等它過期。"""
    atlas, svc, key = env
    k = key("a")
    secret = atlas.entry("人事資料/併購計畫書.docx")
    assert "併購計畫書" in everything(svc, k)
    atlas.reconfigure(exclude=["人事資料"], delete_threshold=1)
    for scanned in (False, True):
        out = everything(svc, k)
        assert "人事資料" not in out and "併購計畫書" not in out and "readme.txt" in out, scanned
        for kw in ({"id": secret.id}, {"path": secret.rel_path}):
            with pytest.raises(NotFound):
                call(svc, "get_file_info", k, target="t", **kw)
        atlas.scan()
    with atlas.sf() as s:  # 紀錄本身還在：取消排除後又看得到
        assert s.scalar(select(func.count()).select_from(EntryHistory).where(EntryHistory.change_type == "deleted")) == 5
    atlas.reconfigure()
    assert "併購計畫書" in dump(history(svc, k))


def test_excluded_items_stay_hidden_while_the_scan_waits_for_approval(env):  # noqa: F811
    """刪除太多時索引維持原狀，等使用者確認：這段時間也不能再看到。"""
    atlas, svc, key = env
    k = key("a")
    atlas.reconfigure(exclude=["人事資料"], delete_threshold=0.1)
    assert atlas.scan().status == "suspicious"
    assert atlas.entry("人事資料") is not None
    assert "人事資料" not in everything(svc, k)


def test_counts_and_pages_agree_when_items_are_hidden(env):  # noqa: F811
    atlas, svc, key = env
    for i in range(MAX_INLINE_IDS + 20):  # 超過這個數量時改用另一種寫法查詢
        write_file(atlas.root / "logs" / f"{i:04}.log", "x")
    atlas.scan()
    k = key("a")
    atlas.reconfigure(exclude=["*.log", "img1.jpg"], delete_threshold=1)
    for _ in range(2):
        r = call(svc, "search_files", k, target="t", limit=4)
        found = pages(svc, k, "search_files", limit=4)
        assert r["total"] == len(found) == 10 and not [i for i in found if i["ext"] == "log"]
        h = history(svc, k)
        assert sum(h["summary"].values()) == len(pages(svc, k, "get_changes", since=ALWAYS, include_children=True, limit=7))
        tree = call(svc, "get_tree", k, target="t", path="public", depth=1, max_children=2)["tree"]
        assert len(tree["children"]) + tree["more"]["count"] == 7
        atlas.scan()


def test_moved_items_do_not_show_an_excluded_origin(env):  # noqa: F811
    atlas, svc, key = env
    (atlas.root / "人事資料" / "併購計畫書.docx").rename(atlas.root / "public" / "plan.docx")
    atlas.scan()
    k = key("a")
    atlas.reconfigure(exclude=["人事資料"], delete_threshold=1)
    [moved] = history(svc, k, change_types=["moved"])["items"]
    assert (moved["path"], moved["old_path"]) == ("public/plan.docx", None)
    info = call(svc, "get_file_info", k, target="t", path="public/plan.docx")["entry"]
    assert [(c["change"], c["from"]) for c in info["recent_changes"]] == [("moved", None)]


def test_rules_are_not_evaluated_again_when_the_index_is_up_to_date(env, monkeypatch):  # noqa: F811
    """逐筆比對規則很慢：索引已經符合目前的規則時不做，需要做的也只做一次。"""
    atlas, svc, key = env
    k, checked = key("a"), []
    real = PathRules.check
    monkeypatch.setattr(PathRules, "check", lambda self, *a: checked.append(a) or real(self, *a))

    def query() -> int:
        """比對的次數；變更歷史回傳的那幾筆（這裡是 1 筆）一定會再確認。"""
        checked.clear()
        call(svc, "search_files", k, target="t")
        call(svc, "get_changes", k, target="t", since=ALWAYS, include_children=True, limit=1)
        return len(checked)

    assert query() <= 1
    atlas.reconfigure(exclude=["人事資料"], delete_threshold=1)
    assert query() > 10
    assert query() <= 1


def test_changing_other_settings_keeps_the_index_up_to_date(env):  # noqa: F811
    atlas, *_ = env

    def indexed():
        with atlas.sf() as s:
            return s.scalar(select(ScanTarget)).config.get("indexed")

    before = indexed()
    assert before
    atlas.reconfigure(max_mode="full")
    assert indexed() == before
    atlas.reconfigure(exclude=["public"], delete_threshold=1)
    atlas.scan()
    assert indexed()["rules"] != before["rules"] and indexed()["run"] > before["run"]


PATTERNS = ["HR", "**/node_modules", "a/b/**", "*.KEY", "~$*", "a/*.txt", "[ab]c", "**/.aws/credentials", "x/", "é*",
            ".env*", "**", "*", "a?c", "İ", "b", "**/b/c", "K", "a\\[b"]
NAMES = ["hr", "HR", "node_modules", "a", "b", "c", "bc", "abc", "x.key", "x.KEY", "~$d.docx", "t.txt", ".aws",
         "credentials", "x", "É1", ".env.local", "İ", "i", "K", "k", "a[b", "名稱"]


@pytest.mark.parametrize("fold", [True, False])
def test_path_rules_agree_with_the_scanner(fold):
    """查詢用的快速比對必須和掃描的規則完全一致，否則會多藏或少藏。"""
    rnd = random.Random(7)
    for _ in range(300):
        cfg = TargetConfig(name="t", root="/x", builtin_exclude=rnd.random() < 0.3, exclude=rnd.sample(PATTERNS, 2),
                           include=rnd.choice([["**"], ["*.txt", "a/**"], ["b"]]), sensitive=rnd.sample(PATTERNS, 2),
                           quarantine_dir=rnd.choice([".del", "a/b"]))
        rules = Rules(cfg, not fold)
        fast = PathRules(rules)
        for _ in range(15):
            parts = [rnd.choice(NAMES) for _ in range(rnd.randint(1, 4))]
            rel, kind = "/".join(parts), rnd.choice(["file", "dir"])
            above = ["/".join(parts[:i]) for i in range(1, len(parts))]
            want = (rules.evaluate(rel, kind).excluded or any(rules.evaluate(p, "dir").excluded for p in above),
                    rules.is_sensitive(rel))
            assert fast.check(rel, kind) == want, (rel, kind, cfg.exclude, cfg.include, cfg.sensitive)


# ---- masked ----------------------------------------------------------------------


def test_masked_order_does_not_follow_the_real_names(tmp_path, make_atlas):
    """NTFS 依名稱列舉：id 與變更歷史的先後不能等於真名的先後，否則拿著名單就對得出假名是誰。"""
    root = tmp_path / "r"
    names = [f"p{i:02}" for i in range(40)]
    for n in names:
        write_file(root / n / "a.txt", n)
    atlas = make_atlas(root)
    atlas.scan()

    def orders():
        with atlas.sf() as s:
            yield list(s.scalars(select(Entry.rel_path).where(Entry.kind == "dir", Entry.rel_path != "").order_by(Entry.id)))
            yield list(s.scalars(select(Entry.rel_path).where(Entry.kind == "file").order_by(Entry.id)))
            for change, kind in (("added", "dir"), ("moved", "dir"), ("deleted", "dir")):
                yield list(s.scalars(select(func.coalesce(EntryHistory.new_rel_path, EntryHistory.old_rel_path)).where(
                    EntryHistory.change_type == change, EntryHistory.kind == kind).order_by(EntryHistory.id)))

    for n in names[:20]:
        (root / n).rename(root / f"q{n}")
    atlas.scan()
    for n in names[20:]:
        (root / n / "a.txt").unlink()
        (root / n).rmdir()
    atlas.reconfigure(delete_threshold=1)
    atlas.scan()
    for order in orders():
        assert len(order) >= 20 and order != sorted(order) and order != sorted(order, reverse=True)


def test_masked_hashes_cannot_be_compared_with_known_files(env):  # noqa: F811
    atlas, svc, key = env
    clear, masked = key("a"), key("m", display="masked")
    write_file(atlas.root / "public" / "big.txt", "公開的長文件" * 50)
    write_file(atlas.root / "public" / "copy.txt", "公開的長文件" * 50)
    atlas.scan()

    def hashes(k, rel):
        return call(svc, "get_file_info", k, target="t", id=atlas.entry(rel).id)["entry"]["hash"]["xxh3_128"]

    raw = atlas.entry("public/big.txt").hash_xx
    assert hashes(clear, "public/big.txt") == raw
    assert hashes(masked, "public/big.txt") != raw
    assert hashes(masked, "public/big.txt") == hashes(masked, "public/copy.txt") != hashes(masked, "public/img0.jpg")


def test_hash_of_tiny_files_is_not_returned_as_is(env):  # noqa: F811
    """幾十個字元以內的檔案，內容 hash 等於內容本身；仍可用來比較兩個檔案是否相同。"""
    atlas, svc, key = env
    k = key("a")
    a, b = (call(svc, "get_file_info", k, target="t", path=p)["entry"]["hash"]["xxh3_128"]
            for p in ("public/readme.txt", "人事資料/薪資/notes-acquisition.txt"))
    assert a == b != atlas.entry("public/readme.txt").hash_xx


def test_masked_plan_list_does_not_tell_whether_the_name_exists(env):  # noqa: F811
    atlas, svc, key = env
    atlas.reconfigure(max_mode="full", replaceable=[{"ext": ["txt"]}])
    write_file(atlas.root / "a" / "readme.txt", "1")
    write_file(atlas.root / "b" / "other.txt", "2")
    (atlas.root / "c").mkdir()
    atlas.scan()
    k = key("m", display="masked", mode="full")
    src = atlas.entry("public/readme.txt").id
    seen = []
    for d in ("a", "c"):
        e = atlas.entry(d)
        call(svc, "propose_plan", k, target="t", title="t", ops=[
            {"op": "move", "source_id": src, "dest_dir": svc._masker.name(e.target_id, e.id, "dir", ""), "replace": True}])
    for item in call(svc, "list_plans", k, target="t")["items"]:
        seen.append({x: v for x, v in item.items() if x not in ("plan_id", "created")})
    assert seen[0] == seen[1]


# ---- 重複檔 -----------------------------------------------------------------------


def test_files_with_different_sha256_are_not_duplicates(env):  # noqa: F811
    """xxh3 可以刻意做成相同：有 SHA-256 時以它為準。"""
    atlas, svc, key = env
    for i in range(4):
        write_file(atlas.root / "d" / f"{i}.bin", "duplicate" * 20)
    atlas.reconfigure(hash_sha256=True)
    atlas.scan()
    k = key("a")
    groups = {g["size"]: g for g in call(svc, "find_duplicates", k, target="t")["items"]}
    assert groups[180]["copies"] == 4 and groups[180]["verified"] is True
    with atlas.sf() as s:
        s.execute(update(Entry).where(Entry.rel_path == "d/3.bin").values(hash_sha256="0" * 64))
        s.commit()
    r = call(svc, "find_duplicates", k, target="t")
    groups = {g["size"]: g for g in r["items"]}
    assert groups[180]["copies"] == 3 and "3.bin" not in dump(groups[180])
    assert r["total_groups"] == 2 and r["total_wasted"] == 360 + 12
    with atlas.sf() as s:
        s.execute(update(Entry).where(Entry.rel_path.in_(["d/1.bin", "d/2.bin"])).values(hash_sha256=None))
        s.commit()
    assert 180 not in {g["size"] for g in call(svc, "find_duplicates", k, target="t")["items"]}
    with atlas.sf() as s:  # 都沒有 SHA-256：照常列出，但標明沒有核對過
        s.execute(update(Entry).values(hash_sha256=None))
        s.commit()
    assert [g["verified"] for g in call(svc, "find_duplicates", k, target="t")["items"]] == [False, False]


# ---- 內文搜尋次數 -------------------------------------------------------------------


@pytest.fixture
def limited(env, monkeypatch):  # noqa: F811
    atlas, svc, key = env
    monkeypatch.setattr(atlas_module, "TEXT_SEARCH_LIMITS", ((timedelta(minutes=10), 2),))
    atlas.reconfigure(content_index=True)
    atlas.scan()
    return atlas, svc, key


def test_a_rejected_text_search_never_reaches_the_index(limited, monkeypatch):
    """條件有錯的搜尋不計次數，所以也不能執行：否則從回應時間就能一直試下去。"""
    atlas, svc, key = limited
    k, ran = key("a"), []
    real = svc._limit_text_searches
    monkeypatch.setattr(svc, "_limit_text_searches", lambda *a: ran.append(1) or real(*a))
    for bad in ({"cursor": "e30"}, {"cursor": "???"}, {"sort": "x"}, {"modified_after": "x"}, {"path": "沒有"}):
        with pytest.raises((BadRequest, NotFound)):
            call(svc, "search_files", k, target="t", text="same", **bad)
    assert ran == []
    good = call(svc, "search_files", k, target="t", text="same", limit=1)["next_cursor"]
    call(svc, "search_files", k, target="t", text="same", limit=1, cursor=good)
    with pytest.raises(TooManyRequests):
        call(svc, "search_files", k, target="t", text="same", limit=1, cursor=good)


def test_failed_text_searches_are_counted(limited, monkeypatch):
    """搜尋已經執行、之後才出錯的也算一次。"""
    atlas, svc, key = limited
    k = key("a")
    with monkeypatch.context() as m:
        m.setattr(svc, "_views", lambda *a: 1 / 0)
        for _ in range(2):
            with pytest.raises(ZeroDivisionError):
                call(svc, "search_files", k, target="t", text="same")
    with pytest.raises(TooManyRequests):
        call(svc, "search_files", k, target="t", text="same")


def test_web_accounts_share_the_text_search_limit_except_the_owner(limited):
    """網頁帳號可以給別人使用，而網頁看不到內文；從設定 App 開啟的 local 才是使用者本人。"""
    atlas, svc, key = limited
    with atlas.sf() as s:
        for name in ("alice", "bob"):
            webauth.create_user(s, name, "password-1", ["t"], "clear")
        local = svc.web_open(webauth.create_ticket(s))

    def search(token):
        return svc.invoke("search_files", token, "web", target="t", text="same")

    alice, bob = (svc.web_login(n, "password-1")[0] for n in ("alice", "bob"))
    for _ in range(2):
        search(alice)
    with pytest.raises(TooManyRequests):
        search(alice)
    search(bob)
    for _ in range(4):
        assert search(local)["total"] == 2


# ---- 紀錄大小與數量 -------------------------------------------------------------------


def test_repeated_calls_without_a_key_leave_a_few_small_rows(env):  # noqa: F811
    """沒有 key 的人不能把紀錄寫滿；使用者仍看得到有人在嘗試、大約幾次。"""
    atlas, svc, _ = env
    for i in range(300):
        with pytest.raises(Unauthorized):
            svc.invoke("get_tree", None if i % 2 else f"fa_{i}", "mcp-http", target="目標" * 1000)
    rows = audits(atlas)
    assert len(rows) == 2 and {r.status for r in rows} == {"unauthorized"}
    assert all(75 <= r.params["attempts"] <= 150 and list(r.params) == ["attempts"] for r in rows)


def test_denied_calls_are_written_again_after_the_window(env, monkeypatch):  # noqa: F811
    atlas, svc, _ = env
    monkeypatch.setattr(atlas_module, "DENIED_WINDOW", 0)
    for _ in range(3):
        with pytest.raises(Unauthorized):
            svc.invoke("list_targets", None, "rest")
    assert len(audits(atlas)) == 3


def test_huge_integers_do_not_enlarge_the_audit_log(env):  # noqa: F811
    atlas, svc, key = env
    with pytest.raises(NotFound):
        call(svc, "propose_plan", key("a"), target="t", title="t",
             ops=[{"op": "remove", "source_id": 10**4200 + i} for i in range(1000)])
    [row] = audits(atlas)
    assert len(json.dumps(row.params, ensure_ascii=False)) < 60_000
    assert row.params["ops"][0]["op"] == "remove"


# ---- 白名單 -----------------------------------------------------------------------


def _rename_in_index(atlas, pairs: dict[str, str], case_sensitive: bool) -> None:
    """Windows 建不出只差大小寫或含反斜線的資料夾，直接改索引。"""
    with atlas.sf() as s:
        s.scalar(select(ScanTarget)).case_sensitive = case_sensitive
        for e in s.scalars(select(Entry)):
            for old, new in pairs.items():
                if e.rel_path == old or e.rel_path.startswith(old + "/"):
                    if e.rel_path == old:
                        e.name = new
                    e.rel_path = new + e.rel_path[len(old):]
        s.commit()


@pytest.mark.parametrize("hidden", ["Public", "PUBLİC"])
def test_scope_does_not_include_a_folder_differing_only_in_case(env, hidden):  # noqa: F811
    """設定為不分大小寫的網路資料夾，仍可能同時有只差大小寫的兩個資料夾：只勾選一個就不能看到另一個。
    資料庫與 Python 轉小寫的規則也不同（例如 İ），不能依賴它們。"""
    atlas, svc, key = env
    _rename_in_index(atlas, {"人事資料": hidden}, case_sensitive=False)
    k = key("a", scope={"t": ["public"]})
    names = {i["path"].split("/")[0] for i in pages(svc, k, "search_files", kind="any")}
    assert names == {"public"}
    with pytest.raises(NotFound):
        call(svc, "get_file_info", k, target="t", path=f"{hidden}/併購計畫書.docx")
    both = key("b", scope={"t": ["public", hidden]})
    assert {i["path"].split("/")[0] for i in pages(svc, both, "search_files", kind="any")} == {"public", hidden}


def test_scope_typed_in_another_case_still_works(env):  # noqa: F811
    """命令列輸入的大小寫不一定和磁碟相同；只有一個符合時照舊可用，有兩個時不能猜。"""
    atlas, svc, key = env
    _rename_in_index(atlas, {}, case_sensitive=False)
    k = key("a", scope={"t": ["PUBLIC"]})
    assert call(svc, "search_files", k, target="t")["total"] == 8
    assert call(svc, "list_targets", k)["items"][0]["files"] == 8
    _rename_in_index(atlas, {"人事資料": "Public"}, case_sensitive=False)
    assert call(svc, "search_files", k, target="t")["total"] == 0


def test_scope_keeps_a_backslash_that_is_part_of_the_name(env):  # noqa: F811
    """反斜線在 Linux、macOS 上可以是名稱的一部分：勾選「人事\\薪資」不能變成「人事」底下的「薪資」。"""
    atlas, svc, key = env
    _rename_in_index(atlas, {"public": "人事資料\\薪資"}, case_sensitive=True)
    scope = parse_scope(["t:人事資料\\薪資"], None)
    k = key("a", scope=scope)
    found = pages(svc, k, "search_files")
    assert len(found) == 8 and {i["path"].split("/")[0] for i in found} == {"人事資料\\薪資"}


def test_scope_accepts_backslashes_as_separators(env):  # noqa: F811
    atlas, svc, key = env
    k = key("a", scope=parse_scope(["t:人事資料\\薪資\\"], None))
    assert {i["name"] for i in pages(svc, k, "search_files")} == {"2024.pdf", "notes-acquisition.txt"}
    with pytest.raises(BadRequest):
        parse_scope(["t:a\\..\\b"], None)
