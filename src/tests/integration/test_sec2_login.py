"""網頁登入：cookie 以外的 key、來源與帳號的次數限制、登入過的瀏覽器、服務重新啟動。"""

from __future__ import annotations

import contextlib
import http.server
import json
import threading
from collections import Counter

import pytest
from sqlalchemy import event, select
from starlette.testclient import TestClient

from fileatlas.app import control
from fileatlas.config import WebConfig
from fileatlas.services import webauth
from fileatlas.services.errors import TooManyRequests, Unauthorized
from fileatlas.store.models import WebUser
from fileatlas.web import build_web_app
from tests.integration.test_service import audits, env  # noqa: F401 — env 是 fixture
from tests.integration.test_web_ui import H, PW, _open, _ticket, token_of, web  # noqa: F401 — web 是 fixture

BAD = "wrong-pw"


class Browser:
    """一個瀏覽器：保留 cookie，可以從不同位址連線。"""

    def __init__(self, svc) -> None:  # noqa: ANN001
        self.app, self.cookies = build_web_app(svc, mcp=False), {}

    def login(self, host: str, name: str = "alice", password: str = PW, xff: str | None = None) -> int:
        c = TestClient(self.app, client=(host, 50000), cookies=self.cookies)
        r = c.post("/ui/api/login", json={"username": name, "password": password},
                   headers=H | ({"X-Forwarded-For": xff} if xff else {}))
        self.cookies |= dict(r.cookies)
        return r.status_code


# ---- 只有 cookie 不夠 -------------------------------------------------------


@pytest.mark.parametrize("link", [False, True])
def test_the_cookie_alone_is_not_enough(web, link):  # noqa: F811
    """瀏覽器也會把 cookie 送給 127.0.0.1 其他埠上的程式：它拿到的 cookie 不能查詢，也換不到 key。"""
    atlas, svc, _, user, client = web
    user("alice")
    c = client(None if link else "alice")
    if link:
        assert _open(c, _ticket(atlas)).status_code == 200
    key = c.headers["X-FileAtlas-Key"]
    assert c.get("/ui/api/me").status_code == 200

    other = client()
    other.cookies.set("fa_session", c.cookies["fa_session"], path="/ui")
    assert other.get("/ui/api/me").status_code == other.get("/ui/api/targets").status_code == 401
    for path in ("/ui/", "/ui/open", "/ui/api/me", "/ui/api/logout", "/ui/api/session", "/ui/api/login"):
        for r in (other.get(path), other.post(path, headers=H, json={})):
            assert key not in r.text + str(r.headers), path
    # 只有 cookie 也不能替使用者登出
    assert c.get("/ui/api/me").status_code == 200


def test_the_key_is_not_logged_or_put_in_an_address(web, caplog):  # noqa: F811
    atlas, _, _, user, client = web
    user("alice")
    c = client("alice")
    r = _open(client(), _ticket(atlas))
    c.get("/ui/api/me")
    rows = json.dumps([[a.params, a.error, a.caller] for a in audits(atlas)])
    for secret in (c.headers["X-FileAtlas-Key"], r.text.split('name="fileatlas-key" content="')[1].split('"')[0]):
        assert secret not in rows and secret not in caplog.text and secret not in str(r.headers)


def test_sessions_end_when_the_service_starts_again(web):  # noqa: F811
    """服務停止期間，其他程式可能佔用同一個埠，收到頁面送出的 cookie 與 key。"""
    atlas, svc, _, user, client = web
    user("alice")
    c, waiting = client("alice"), _ticket(atlas)
    assert c.get("/ui/api/me").status_code == 200
    svc.end_web_sessions()
    assert c.get("/ui/api/me").status_code == 401
    assert _open(client(), waiting).status_code == 200  # 還沒用的連結不受影響


