"""M8／M9 唯讀網頁介面（D30、D31）：帳密登入、session、唯讀限制、masking、audit。"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from typer.testing import CliRunner

from fileatlas.cli import app as cli_app
from fileatlas.config import WebConfig
from fileatlas.services import webauth
from fileatlas.services.atlas import AtlasService
from fileatlas.ui import app as ui_app
from fileatlas.services.errors import BadRequest, Forbidden, Unauthorized
from fileatlas.services.masking import Masker
from fileatlas.store.models import WebSession, WebUser, utcnow
from fileatlas.web import build_web_app
from tests.integration.test_service import SECRETS, audits, env  # noqa: F401 — env 是 fixture

PW = "correct horse"
H = {"X-FileAtlas": "1"}


@pytest.fixture
def web(env):  # noqa: F811
    atlas, _, key = env
    svc = AtlasService(atlas.sf, Masker(b"k" * 32), WebConfig(max_failed_logins=3, lockout_minutes=15))

    def user(name, display="clear", targets=None):
        with atlas.sf() as s:
            webauth.create_user(s, name, PW, targets, display)

    def client(name=None):
        c = TestClient(build_web_app(svc, rest=True, mcp=False))
        if name:
            r = c.post("/ui/api/login", json={"username": name, "password": PW}, headers=H)
            assert r.status_code == 200, r.text
        return c

    return atlas, svc, key, user, client


def token_of(c: TestClient) -> str:
    return c.cookies.get("fa_session")


# ---- 靜態頁面與安全標頭 ----------------------------------------------------


# 產物中允許出現的網址：SVG / MathML 命名空間與 Vue 錯誤訊息的說明連結（字串，不會被載入）
ALLOWED_URLS = {
    "http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink", "http://www.w3.org/1998/Math/MathML",
    "https://vuejs.org/error-reference/",
}


def _asset_refs(html: str) -> list[str]:
    return re.findall(r'(?:src|href)="\./(assets/[^"]+)"', html)


def test_static_pages_are_served_with_security_headers(web):
    *_, client = web
    c = client()
    r = c.get("/ui", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/ui/"
    page = c.get("/ui/")
    assert page.status_code == 200 and "FileAtlas" in page.text
    csp = page.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["cache-control"] == "no-store"


def test_built_assets_are_served_and_cacheable(web):
    """M9（D31）：index.html 引用的 assets 都存在、可長期快取，且沒有 inline script 與外部資源。"""
    *_, client = web
    c = client()
    html = c.get("/ui/").text
    refs = _asset_refs(html)
    assert any(r.endswith(".js") for r in refs) and any(r.endswith(".css") for r in refs)
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)  # 沒有 inline script（CSP 不放寬）
    assert "style=" not in html
    for ref in refs:
        r = c.get(f"/ui/{ref}")
        assert r.status_code == 200, ref
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/ui/assets/nope.js").headers["cache-control"] == "no-store"
    # 所有產物（含延遲載入的 chunk）都不引用外部網址
    static = Path(ui_app.__file__).parent / "static"
    # repo 規定產物用 LF；混入 CRLF 時乾淨的副本會一直顯示已修改，release.py 就拒絕發行
    assert b"\r" not in (static / "index.html").read_bytes()
    found = set()
    for f in list((static / "assets").iterdir()) + [static / "index.html"]:
        found |= set(re.findall(r"https?://[\w.-]+(?:/[\w./-]*)?", f.read_text(encoding="utf-8")))
    assert found <= ALLOWED_URLS, found - ALLOWED_URLS
    assert not (static / "app.js").exists() and not (static / "app.css").exists()  # M8 檔案已由建置產物取代


def test_api_requires_login(web):
    *_, client = web
    c = client()
    for path in ("/ui/api/me", "/ui/api/targets", "/ui/api/targets/t/tree"):
        assert c.get(path).status_code == 401
    c.cookies.set("fa_session", "forged", path="/ui")
    assert c.get("/ui/api/targets").status_code == 401


# ---- 登入 / 登出 ----------------------------------------------------------


def test_login_sets_httponly_strict_cookie_and_is_audited(web):
    atlas, _, _, user, client = web
    user("alice")
    c = client()
    r = c.post("/ui/api/login", json={"username": "alice", "password": PW}, headers=H)
    assert r.status_code == 200 and r.json() == {"user": "alice", "display": "clear"}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/ui" in cookie
    assert c.get("/ui/api/me").json()["user"] == "alice"
    assert c.get("/ui/api/targets").json()["items"][0]["name"] == "t"
    rows = [a for a in audits(atlas) if a.interface == "web"]
    assert [(a.tool, a.caller, a.status) for a in rows] == [
        ("web.login", "alice", "ok"), ("whoami", "alice", "ok"), ("list_targets", "alice", "ok")]
    assert all(a.api_key_id is None for a in rows)
    assert PW not in json.dumps([a.params for a in rows], ensure_ascii=False)  # 密碼不進 audit


def test_login_requires_csrf_header(web):
    *_, user, client = web
    user("alice")
    r = client().post("/ui/api/login", json={"username": "alice", "password": PW})
    assert r.status_code == 403


def test_wrong_password_and_unknown_user_get_the_same_error(web):
    atlas, *_, user, client = web
    user("alice")
    c = client()
    bad = c.post("/ui/api/login", json={"username": "alice", "password": "nope-nope"}, headers=H)
    ghost = c.post("/ui/api/login", json={"username": "ghost", "password": PW}, headers=H)
    assert bad.status_code == ghost.status_code == 401
    assert bad.json() == ghost.json()
    assert "fa_session" not in c.cookies
    assert [a.status for a in audits(atlas) if a.tool == "web.login"] == ["unauthorized", "unauthorized"]


def test_repeated_failures_lock_the_account(web):
    atlas, *_, user, client = web
    user("alice")
    c = client()
    for _ in range(3):
        assert c.post("/ui/api/login", json={"username": "alice", "password": "wrong-pw"}, headers=H).status_code == 401
    # 暫停期間連正確密碼也不行
    assert c.post("/ui/api/login", json={"username": "alice", "password": PW}, headers=H).status_code == 401
    with atlas.sf() as s:
        assert webauth.is_locked(s.scalar(select(WebUser).where(WebUser.name == "alice")))
        webauth.unlock(s, "alice")
    assert c.post("/ui/api/login", json={"username": "alice", "password": PW}, headers=H).status_code == 200


def _login_from(svc, host, name="alice", password=PW, **headers):  # noqa: ANN001, ANN202
    c = TestClient(build_web_app(svc, rest=True, mcp=False), client=(host, 50000))
    return c.post("/ui/api/login", json={"username": name, "password": password}, headers={**H, **headers}).status_code


def test_an_address_with_too_many_failures_is_blocked_but_the_account_stays_usable(web, monkeypatch):
    """只鎖帳號的話，任何人故意輸錯幾次就能讓本人不能登入。"""
    atlas, svc, _, user, _ = web
    user("alice")
    assert [_login_from(svc, "192.0.2.7", n, "wrong-pw") for n in ("alice", "bob", "alice")] == [401] * 3  # 換帳號也算
    hashed = []
    monkeypatch.setattr(webauth, "verify_password", lambda *a, _real=webauth.verify_password: hashed.append(1) or _real(*a))
    assert _login_from(svc, "192.0.2.7") == 429 and not hashed  # 密碼正確也不行，而且不再計算雜湊
    assert _login_from(svc, "::ffff:192.0.2.7") == 429
    assert _login_from(svc, "192.0.2.8") == 200  # 本人從別的位址照常登入
    assert [a.params["source"] for a in audits(atlas) if a.tool == "web.login"] == ["192.0.2.7"] * 3 + ["192.0.2.8"]
    now = webauth.time.monotonic()
    monkeypatch.setattr(webauth.time, "monotonic", lambda: now + 15 * 60 + 1)
    assert _login_from(svc, "192.0.2.7") == 200


def test_signing_in_does_not_reset_the_count_of_an_address(web):
    atlas, svc, _, user, _ = web
    user("alice")
    user("mallory")
    for _ in range(3):
        assert _login_from(svc, "192.0.2.7", "alice", "wrong-pw") == 401
        assert _login_from(svc, "192.0.2.7", "mallory") in (200, 429)
    assert _login_from(svc, "192.0.2.7", "alice", "wrong-pw") == 429


def test_guessing_from_many_addresses_still_locks_the_account(web):
    atlas, svc, _, user, _ = web
    user("alice")
    for i in range(3 * webauth.ACCOUNT_FACTOR):
        assert _login_from(svc, f"192.0.2.{i}", password="wrong-pw") == 401
    assert _login_from(svc, "192.0.2.200") == 401
    with atlas.sf() as s:
        assert webauth.is_locked(s.scalar(select(WebUser)))


def test_visitors_behind_an_untrusted_proxy_are_not_blocked_together(web):
    """不受信任的代理後面，所有人看起來都是代理的位址：封鎖它會擋住所有人，改用原本的帳號限制。"""
    atlas, svc, _, user, _ = web
    user("alice")
    user("bob")
    for _ in range(3):
        assert _login_from(svc, "172.18.0.1", "alice", "wrong-pw", **{"X-Forwarded-For": "198.51.100.4"}) == 401
    assert _login_from(svc, "172.18.0.1", "bob", **{"X-Forwarded-For": "198.51.100.5"}) == 200
    assert _login_from(svc, "172.18.0.1", "alice", **{"X-Forwarded-For": "198.51.100.5"}) == 401


@pytest.mark.parametrize(("host", "forwarded", "source"), [
    ("192.0.2.7", None, "192.0.2.7"), ("192.0.2.7", "10.0.0.1, 192.0.2.7", "192.0.2.7"),  # 代理受信任：uvicorn 已換掉
    ("2001:db8:1:2:3::4", None, "2001:db8:1:2::/64"), ("127.9.9.9", None, "127.0.0.1"), ("::1", None, "127.0.0.1"),
    (None, None, None), ("unix", None, None),
])
def test_login_source(host, forwarded, source):
    assert webauth.login_source(host, forwarded) == source


def test_logout_invalidates_the_session(web):
    atlas, *_, user, client = web
    user("alice")
    c = client("alice")
    stolen = token_of(c)
    assert c.post("/ui/api/logout", headers=H).status_code == 200
    other = client()
    other.cookies.set("fa_session", stolen, path="/ui")
    assert other.get("/ui/api/targets").status_code == 401
    assert [(a.tool, a.caller, a.status) for a in audits(atlas) if a.interface == "web"][-2:] == [
        ("web.logout", "alice", "ok"), ("list_targets", None, "unauthorized")]


def test_idle_and_max_age_expire_the_session(web):
    atlas, svc, *_, user, client = web
    user("alice")
    c = client("alice")
    with atlas.sf() as s:
        s.execute(update(WebSession).values(last_seen_at=utcnow() - timedelta(minutes=svc.web.idle_minutes + 1)))
        s.commit()
    assert c.get("/ui/api/targets").status_code == 401
    c = client("alice")
    with atlas.sf() as s:
        s.execute(update(WebSession).where(WebSession.revoked_at.is_(None))
                  .values(created_at=utcnow() - timedelta(hours=svc.web.max_session_hours, minutes=1)))
        s.commit()
    assert c.get("/ui/api/targets").status_code == 401


def test_password_change_and_disable_revoke_sessions(web):
    atlas, *_, user, client = web
    user("alice")
    c = client("alice")
    with atlas.sf() as s:
        webauth.set_password(s, "alice", "another password")
    assert c.get("/ui/api/targets").status_code == 401
    c = client()
    assert c.post("/ui/api/login", json={"username": "alice", "password": "another password"}, headers=H).status_code == 200
    with atlas.sf() as s:
        webauth.set_disabled(s, "alice", True)
    assert c.get("/ui/api/targets").status_code == 401
    assert c.post("/ui/api/login", json={"username": "alice", "password": "another password"}, headers=H).status_code == 401


def test_password_rules_and_storage(web):
    atlas, *_ = web
    with atlas.sf() as s:
        with pytest.raises(BadRequest, match="至少"):
            webauth.create_user(s, "bob", "short", None, "clear")
        webauth.create_user(s, "bob", PW, None, "clear")
        with pytest.raises(BadRequest, match="已存在"):
            webauth.create_user(s, "bob", PW, None, "clear")
        stored = s.scalar(select(WebUser.password_hash).where(WebUser.name == "bob"))
    assert stored.startswith("scrypt$") and PW not in stored
    assert webauth.verify_password(PW, stored) and not webauth.verify_password("wrong", stored)
    assert not webauth.verify_password(PW, "garbage")


# ---- 唯讀與權限 -----------------------------------------------------------


def test_web_sessions_are_read_only(web):
    _, svc, _, user, client = web
    user("alice")
    token = token_of(client("alice"))
    with pytest.raises(Forbidden, match="唯讀"):
        svc.invoke("propose_plan", token, "web", target="t", title="x", ops=[{"op": "mkdir", "dest": "new"}])
    with pytest.raises(Forbidden):
        svc.invoke("trigger_scan", token, "web", target="t")
    assert svc.invoke("whoami", token, "web")["op_mode"] == "observe"


def test_credentials_do_not_cross_interfaces(web):
    _, svc, key, user, client = web
    user("alice")
    token = token_of(client("alice"))
    with pytest.raises(Unauthorized):
        svc.invoke("list_targets", token, "rest")  # 網頁 session 不能當 API key 用
    with pytest.raises(Unauthorized):
        svc.invoke("list_targets", key("agent"), "web")  # API key 也不能登入網頁
    rest = TestClient(build_web_app(svc, rest=True, mcp=False))
    assert rest.get("/targets", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_target_restriction_applies(web):
    *_, user, client = web
    user("limited", targets=["other"])
    c = client("limited")
    assert c.get("/ui/api/targets").json()["items"] == []
    assert c.get("/ui/api/targets/t/tree").status_code == 404


def test_web_user_sees_all_plans_of_the_target(web):
    _, svc, key, user, client = web
    agent = key("agent")
    plan = svc.invoke("propose_plan", agent, "test", target="t", title="整理薪資資料夾",
                      ops=[{"op": "mkdir", "dest_dir": "人事資料", "name": "封存"}])
    user("alice")
    user("guest", display="masked")
    clear = client("alice")
    items = clear.get("/ui/api/targets/t/plans").json()["items"]
    assert [(i["plan_id"], i["title"], i["ops"]) for i in items] == [(plan["plan_id"], "整理薪資資料夾", {"mkdir": 1})]
    detail = clear.get(f"/ui/api/targets/t/plans/{plan['plan_id']}").json()
    assert detail["title"] == "整理薪資資料夾"
    # 沒標時區的話，瀏覽器會把 UTC 當成本地時間，列表與內容頁差 8 小時
    assert detail["created"] == items[0]["created"] and detail["created"].endswith("+00:00")
    masked = client("guest")
    blob = json.dumps([masked.get("/ui/api/targets/t/plans").json(),
                       masked.get(f"/ui/api/targets/t/plans/{plan['plan_id']}").json()], ensure_ascii=False)
    assert "(masked)" in blob and "薪資" not in blob


def test_masked_web_user_never_sees_real_names(web):
    *_, user, client = web
    user("guest", display="masked")
    c = client("guest")
    first = c.get("/ui/api/targets/t/files", params={"limit": 50, "sort": "size", "order": "desc"}).json()
    some = next(i for i in first["items"] if i["ext"] == "docx")
    responses = [
        c.get("/ui/api/targets").json(),
        c.get("/ui/api/targets/t/tree").json(),
        first,
        c.get("/ui/api/targets/t/file", params={"id": some["id"]}).json(),
        c.get("/ui/api/targets/t/duplicates").json(),
        c.get("/ui/api/targets/t/changes", params={"first_scan": True}).json(),
        c.get("/ui/api/targets/t/stats").json(),
        c.get("/ui/api/targets/t/scan-status").json(),
    ]
    assert responses[5]["items"], "沒有變更紀錄就驗證不到假名"
    blob = json.dumps(responses, ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in blob
    assert c.get("/ui/api/targets/t/files", params={"name_contains": "薪"}).status_code == 400


# ---- CLI --------------------------------------------------------------------


def test_cli_user_commands(web, tmp_path, monkeypatch):
    atlas, *_ = web
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\n", encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)

    def run(*args, input=None):  # noqa: A002
        return CliRunner().invoke(cli_app, ["-c", str(cfg), "user", *args], input=input)

    r = run("add", "carol", "--display", "masked", "--targets", "t", input=f"{PW}\n{PW}\n")
    assert r.exit_code == 0, r.output
    assert run("add", "dave", "--password-stdin", input="tiny\n").exit_code == 1  # 密碼太短
    listing = run("list").output
    assert "carol" in listing and "masked" in listing and "targets=t" in listing and "dave" not in listing
    assert run("disable", "carol").exit_code == 0 and "已停用" in run("list").output
    assert run("enable", "carol").exit_code == 0
    assert run("passwd", "carol", "--password-stdin", input="new password!\n").exit_code == 0
    assert run("unlock", "nobody").exit_code == 1
    assert {a.tool for a in audits(atlas) if a.interface == "cli"} >= {"user.add", "user.disable", "user.passwd"}
    with atlas.sf() as s:
        stored = s.scalar(select(WebUser.password_hash).where(WebUser.name == "carol"))
    assert webauth.verify_password("new password!", stored)
    assert "new password!" not in json.dumps([a.params for a in audits(atlas)], ensure_ascii=False)


def test_secure_cookie_can_be_forced(env):  # noqa: F811
    atlas, *_ = env
    svc = AtlasService(atlas.sf, Masker(b"k" * 32), WebConfig(secure_cookie=True))
    with atlas.sf() as s:
        webauth.create_user(s, "alice", PW, None, "clear")
    c = TestClient(build_web_app(svc, rest=True, mcp=False))
    r = c.post("/ui/api/login", json={"username": "alice", "password": PW}, headers=H)
    assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()


# ---- 多語言（D49）------------------------------------------------------------


def _failed_login(c: TestClient, **headers: str) -> str:
    r = c.post("/ui/api/login", json={"username": "ghost", "password": PW}, headers={**H, **headers})
    assert r.status_code == 401
    return r.json()["detail"]


def test_errors_are_chinese_without_a_language_header_and_with_zh_hant(web):
    *_, client = web
    c = client()
    assert _failed_login(c) == _failed_login(c, **{"Accept-Language": "zh-Hant"}) == webauth.LOGIN_FAILED
    assert webauth.LOGIN_FAILED == "帳號或密碼錯誤（連續失敗過多次會暫停登入一段時間）"


def test_web_errors_follow_the_requested_language(web):
    """需要 en 語言檔。audit 不跟著畫面語言變。"""
    atlas, *_, client = web
    c = client()
    assert _failed_login(c, **{"Accept-Language": "en"}) != webauth.LOGIN_FAILED
    assert [a.error for a in audits(atlas) if a.tool == "web.login"] == [webauth.LOGIN_FAILED]


def test_only_language_files_are_served_without_login(web):
    *_, client = web
    c = client()
    assert "zh-Hant" in c.get("/ui/locales/languages.json").json()
    for path in ("/ui/locales/%2e%2e/i18n.py", "/ui/locales/..%2fi18n.py", "/ui/locales/..%5ci18n.py",
                 "/ui/locales/zh-Hant/%2e%2e/%2e%2e/i18n.py"):
        r = c.get(path)
        assert r.status_code == 404 and "def localize" not in r.text, path


# ---- 從設定 App 開啟（D60）------------------------------------------------


def _ticket(atlas) -> str:  # noqa: ANN001
    with atlas.sf() as s:
        return webauth.create_ticket(s)


def _open(c: TestClient, ticket: str):  # noqa: ANN202
    return c.get("/ui/open", params={"t": ticket}, follow_redirects=False)


def test_link_from_the_settings_app_signs_in_without_a_password(web):
    atlas, *_, client = web
    c = client()
    r = _open(c, _ticket(atlas))
    assert (r.status_code, r.headers["location"]) == (303, "/ui/")
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/ui" in cookie
    assert [t["name"] for t in c.get("/ui/api/targets").json()["items"]]  # 看得到資料夾
    assert [(a.tool, a.caller, a.status) for a in audits(atlas) if a.tool == "web.open"] == [("web.open", "local", "ok")]


def test_link_works_once_and_only_for_a_minute(web):
    """連結會留在瀏覽器紀錄與行程的命令列，同一台電腦上的 agent 看得到；用過或過期後就不能再登入。"""
    atlas, *_, client = web
    ticket = _ticket(atlas)
    assert _open(client(), ticket).status_code == 303
    late = _ticket(atlas)
    with atlas.sf() as s:
        s.execute(update(WebSession).where(WebSession.ticket).values(created_at=utcnow() - timedelta(seconds=61)))
        s.commit()
    for bad in (ticket, late, "x", ""):
        c = client()
        r = _open(c, bad)
        assert r.status_code == 401 and "已經失效" in r.text and token_of(c) is None
        assert c.get("/ui/api/me").status_code == 401


def test_an_unused_link_is_not_a_session(web):
    """直接拿連結的 token 當 cookie，會繞過「只能用一次、一分鐘內有效」。"""
    atlas, *_, client = web
    c = client()
    c.cookies.set("fa_session", _ticket(atlas), path="/ui")
    assert c.get("/ui/api/me").status_code == 401


def test_local_account_has_no_password_and_can_be_turned_off(web):
    atlas, *_, client = web
    waiting = _ticket(atlas)
    for pw in ("", "!", PW):
        assert client().post("/ui/api/login", json={"username": "local", "password": pw}, headers=H).status_code == 401
    with atlas.sf() as s:
        webauth.set_disabled(s, "local", True)
    assert _open(client(), waiting).status_code == 401
    with pytest.raises(BadRequest):
        _ticket(atlas)
