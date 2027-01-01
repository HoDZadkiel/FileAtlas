"""存取控制與服務入口：登入、Host 檢查、metrics、白名單、masked 路徑、查詢用量。"""

from __future__ import annotations

import json
import os
import socket
import stat
import threading
from datetime import timedelta

import pytest
from sqlalchemy import event, select, update
from starlette.testclient import TestClient

from fileatlas.config import WebConfig
from fileatlas.metrics import register_db_collector
from fileatlas.services import atlas as atlas_module
from fileatlas.services import webauth
from fileatlas.services.auth import create_key, edit_key
from fileatlas.services.errors import BadRequest, NotFound, TooManyRequests, Unauthorized
from fileatlas.store.db import create_db_engine
from fileatlas.store.models import ApiKey, AuditLog, Entry, ScanTarget, WebSession, WebUser, utcnow
from fileatlas.web import build_metrics_app
from tests.conftest import write_file
from tests.integration.test_service import audits, call, env  # noqa: F401 — env 是 fixture
from tests.integration.test_web_ui import H, PW, web  # noqa: F401 — web 是 fixture


def _add_target(s, name: str) -> ScanTarget:
    row = s.scalar(select(ScanTarget))
    t = ScanTarget(**{c.name: getattr(row, c.name) for c in ScanTarget.__table__.columns if c.name not in ("id", "name")},
                   name=name)
    s.add(t)
    s.flush()
    return t


# ---- 登入 ------------------------------------------------------------------


@pytest.mark.parametrize("state", ["wrong", "locked", "disabled", "no-password", "unknown"])
def test_every_failed_login_computes_exactly_one_hash(web, monkeypatch, state):  # noqa: F811
    """少算一次就快很多，從回應時間能看出帳號是否存在、是否被暫停。"""
    atlas, svc, _, user, _ = web
    user("amy")
    with atlas.sf() as s:
        row = s.scalar(select(WebUser))
        if state == "locked":
            row.locked_until = utcnow() + timedelta(minutes=9)
        elif state == "disabled":
            row.disabled_at = utcnow()
        elif state == "no-password":
            row.password_hash = webauth.NO_PASSWORD
        s.commit()
    done, real = [], webauth.hashlib.scrypt
    monkeypatch.setattr(webauth.hashlib, "scrypt", lambda *a, **k: done.append(1) or real(*a, **k))
    with pytest.raises(Unauthorized):
        svc.web_login("nobody" if state == "unknown" else "amy", "wrong password")
    assert len(done) == 1