def test_browsing_counts_as_activity_but_a_failed_request_does_not(web):  # noqa: F811
    _, svc, _, user, client = web
    user("alice")
    c, seen = client("alice"), []
    svc.on_activity = lambda: seen.append(1)
    client().get("/ui/api/targets")
    assert not seen
    c.get("/ui/api/targets")
    assert seen


# ---- 次數限制 ---------------------------------------------------------------


def test_a_header_from_the_visitor_never_loosens_the_limit(web):  # noqa: F811
    _, svc, _, user, _ = web
    user("alice")
    b = Browser(svc)
    assert [b.login("192.0.2.7", password=BAD, xff=f"198.51.100.{i}") for i in range(5)] == [401] * 3 + [429] * 2
    assert b.login("192.0.2.7", password=BAD) == 429
    assert b.login("192.0.2.7", password=BAD, xff="192.0.2.7") == 429


def test_changing_the_forwarded_address_does_not_give_unlimited_attempts(web, monkeypatch):  # noqa: F811
    """uvicorn 預設相信本機送來的 X-Forwarded-For：本機的程式每次都能換一個位址（或不是位址的文字）。"""
    atlas, svc, _, user, _ = web
    user("alice")
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    b = Browser(svc)
    codes = [b.login(h, password=BAD, xff=h) for h in [f"198.51.100.{i}" for i in range(20)] + ["junk"] * 5]
    assert Counter(codes) == {401: 3 * webauth.FORWARDED_FACTOR, 429: 25 - 3 * webauth.FORWARDED_FACTOR}
    with atlas.sf() as s:
        assert not webauth.is_locked(s.scalar(select(WebUser)))
    assert Browser(svc).login("192.0.2.9") == 200  # 不經過代理的人不受影響


def test_visitors_of_a_configured_proxy_are_counted_separately(web, monkeypatch):  # noqa: F811
    _, svc, _, user, _ = web
    user("alice")
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "172.18.0.1")
    for i in range(3 * webauth.FORWARDED_FACTOR):
        assert Browser(svc).login(f"198.51.100.{i}", "nobody", BAD, xff=f"198.51.100.{i}") == 401
    assert Browser(svc).login("198.51.100.99", xff="198.51.100.99") == 200


def test_a_shared_address_is_slowed_down_not_closed(web, monkeypatch):  # noqa: F811
    """本機、Docker 與代理後面的人都是同一個位址：每隔一段時間仍要能再試，長期平均不超過原本的次數。"""
    _, svc, _, user, _ = web  # 15 分鐘 3 次
    user("alice")
    b, clock = Browser(svc), [1000.0]
    monkeypatch.setattr(webauth.time, "monotonic", lambda: clock[0])
    assert [b.login("127.0.0.1", "x", BAD) for _ in range(4)] == [401] * 3 + [429]
    clock[0] += 5 * 60 - 1
    assert Browser(svc).login("127.0.0.1") == 429
    clock[0] += 2
    assert Browser(svc).login("127.0.0.1") == 200
    limiter, tried = webauth.LoginLimiter(), 0
    for _ in range(24 * 60):
        clock[0] += 60
        with contextlib.suppress(Unauthorized, TooManyRequests), limiter.attempt(svc.web, {"127.0.0.1": 3}):
            tried += 1
            raise Unauthorized("x")
    assert 24 * 4 * 3 <= tried <= 24 * 4 * 3 + 3


def test_a_browser_that_signed_in_before_is_not_locked_out_by_others(web):  # noqa: F811
    atlas, svc, _, user, _ = web
    user("alice")
    user("bob")
    mine = Browser(svc)
    assert mine.login("127.0.0.1") == 200
    others = Browser(svc)
    assert [others.login("127.0.0.1", password=BAD) for _ in range(4)] == [401] * 3 + [429]
    for i in range(3 * webauth.ACCOUNT_FACTOR):  # 再從許多位址猜，帳號也暫停
        others.login(f"192.0.2.{i}", password=BAD)
    with atlas.sf() as s:
        assert webauth.is_locked(s.scalar(select(WebUser).where(WebUser.name == "alice")))
    assert others.login("192.0.2.200") == 401
    assert mine.login("127.0.0.1") == 200
    with atlas.sf() as s:  # 本人登入不解除暫停：別人還在猜
        assert webauth.is_locked(s.scalar(select(WebUser).where(WebUser.name == "alice")))
    assert mine.login("127.0.0.1", "bob") == 429  # 只對登入過的那個帳號有效