def test_parallel_wrong_passwords_are_all_counted(web):  # noqa: F811
    """同時送出的錯誤密碼只算到一部分的話，暫停登入前能多猜很多次。"""
    atlas, svc, _, user, _ = web
    user("amy")
    svc.web = WebConfig(max_failed_logins=1000)

    def go():
        with pytest.raises(Unauthorized):
            svc.web_login("amy", "wrong password")

    n = webauth.MAX_PENDING_LOGINS
    threads = [threading.Thread(target=go) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with atlas.sf() as s:
        assert s.scalar(select(WebUser.failed_logins)) == n


@pytest.mark.parametrize("change", ["password", "disable", "lock"])
def test_a_login_in_progress_does_not_survive_a_change_to_the_account(web, monkeypatch, change):  # noqa: F811
    """改密碼是為了讓知道舊密碼的人進不來：檢查密碼的期間改掉的，也不能登入。"""
    atlas, svc, _, user, _ = web
    user("amy")
    real = webauth.verify_password

    def verify(password, stored):
        ok = real(password, stored)
        with atlas.sf() as s:
            if change == "password":
                webauth.set_password(s, "amy", "a new password")
            elif change == "disable":
                webauth.set_disabled(s, "amy", True)
            else:
                s.execute(update(WebUser).values(locked_until=utcnow() + timedelta(minutes=9)))
                s.commit()
        return ok

    monkeypatch.setattr(webauth, "verify_password", verify)
    with pytest.raises(Unauthorized):
        svc.web_login("amy", PW)
    with atlas.sf() as s:
        assert s.scalar(select(WebSession)) is None


def test_no_database_connection_is_held_while_hashing(web, monkeypatch):  # noqa: F811
    """REST、MCP 與掃描共用同一組連線：等待雜湊的登入不能佔住它們。"""
    atlas, svc, _, user, _ = web
    user("amy")
    pool, real, seen = atlas.engine.pool, webauth.verify_password, []
    monkeypatch.setattr(webauth, "verify_password", lambda *a: seen.append(pool.checkedout()) or real(*a))
    svc.web_login("amy", PW)
    assert seen == [0]


def test_excess_logins_are_refused_without_hashing_or_logging(web):  # noqa: F811
    atlas, svc, _, user, client = web
    user("amy")
    c = client()
    before = len(audits(atlas))
    for _ in range(webauth.MAX_PENDING_LOGINS):
        assert webauth.LOGIN_SLOTS.acquire(blocking=False)
    try:
        r = c.post("/ui/api/login", json={"username": "amy", "password": PW}, headers=H)
    finally:
        for _ in range(webauth.MAX_PENDING_LOGINS):
            webauth.LOGIN_SLOTS.release()
    assert r.status_code == 429 and len(audits(atlas)) == before
    with pytest.raises(TooManyRequests), webauth.login_slot():
        raise TooManyRequests("失敗也要釋出名額")
    assert c.post("/ui/api/login", json={"username": "amy", "password": PW}, headers=H).status_code == 200


# ---- HTTP 入口 --------------------------------------------------------------


def _get(c: TestClient, path: str, **headers: str) -> int:
    return c.get(path, headers=headers, follow_redirects=False).status_code


def test_local_addresses_and_names_are_accepted(web):  # noqa: F811
    c = web[4]()
    name = socket.gethostname()
    for host in ("127.0.0.1:8765", "localhost:8765", "app.localhost", "192.168.1.5:8765", "[::1]:8765", f"{name}:8765",
                 name.upper(), f"{name.partition('.')[0]}.local:8765"):
        assert _get(c, "/healthz", Host=host) == 200 and _get(c, "/ui/", Host=host) == 200, host


def test_a_website_cannot_reach_the_service_through_its_own_name(web):  # noqa: F811
    """網站把自己的網域改指到 127.0.0.1 後，瀏覽器會當成同一個網站：只能靠 Host 分辨。"""
    c = web[4]()
    for path in ("/metrics", "/healthz", "/ui/", "/targets"):
        assert _get(c, path, Host="evil.example:8765") == 403, path
    r = c.post("/ui/api/login", json={"username": "a", "password": "b"},
               headers={**H, "Host": "evil.example", "Authorization": "Bearer x"})  # 網頁程式可以自己加這個標頭
    assert r.status_code == 403


def test_reverse_proxy_with_a_public_name_still_works(web):  # noqa: F811
    _, svc, key, _, client = web
    c = client()
    # agent 帶 API key；瀏覽器經 HTTPS 才會送 Sec-Fetch-Site，網頁程式不能自己加
    assert _get(c, "/targets", Host="atlas.example.com", Authorization=f"Bearer {key('p')}") == 200
    assert _get(c, "/ui/", Host="atlas.example.com", **{"Sec-Fetch-Site": "none"}) == 200
    svc.web = WebConfig(allowed_hosts=["Atlas.example.com"])
    c = client()
    assert _get(c, "/healthz", Host="atlas.example.com:443") == 200
    assert _get(c, "/healthz", Host="other.example.com") == 403


def test_api_docs_page_is_not_served(web):  # noqa: F811
    """/docs 從 CDN 載入程式，和登入後的網頁同一個來源。"""
    c = web[4]()
    assert _get(c, "/docs") == 404 and _get(c, "/redoc") == 404


def test_metrics_name_the_targets_only_for_an_unrestricted_key(web):  # noqa: F811
    """只能看部分資料夾的 key 不能從 /metrics 得知其他資料夾；沒有 key 的人也一樣。"""
    atlas, svc, key, _, client = web
    register_db_collector(atlas.sf)
    for c in (client(), TestClient(build_metrics_app(svc))):  # 後者是只啟動 worker 時的 /metrics
        n = len(audits(atlas))

        def named(k: str | None, c=c) -> bool:
            r = c.get("/metrics", headers={"Authorization": f"Bearer {k}"} if k else {})
            assert r.status_code == 200 and "fileatlas_plans" in r.text
            return 'target="t"' in r.text

        i = "a" if n == 0 else "b"
        assert named(key(f"all-{i}"))
        assert not named(None) and not named("fa_wrong")
        assert not named(key(f"one-{i}", targets=["t"])) and not named(key(f"scope-{i}", scope={"t": ["public"]}))
        svc.invoke("list_targets", key(f"x-{i}"), "rest")


def test_metrics_do_not_block_the_event_loop(web, monkeypatch):  # noqa: F811
    from fileatlas import web as web_module

    seen = []
    monkeypatch.setattr(web_module, "render", lambda *_: seen.append(threading.current_thread().name) or b"")

    async def _loop_thread(_request):
        from starlette.responses import PlainTextResponse
        return PlainTextResponse(threading.current_thread().name)

    app = build_metrics_app(web[1])
    app.add_route("/loop", _loop_thread)
    with TestClient(app) as c:
        loop = c.get("/loop").text
        c.get("/metrics")
    assert seen and seen[0] != loop


# ---- 白名單 -----------------------------------------------------------------


def test_keys_cannot_name_an_unknown_target(env):  # noqa: F811
    """打錯名稱時若照樣建立，沒有列到的 target 等於不限制，key 反而看得到全部。"""
    atlas, _, key = env
    with atlas.sf() as s:
        for targets, scope in ((None, {"tt": ["public"]}), (["tt"], None), (["t", "tt"], None)):
            with pytest.raises(BadRequest, match="tt"):
                create_key(s, "typo", targets, "observe", "clear", False, scope=scope)
        assert s.scalar(select(ApiKey)) is None
        create_key(s, "ok", None, "observe", "clear", False, scope={"t": ["public"]})
        with pytest.raises(BadRequest, match="tt"):
            edit_key(s, "ok", scope={"tt": ["public"]})
    with atlas.sf() as s:
        assert s.scalar(select(ApiKey.scope)) == {"t": ["public"]}


def test_existing_scope_for_an_unknown_target_denies_the_others(env):  # noqa: F811
    atlas, svc, key = env
    k = key("old")
    with atlas.sf() as s:
        s.execute(update(ApiKey).values(scope={"tt": ["public"]}))
        s.commit()
    assert call(svc, "list_targets", k)["items"] == []
    with pytest.raises(NotFound):
        call(svc, "get_tree", k, target="t")
    with atlas.sf() as s:  # 名稱對的項目照常可用
        s.execute(update(ApiKey).values(scope={"tt": ["x"], "t": ["public"]}))
        s.commit()
    assert [c["name"] for c in call(svc, "get_tree", k, target="t")["tree"]["children"]] == ["public"]


def test_parent_folders_do_not_show_when_something_outside_changed(env):  # noqa: F811
    atlas, svc, key = env
    k = key("pay", scope={"t": ["人事資料/薪資"]})
    for path in ("", "人事資料"):
        info = call(svc, "get_file_info", k, target="t", path=path)["entry"]
        assert info["modified"] is None and info["created"] is None
        assert call(svc, "get_tree", k, target="t", path=path, depth=0)["tree"]["modified"] is None
    assert call(svc, "get_file_info", k, target="t", path="人事資料/薪資")["entry"]["modified"]


# ---- masked、實際位置與重用的 id ------------------------------------------------


def test_reused_id_does_not_reach_another_target(env):  # noqa: F811
    """SQLite 會把刪除後的 id 給下一個新增的項目，它可能屬於另一個 target；變更歷史仍留著。"""
    atlas, svc, key = env
    old = atlas.entry("public/img0.jpg")
    os.remove(atlas.root / "public" / "img0.jpg")
    atlas.scan()
    with atlas.sf() as s:
        t = _add_target(s, "other")
        s.add(Entry(id=old.id, target_id=t.id, kind="file", rel_path="zz/q.jpg", name="q.jpg", depth=2, size=1,
                    mtime_ns=1, ext="jpg"))
        s.commit()
    new = call(svc, "get_file_info", key("o", targets=["other"]), target="other", id=old.id)["entry"]
    assert new["recent_changes"] == []
    for display in ("masked", "clear"):
        items = call(svc, "get_changes", key(display, targets=["t"], display=display), target="t")["items"]
        assert "q.jpg" not in json.dumps(items) and any(i["change"] == "deleted" for i in items)


def _many(atlas, n: int) -> None:
    with atlas.sf() as s:
        folder = atlas.entry("public")
        s.connection().execute(Entry.__table__.insert(), [
            {"target_id": folder.target_id, "parent_id": folder.id, "kind": "file", "rel_path": f"public/f{i:06}.dat",
             "name": f"f{i:06}.dat", "depth": 2, "size": i, "mtime_ns": 1, "ext": "dat"} for i in range(n)])
        s.commit()


def test_masked_paths_in_one_call_read_the_folder_once(env):  # noqa: F811
    """一份計畫最多 1000 個路徑：每個都重新計算整個資料夾的假名，會讓服務停住很久。"""
    atlas, svc, key = env
    _many(atlas, 50)
    k = key("m", display="masked", mode="organize")
    atlas.reconfigure(max_mode="organize")
    with atlas.sf() as s:
        ids = list(s.scalars(select(Entry.id).where(Entry.ext == "dat").order_by(Entry.id.desc()).limit(20)))
    paths = [call(svc, "get_file_info", k, target="t", id=i)["entry"]["path"] for i in ids]
    count, real = [], svc._masker.name
    svc._masker.name = lambda *a: count.append(1) or real(*a)
    ops = [{"op": "rename", "source": p, "template": "x{seq:03d}{ext}"} for p in paths]
    call(svc, "propose_plan", k, target="t", title="t", ops=ops)
    assert len(count) < 400  # 每個路徑重算一次會超過 1000


def test_masked_lookup_finds_every_kind_of_entry(env):  # noqa: F811
    atlas, svc, key = env
    write_file(atlas.root / "public" / "noext")
    atlas.scan()
    k = key("m", display="masked")
    for i in call(svc, "search_files", k, target="t", kind="any", limit=200)["items"]:
        assert call(svc, "get_file_info", k, target="t", path=i["path"])["entry"]["id"] == i["id"]


# ---- 查詢用量 ----------------------------------------------------------------


def test_search_words_have_a_length_limit(env):  # noqa: F811
    atlas, svc, key = env
    atlas.reconfigure(content_index=True)
    k = key("a")
    for field in ("name_contains", "text", "ext", "mime_prefix", "tag"):
        call(svc, "search_files", k, target="t", **{field: "x" * 255})
        with pytest.raises(BadRequest):
            call(svc, "search_files", k, target="t", **{field: "x" * 256})


def test_tree_has_a_total_limit(env, monkeypatch):  # noqa: F811
    atlas, svc, key = env
    k = key("a")
    full = call(svc, "get_tree", k, target="t", depth=6)
    assert "truncated" not in full
    monkeypatch.setattr(atlas_module, "MAX_TREE_NODES", 6)
    res = call(svc, "get_tree", k, target="t", depth=6)
    assert res["count"] == 6 and res["truncated"] is True

    def total(n: dict) -> int:  # 沒列出的要算進 more，不能無聲消失
        return 1 + sum(total(c) for c in n.get("children", [])) + n.get("more", {}).get("count", 0)

    assert res["tree"]["name"] == full["tree"]["name"] and total(res["tree"]) >= 6
    assert [c["name"] for c in res["tree"]["children"]] == [c["name"] for c in full["tree"]["children"]]


def test_tree_reads_only_the_children_it_shows(env):  # noqa: F811
    atlas, svc, key = env
    _many(atlas, 300)
    loaded = []
    k = key("a")
    event.listen(Entry, "load", listener := lambda *_: loaded.append(1))
    try:
        tree = call(svc, "get_tree", k, target="t", path="public", depth=1, max_children=2)["tree"]
    finally:
        event.remove(Entry, "load", listener)
    assert len(loaded) < 10
    assert [c["name"] for c in tree["children"]] == ["f000299.dat", "f000298.dat"]
    assert tree["more"]["count"] == 8 + 300 - 2
    assert tree["more"]["size"] == sum(range(298)) + atlas.entry("public").subtree_size


def test_text_searches_are_limited_per_key(env, monkeypatch):  # noqa: F811
    """內文搜尋回答「有沒有這段文字」：不限次數就能一個字一個字試出整份內容，等於讀到檔案內容。"""
    atlas, svc, key = env
    monkeypatch.setattr(atlas_module, "TEXT_SEARCH_LIMITS", ((timedelta(minutes=10), 3), (timedelta(days=1), 5)))
    atlas.reconfigure(content_index=True)
    k, other = key("a"), key("b")
    page = call(svc, "search_files", k, target="t", limit=1)["next_cursor"]
    for _ in range(3):
        call(svc, "search_files", k, target="t", text="預算")
    for more in ({"cursor": page}, {"path": "public"}):  # 帶 cursor 或換資料夾都不能繞過
        with pytest.raises(TooManyRequests):
            call(svc, "search_files", k, target="t", text="預算", **more)
    call(svc, "search_files", k, target="t", name_contains="img")  # 其他搜尋不受影響
    call(svc, "search_files", other, target="t", text="預算")
    with atlas.sf() as s:  # 十分鐘後又可以查，但一天的總數仍有上限
        s.execute(update(AuditLog).values(ts=utcnow() - timedelta(minutes=11)))
        s.commit()
    for _ in range(2):
        call(svc, "search_files", k, target="t", text="預算")
    with pytest.raises(TooManyRequests):
        call(svc, "search_files", k, target="t", text="預算")


# ---- 檔案權限 ----------------------------------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="Windows 的使用者資料目錄本來就只有本人能讀")
def test_database_files_are_private(tmp_path):
    """索引含檔名與內文：同一台電腦的其他帳號不能直接讀資料庫。"""
    path = tmp_path / "new" / "atlas.db"
    for existing in (False, True):
        if existing:  # 舊版建立的檔案也要收緊
            for p in path.parent.iterdir():
                p.chmod(0o644)
        engine = create_db_engine(f"sqlite:///{path}")
        with engine.connect() as conn:
            conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS x (a)")
            conn.exec_driver_sql("INSERT INTO x VALUES (1)")
            conn.commit()
            files = list(path.parent.iterdir())
            assert len(files) == 3  # .db、-wal、-shm
            assert [stat.S_IMODE(p.stat().st_mode) & 0o077 for p in files] == [0, 0, 0]
        engine.dispose()