def test_a_remembered_browser_has_its_own_limit_and_still_needs_the_password(web):  # noqa: F811
    atlas, svc, _, user, _ = web
    user("alice")
    b = Browser(svc)
    assert b.login("127.0.0.1") == 200
    before = b.cookies["fa_browser"]
    assert b.login("127.0.0.1") == 200 and b.cookies["fa_browser"] == before  # 沿用，次數不會重新計算
    assert [b.login(f"192.0.2.{i}", password=BAD) for i in range(5)] == [401] * 3 + [429] * 2
    with atlas.sf() as s:
        webauth.set_password(s, "alice", "another password")
        assert not webauth.is_known_browser(s, "alice", before)
        for value in ("", "x", "x.y", before[:-1], "é.é"):
            assert not webauth.is_known_browser(s, "alice", value)


@pytest.mark.parametrize("state", ["active", "disabled", "no_password"])
def test_checking_a_remembered_browser_does_the_same_work_for_every_name(web, monkeypatch, state):  # noqa: F811
    """這項檢查在次數限制之前，可以無限次重試：查詢、計算的次數或長度只要不同，就能從時間看出帳號是否存在。"""
    atlas, svc, _, user, _ = web
    user("alice")
    with atlas.sf() as s:
        row = s.scalar(select(WebUser).where(WebUser.name == "alice"))
        if state == "disabled":
            webauth.set_disabled(s, "alice", True)
        elif state == "no_password":
            row.password_hash = webauth.NO_PASSWORD
            s.commit()
    work = []
    real = webauth.hmac.new
    monkeypatch.setattr(webauth.hmac, "new", lambda key, msg, algo: work.append((len(key), len(msg))) or real(key, msg, algo))

    def executed(_conn, _cur, sql, params, _ctx, _many):  # noqa: ANN001
        work.append((sql, len(params)))

    def check(name: str, value: str) -> list:
        work.clear()
        with atlas.sf() as s:
            assert not webauth.is_known_browser(s, name, value)
            assert not list(s.identity_map)  # 讀出整列、建立物件也要時間
        return list(work)

    event.listen(atlas.engine, "before_cursor_execute", executed)
    try:
        forged = f"{'n' * 22}.{'0' * 64}"
        assert check("alice", forged) == check("nobody", forged) != []
        # 長度由對方決定的話，計算時間的差別可以放大；格式不對的不必查就知道不是
        for value in ("n" * 50_000 + "." + "0" * 64, "x.y", forged + "0", forged.upper().replace("N", "é")):
            assert check("alice", value) == check("nobody", value) == []
    finally:
        event.remove(atlas.engine, "before_cursor_execute", executed)


def test_parallel_logins_cannot_exceed_the_limit(web):  # noqa: F811
    """檢查次數與計算雜湊之間有空檔的話，同時送出的登入全部都會通過檢查。"""
    _, svc, _, user, _ = web
    user("alice")
    svc.web = WebConfig(max_failed_logins=1)
    started = threading.Barrier(8)
    results = []

    def go() -> None:
        started.wait()
        try:
            svc.web_login("alice", BAD, "192.0.2.7")
        except (Unauthorized, TooManyRequests) as exc:
            results.append(type(exc))

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert Counter(results) == {Unauthorized: 1, TooManyRequests: 7}


def test_one_address_cannot_take_every_login_slot():
    """佔住所有名額就沒有人能登入：超過自己次數的要求在取得名額之前就拒絕。"""
    limiter, held = webauth.LoginLimiter(), []
    cfg = WebConfig()
    for _ in range(20):
        ctx = limiter.attempt(cfg, webauth.login_limits(cfg, "192.0.2.7", False))
        try:
            ctx.__enter__()
        except TooManyRequests:
            continue
        held.append(ctx)
    assert len(held) == cfg.max_failed_logins < webauth.MAX_PENDING_LOGINS
    for ctx in held:  # 沒有失敗：全部退回
        ctx.__exit__(None, None, None)
    with limiter.attempt(cfg, {"192.0.2.7": 5}):
        pass


def test_one_address_cannot_lock_an_account_by_itself(web, monkeypatch):  # noqa: F811
    """帳號的失敗次數只在同一段時間內累計：一個位址每次都在限制內，試再久也不會讓帳號暫停。"""
    atlas, svc, _, user, _ = web
    user("alice")
    start, real = webauth.utcnow(), webauth.timedelta
    clock = [0.0]
    monkeypatch.setattr(webauth.time, "monotonic", lambda: 1000.0 + clock[0])
    monkeypatch.setattr(webauth, "utcnow", lambda: start + real(seconds=clock[0]))
    for _ in range(3 + 3 * webauth.ACCOUNT_FACTOR):
        with pytest.raises(Unauthorized):
            svc.web_login("alice", BAD, "192.0.2.7")
        with atlas.sf() as s:
            assert not webauth.is_locked(s.scalar(select(WebUser)), webauth.utcnow())
        clock[0] += 5 * 60 + 1


@pytest.mark.parametrize("state", ["unknown", "locked", "disabled", "local"])
def test_every_failed_login_writes_the_database_the_same_way(web, state):  # noqa: F811
    """只有帳號存在時才多寫一次的話，從回應時間能看出哪些帳號存在。"""
    atlas, svc, _, user, _ = web
    user("alice")
    user("other")
    with atlas.sf() as s:
        webauth.create_ticket(s)
        row = s.scalar(select(WebUser).where(WebUser.name == "other"))
        row.locked_until = webauth.utcnow() + webauth.timedelta(minutes=9) if state == "locked" else None
        row.disabled_at = webauth.utcnow() if state == "disabled" else None
        s.commit()
    seen: list[tuple[str, int]] = []

    def record(_conn, cursor, statement, *_a) -> None:  # noqa: ANN001
        seen.append((statement.split()[0], cursor.rowcount if statement.startswith("UPDATE") else 0))

    def trace(name: str) -> list[tuple[str, int]]:
        seen.clear()
        with pytest.raises(Unauthorized):
            svc.web_login(name, BAD, f"192.0.2.{len(name)}")
        return list(seen)

    event.listen(atlas.engine, "after_cursor_execute", record)
    try:
        normal = trace("alice")
        other = trace({"unknown": "ghost"}.get(state, "local" if state == "local" else "other"))
    finally:
        event.remove(atlas.engine, "after_cursor_execute", record)
    assert normal == other and ("UPDATE", 1) in normal
    with atlas.sf() as s:  # 照原值寫回，不影響其他帳號
        assert dict(s.execute(select(WebUser.name, WebUser.failed_logins)).all()) == {"alice": 1, "other": 0, "local": 0}


# ---- 設定 App 確認服務 -------------------------------------------------------


def test_the_settings_app_does_not_follow_redirects(monkeypatch):
    """跟著轉址就變成在問別的位址，答案不能代表 127.0.0.1 這個埠上的程式。"""
    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            asked.append(self.path)
            if self.path.startswith("/moved"):
                body = b'{"proof": "abc", "status": "ok", "version": "1"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(302)
                self.send_header("Location", "/moved")
                self.send_header("Content-Length", "0")
                self.end_headers()

        def log_message(self, *_a) -> None:  # noqa: ANN002
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        assert control.ask_proof(port, 1, "n" * 16) is None and control.probe(port) is None
        assert not [p for p in asked if p.startswith("/moved")]
    finally:
        server.shutdown()
        server.server_close()
