"""本機設定 App 的管理端點（M15b，D43）：只有本機、一次性 token、寫入都進 audit，且沒有 Plan 核准等功能。"""

from __future__ import annotations

import csv
import io
import json
import os
import queue
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from fileatlas.app.control import ControlError, Controller, probe
from fileatlas.app.server import create_admin_app
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import authenticate
from fileatlas.services.errors import ServiceError, Unauthorized
from fileatlas.services.factory import build_service
from fileatlas.services.masking import Masker
from fileatlas.store.models import ApiKey, AuditLog, ScanTarget
from tests.conftest import write_file

PORT = 47123
HOST = f"http://127.0.0.1:{PORT}"
POST = {"X-FileAtlas-App": "1"}


class FakeController(Controller):
    """不安裝系統服務、不啟動行程：只記錄呼叫。"""

    def __init__(self, config, resident=None, responding=None):  # noqa: ANN001
        super().__init__(config, 8765, prober=lambda _port: responding, listening=lambda _port: False)
        self.resident, self.calls = resident, []

    def resident_state(self):  # noqa: ANN201
        return self.resident

    def enable_resident(self) -> None:
        self.calls.append("resident_on")
        self.resident = "Running"

    def disable_resident(self) -> bool:
        self.calls.append("resident_off")
        was, self.resident = self.resident is not None, None
        return was


@pytest.fixture
def app_env(tmp_path, make_atlas):
    root = tmp_path / "ws"
    for rel in ("public/a.txt", "public/photos/b.jpg", "人事資料/薪資/2024.pdf"):
        write_file(root / rel)
    atlas = make_atlas(root)
    atlas.scan()
    config = tmp_path / "fileatlas.yaml"
    config.write_text("targets: []\n", encoding="utf-8")
    ctl = FakeController(config)
    app = create_admin_app(atlas.sf, atlas.settings, ctl, PORT, "one-time-token")
    client = TestClient(app, base_url=HOST)
    return atlas, client, ctl


def login(client: TestClient) -> TestClient:
    r = client.get("/auth", params={"t": "one-time-token"}, follow_redirects=False)
    assert r.status_code == 303
    claim = r.headers["location"].partition("#claim=")[2].removesuffix("/approve")
    client.headers["X-FileAtlas-Key"] = client.post("/api/session", json={"claim": claim}, headers=POST).json()["key"]
    return client


def csv_rows(client: TestClient, **params: str) -> list[list[str]]:
    ticket = client.post("/api/audit/ticket", headers=POST).json()["ticket"]
    r = client.get("/api/audit.csv", params={**params, "ticket": ticket})
    assert r.headers["content-type"].startswith("text/csv")
    return list(csv.reader(io.StringIO(r.text.lstrip("\ufeff"))))


def audits(atlas, tool_prefix: str) -> list[AuditLog]:
    with atlas.sf() as s:
        return list(s.scalars(select(AuditLog).where(AuditLog.tool.startswith(tool_prefix))))


@pytest.fixture(autouse=True)
def _chinese_system(monkeypatch):
    """沒有選過語言時依作業系統；測試比對中文訊息，不能受執行的電腦影響。"""
    monkeypatch.setattr("fileatlas.app.server.system_language", lambda: "zh-Hant")


@pytest.fixture(autouse=True)
def _own_log(monkeypatch, tmp_path):
    """啟動臨時服務會寫日誌，不能寫進執行測試的人的資料目錄。"""
    monkeypatch.setattr("fileatlas.platform.service.data_dir", lambda: tmp_path / "data")


def test_the_launch_token_works_once_and_everything_else_needs_the_cookie(app_env):
    atlas, client, _ = app_env
    assert client.get("/api/keys").status_code == 401
    login(client)
    assert client.get("/api/keys").status_code == 200
    # 第二次（例如網址被別的程式看到）不能再換到 session
    other = TestClient(client.app, base_url=HOST)
    r = other.get("/auth", params={"t": "one-time-token"})
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("text/html") and "從 FileAtlas App 重新開啟" in r.text  # 給人看的頁面
    assert "Content-Security-Policy" in r.headers and "one-time-token" not in r.text
    assert other.get("/api/keys").status_code == 401


def test_only_local_host_header_and_same_origin_posts_are_accepted(app_env):
    atlas, client, _ = app_env
    login(client)
    # DNS rebinding：網域解析到 127.0.0.1，但 Host 不是 127.0.0.1:<埠>
    assert client.get("/api/keys", headers={"Host": f"evil.example:{PORT}"}).status_code == 403
    assert client.get("/api/keys", headers={"Host": "localhost"}).status_code == 403
    body = {"name": "x"}
    assert client.post("/api/keys", json=body).status_code == 403  # 沒有自訂標頭（跨站表單）
    assert client.post("/api/keys", json=body, headers={**POST, "Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/keys", json=body, headers={**POST, "Origin": HOST}).status_code == 200


def test_keys_created_and_edited_in_the_app_work_like_cli_keys_and_are_audited(app_env):
    atlas, client, _ = app_env
    login(client)
    r = client.post("/api/keys", headers=POST, json={
        "name": "agent", "targets": ["t"], "preset": "organize", "remove": "safe", "display": "masked",
        "scope": {"t": ["public"]}})
    assert r.status_code == 200
    plaintext = r.json()["plaintext"]
    assert r.json()["key"] | {"created": None} == {
        "name": "agent", "prefix": plaintext[:11], "revoked": False, "disabled": False, "targets": ["t"], "preset": "full",
        "rename": True, "remove": "safe", "display": "masked", "can_trigger_scan": False,
        "scope": {"t": ["public"]}, "created": None,
        "limited": [{"target": "t", "preset": "observe", "rename": False, "remove": "none", "display": "masked"}]}
    assert "plaintext" not in str(client.get("/api/keys").json()) and plaintext not in str(client.get("/api/keys").json())

    with atlas.sf() as s:  # 真的可以用來驗證，權限與白名單照設定
        ctx = authenticate(s, plaintext, "test")
        assert (ctx.perms.rename, ctx.perms.remove, ctx.scope) == (True, "safe", {"t": ["public"]})

    r = client.post("/api/keys/agent", headers=POST, json={"rename": False, "remove": "none", "scope": {}})
    assert r.json()["key"]["preset"] == "observe" and r.json()["key"]["scope"] is None
    assert client.post("/api/keys/agent/revoke", headers=POST).status_code == 200
    with atlas.sf() as s:
        assert s.scalar(select(ApiKey.revoked_at).where(ApiKey.name == "agent")) is not None

    rows = audits(atlas, "app.apikey.")
    assert [r.tool for r in rows] == ["app.apikey.create", "app.apikey.edit", "app.apikey.revoke"]
    assert {r.interface for r in rows} == {"app"} and all(r.status == "ok" for r in rows)
    assert plaintext not in str([r.params for r in rows])  # 明文不進紀錄


def test_regenerating_a_key_replaces_only_the_secret(app_env):
    """忘記 key 時不必重建設定；舊的必須立即失效，否則外流的 key 換了也沒用。"""
    atlas, client, _ = app_env
    login(client)
    r = client.post("/api/keys", headers=POST, json={"name": "k", "targets": ["t"], "preset": "organize",
                                                     "scope": {"t": ["public"]}, "can_trigger_scan": True}).json()
    n = client.post("/api/keys/k/rotate", headers=POST).json()
    assert n["key"] | {"prefix": ""} == r["key"] | {"prefix": ""} and n["plaintext"] != r["plaintext"]
    with atlas.sf() as s:
        with pytest.raises(Unauthorized):
            authenticate(s, r["plaintext"], "test")
        assert authenticate(s, n["plaintext"], "test").caller == "k"
    client.post("/api/keys/k/revoke", headers=POST)
    assert client.post("/api/keys/k/rotate", headers=POST).status_code == 400  # 撤銷是不可逆的
    assert client.post("/api/keys/k/enable", headers=POST).status_code == 400
    rows = audits(atlas, "app.apikey.rotate")
    assert [x.status for x in rows] == ["ok", "error"] and n["plaintext"] not in str([(x.params, x.error) for x in rows])


def test_a_disabled_key_is_refused_until_enabled_again(app_env):
    atlas, client, _ = app_env
    login(client)
    k = client.post("/api/keys", headers=POST, json={"name": "k", "targets": ["t"]}).json()["plaintext"]
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    assert client.post("/api/keys/k/disable", headers=POST).json()["key"]["disabled"] is True
    with pytest.raises(Unauthorized, match="已停用"):
        svc.invoke("list_targets", k, "mcp-http")
    assert client.post("/api/keys/k/enable", headers=POST).json()["key"]["disabled"] is False
    assert svc.invoke("list_targets", k, "mcp-http")["count"] == 1
    # 被拒的那次也看得出是哪一把 key；App 操作者不能被當成 key
    items = client.get("/api/audit", params={"interface": "agent"}).json()["items"]
    assert [(i["api_key"], i["status"]) for i in items] == [("k", "ok"), ("k", "unauthorized")]
    app_rows = client.get("/api/audit", params={"interface": "app"}).json()["items"]
    assert {i["api_key"] for i in app_rows} == {None} and all(i["caller"] for i in app_rows)
    assert [x.tool for x in audits(atlas, "app.apikey.")] == ["app.apikey.create", "app.apikey.disable", "app.apikey.enable"]


def test_invalid_input_is_rejected_and_the_failure_is_audited(app_env):
    atlas, client, _ = app_env
    login(client)
    r = client.post("/api/keys", headers=POST, json={"name": "k", "targets": ["t"], "scope": {"t": ["../etc"]}})
    assert r.status_code == 400 and "相對路徑" in r.json()["detail"]
    r = client.post("/api/keys", headers=POST, json={"name": "k", "targets": ["t"], "scope": {"other": ["x"]}})
    assert r.status_code == 400
    assert [x.status for x in audits(atlas, "app.apikey.create")] == ["error", "error"]


def test_permanent_remove_needs_a_second_confirmation(app_env):
    # 選單誤選不能直接給出無法復原的權限；只在「變成永久移除」時問，已經是的不再問
    atlas, client, _ = app_env
    login(client)
    body = {"name": "p", "remove": "permanent"}
    r = client.post("/api/keys", headers=POST, json=body)
    assert r.status_code == 400 and "再確認一次" in r.json()["detail"]
    assert client.get("/api/keys").json()["items"] == []
    client.post("/api/keys", headers=POST, json={"name": "p", "remove": "safe"})
    assert client.post("/api/keys/p", headers=POST, json={"remove": "permanent"}).status_code == 400
    assert client.get("/api/keys").json()["items"][0]["remove"] == "safe"
    assert client.post("/api/keys/p", headers=POST, json={"remove": "permanent", "confirm_permanent": True}).status_code == 200
    assert client.post("/api/keys/p", headers=POST, json={"remove": "permanent", "display": "masked"}).status_code == 200


def test_directory_tree_reads_the_index(app_env):
    atlas, client, _ = app_env
    login(client)
    top = client.get("/api/targets/t/dirs").json()["items"]
    assert [(d["name"], d["has_dirs"]) for d in top] == [("public", True), ("人事資料", True)]
    assert [d["path"] for d in client.get("/api/targets/t/dirs", params={"path": "public"}).json()["items"]] == [
        "public/photos"]
    assert client.get("/api/targets/t/dirs", params={"path": "public/a.txt"}).status_code == 404  # 檔案不是資料夾
    assert client.get("/api/targets/nope/dirs").status_code == 404


def test_audit_list_and_csv_export(app_env):
    atlas, client, _ = app_env
    login(client)
    client.post("/api/keys", headers=POST, json={"name": "k1"})
    items = client.get("/api/audit", params={"interface": "app"}).json()["items"]
    assert [i["tool"] for i in items] == ["app.apikey.create"]
    rows = csv_rows(client, interface="app")
    assert rows[0][:5] == ["ts", "interface", "api_key", "caller", "tool"] and rows[1][4] == "app.apikey.create"
    assert client.get("/api/audit", params={"since": "not a date"}).status_code == 400


def test_audit_pages_through_agent_calls_only(app_env):
    atlas, client, _ = app_env
    login(client)
    with atlas.sf() as s:
        for i in range(7):
            for interface in ("rest", "mcp-stdio", "web", "cli"):
                s.add(AuditLog(interface=interface, tool=f"{interface}-{i}", status="ok", duration_ms=1, params={}))
        s.commit()
    seen, cursor = [], None
    while True:
        r = client.get("/api/audit", params={"interface": "agent", "limit": 5} | ({"cursor": cursor} if cursor else {})).json()
        seen += [i["tool"] for i in r["items"]]
        cursor = r["next_cursor"]
        if cursor is None:
            break
    assert seen == [f"{i}-{n}" for n in reversed(range(7)) for i in ("mcp-stdio", "rest")]  # 不重複、不遺漏、新的在前


def test_local_service_check_ignores_proxies(monkeypatch):
    # 公司網路常設代理；本機的 healthz 走代理會失敗，畫面就一直停在「啟動中」
    import http.server

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status": "ok", "version": "9"}')

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for k in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.setenv(k, "http://127.0.0.1:9")
    for k in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(k, raising=False)
    try:
        assert probe(srv.server_port) == "9"
    finally:
        srv.shutdown()


def test_probe_treats_its_own_echo_as_no_service():
    """埠在動態埠範圍內又沒有服務時，Windows 可能讓連線連到自己、收到自己送出的請求；狀態頁不能因此出錯。"""
    with socket.create_server(("127.0.0.1", 0)) as srv:
        def echo() -> None:
            conn, _ = srv.accept()
            with conn:
                conn.sendall(conn.recv(4096))

        threading.Thread(target=echo, daemon=True).start()
        assert probe(srv.getsockname()[1]) is None


def test_csv_export_neutralizes_formulas_from_untrusted_text(app_env):
    """/ui 登入失敗時，任何人輸入的帳號都會照原樣記成 caller；匯出後用 Excel 開不能被當成公式執行。"""
    atlas, client, _ = app_env
    login(client)
    svc = build_service(atlas.settings, atlas.sf)
    with pytest.raises(ServiceError):
        svc.web_login('=HYPERLINK("http://evil.example","x")', "wrong")
    rows = csv_rows(client, tool="web.login")
    assert rows[1][3] == '\'=HYPERLINK("http://evil.example","x")'


def test_an_empty_target_list_is_not_treated_as_all_targets(app_env):
    """create_key 把空清單存成 None（＝全部 target）：只勾了「不是全部」卻一個都沒選，不能變成權限最大。"""
    atlas, client, _ = app_env
    login(client)
    r = client.post("/api/keys", headers=POST, json={"name": "none", "targets": []})
    assert r.status_code == 422
    with atlas.sf() as s:
        assert s.scalar(select(ApiKey).where(ApiKey.name == "none")) is None


def test_service_page_basics_do_not_wait_for_the_service_state(app_env, monkeypatch):
    """查狀態要等系統工具與埠；「服務」頁靠這個端點先顯示，它一旦也去查，整頁又會空白好幾秒。"""
    _, client, ctl = app_env
    assert client.get("/api/service").status_code == 401
    login(client)
    full = client.get("/api/status").json()

    def slow(*_a):  # noqa: ANN002, ANN202
        raise AssertionError("不應該查詢服務狀態")

    monkeypatch.setattr(ctl, "resident_state", slow)
    monkeypatch.setattr(ctl, "_probe", slow)
    basics = client.get("/api/service").json()
    assert basics["port"] == 8765 and basics["config"] == str(ctl.config)
    assert basics.items() <= full.items()  # 之後補上的狀態不會改掉已經顯示的內容


def test_status_asks_the_system_and_the_port_at_the_same_time(tmp_path, monkeypatch):
    both = threading.Barrier(2, timeout=5)  # 依序查的話，第一個永遠等不到第二個
    ctl = Controller(tmp_path / "c.yaml", 9000, prober=lambda _p: both.wait() * 0 or "0.1.0")
    monkeypatch.setattr(ctl, "resident_state", lambda: both.wait() * 0 or "Running")
    assert ctl.status().resident == "Running"


def test_about_page_opens_only_the_fixed_project_page_and_reports_the_running_version(app_env, monkeypatch):
    from fileatlas import __version__

    atlas, client, _ = app_env
    opened = []
    monkeypatch.setattr("fileatlas.app.server.webbrowser.open", lambda url: opened.append(url) or True)
    assert client.post("/api/open-project", headers=POST).status_code == 401 and not opened
    login(client)
    # 網址不能由畫面或網路上的內容決定，否則會變成「替別人開啟任意網址」的端點
    assert client.post("/api/open-project", headers=POST, json={"url": "https://example.com"}).json() == {"ok": True}
    assert opened == ["https://github.com/HoDZadkiel/FileAtlas"]
    assert [a.status for a in audits(atlas, "app.project.open")] == ["ok"]
    assert client.get("/api/update").json()["current"] == __version__


def test_open_web_page_needs_a_running_service_and_keeps_the_link_secret(app_env, monkeypatch):
    atlas, client, ctl = app_env
    opened = []
    monkeypatch.setattr("fileatlas.app.server.open_private", lambda url: opened.append(url) or True)
    assert client.post("/api/open-web", headers=POST).status_code == 401
    login(client)
    assert client.post("/api/open-web", headers=POST).status_code == 400 and not opened
    monkeypatch.setattr(ctl, "_probe", lambda _p: "0.1.0")
    # /healthz 誰都能模仿：答不出資料庫裡的內容就不能把登入連結送過去
    for fake in (None, "0" * 64):
        monkeypatch.setattr(ctl, "_ask", lambda *_a, fake=fake: fake)
        r = client.post("/api/open-web", headers=POST)
        assert r.status_code == 400 and "無法證明" in r.json()["detail"] and not opened
    monkeypatch.setattr(ctl, "_ask", lambda port, i, nonce: build_service(atlas.settings, atlas.sf).web_proof(i, nonce, port))
    r = client.post("/api/open-web", headers=POST)
    assert r.json() == {"ok": True}
    ticket = opened[0].removeprefix("http://127.0.0.1:8765/ui/open?t=")
    assert len(ticket) > 30
    # agent 讀得到紀錄，連結不能出現在裡面
    assert [(a.status, ticket in f"{a.params}{a.error}") for a in audits(atlas, "app.web.open")] == [("error", False)] * 3 + [("ok", False)]


def test_service_switches_are_audited(app_env):
    atlas, client, ctl = app_env
    login(client)
    assert client.get("/api/status").json()["resident_installed"] is False
    client.post("/api/service/resident", params={"enable": True}, headers=POST)
    assert client.get("/api/status").json()["resident"] == "Running"
    # 常駐中不能再開臨時行程（同一個資料庫只能有一個 worker）
    r = client.post("/api/service/ephemeral", params={"start": True}, headers=POST)
    assert r.status_code == 400 and "常駐" in r.json()["detail"]
    client.post("/api/service/resident", params={"enable": False}, headers=POST)
    assert ctl.calls == ["resident_on", "resident_off"]
    assert [(a.tool, a.status) for a in audits(atlas, "app.service.")] == [
        ("app.service.resident_on", "ok"), ("app.service.ephemeral_start", "error"), ("app.service.resident_off", "ok")]


def test_the_app_offers_no_plan_approval_purge_scan_or_file_content(app_env):
    """D43、D45：核准只在 CLI；App 不提供 purge、檔案內容。掃描只有「立即掃描」這一個（增量）。"""
    _, client, _ = app_env
    paths = {getattr(r, "path", "") for r in client.app.routes}
    assert [p for p in paths if "scan" in p] == ["/api/config/targets/{name}/scan"]
    for word in ("plan", "approve", "purge", "quarantine", "content", "download", "file", "undo", "remove"):
        assert not any(word in p for p in paths), (word, paths)


# ---- 掃描資料夾（D45）---------------------------------------------------------------


def add_folder(client: TestClient, root: Path, /, **kw):  # noqa: ANN201
    digest = client.get("/api/config/targets").json()["digest"]
    return client.post("/api/config/targets", headers=POST, json={"digest": digest, "name": "new", "root": str(root), **kw})


def edit_folder(client: TestClient, name: str, /, **kw):  # noqa: ANN201
    digest = client.get("/api/config/targets").json()["digest"]
    return client.post(f"/api/config/targets/{name}", headers=POST, json={"digest": digest, **kw})


def folder(client: TestClient, name: str = "new") -> dict:
    return next(t for t in client.get("/api/config/targets").json()["items"] if t["name"] == name)


def test_first_setup_needs_no_yaml_editing(app_env, tmp_path):
    """M17 的完成條件：加入資料夾、立即掃描，服務（不重新啟動）處理後 agent 就查得到檔案。"""
    from fileatlas.config import load_settings
    from fileatlas.worker import Worker

    atlas, client, ctl = app_env
    login(client)
    worker = Worker(atlas.sf, load_settings(ctl.config), ctl.config)
    worker.tick()  # 服務在加入資料夾之前就已經在執行
    write_file(tmp_path / "新資料夾" / "hello.txt")
    assert add_folder(client, tmp_path / "新資料夾").status_code == 200
    basics = {"name": "new", "enabled": True, "cron": "0 3 * * *", "full_cron": None, "min_display": "clear",
              "rename": False, "remove": "none", "auto_approve": False, "advanced": [], "synced": True, "files": None,
              "scan": None, "text_snippet": False, "content_index": False, "sensitive_extra": []}
    assert folder(client) | basics == folder(client)
    r = client.post("/api/config/targets/new/scan", headers=POST)
    assert r.status_code == 200 and r.json()["already_pending"] is False
    assert client.post("/api/config/targets/new/scan", headers=POST).json()["already_pending"] is True
    assert folder(client)["scan"]["status"] == "queued" and folder(client)["scan"]["mode"] == "incremental"
    assert worker.tick()["scans"] == 1
    assert folder(client)["scan"]["status"] == "succeeded" and folder(client)["files"] == 1

    key = client.post("/api/keys", headers=POST, json={"name": "a", "targets": ["new"]}).json()["plaintext"]
    svc = build_service(atlas.settings, atlas.sf)
    assert [i["name"] for i in svc.invoke("search_files", key, "test", target="new")["items"]] == ["hello.txt"]
    assert [(a.tool, a.status) for a in audits(atlas, "app.target.")] == [("app.target.create", "ok")]
    assert len(audits(atlas, "app.scan")) == 2


def test_folder_api_cannot_reach_permanent_remove_or_other_settings(app_env, tmp_path):
    atlas, client, ctl = app_env
    login(client)
    root = tmp_path / "new"
    root.mkdir()
    assert add_folder(client, root).status_code == 200
    before = ctl.config.read_bytes()
    for bad in ({"remove": "permanent"}, {"allow_permanent_remove": True}, {"max_remove": "permanent"},
                {"exec_root": "C:/"}, {"root": "C:/"}, {"name": "x"}, {"sensitive": []},
                {"profile": "nas"}, {"quarantine_dir": "x"}, {"delete_threshold": 1.5}, {"full_policy": {"x": 1}}):
        assert edit_folder(client, "new", **bad).status_code == 422, bad
    assert add_folder(client, root, remove="permanent").status_code == 422
    assert ctl.config.read_bytes() == before


def test_auto_approval_needs_confirmation_however_it_becomes_effective(app_env, tmp_path):
    """自動核准與改名權限要同時開啟才有作用；分兩次開啟時，第二次才真正生效，也要問。"""
    _, client, _ = app_env
    login(client)
    root = tmp_path / "new"
    root.mkdir()
    assert add_folder(client, root, rename=True, auto_approve=True).status_code == 428
    assert add_folder(client, root, auto_approve=True).status_code == 200  # 還不能改名，沒有作用
    assert edit_folder(client, "new", rename=True).status_code == 428
    assert folder(client)["rename"] is False
    assert edit_folder(client, "new", rename=True, confirm_auto_approve=True).status_code == 200
    assert edit_folder(client, "new", cron="0 5 * * *").status_code == 200  # 已經開啟的不再問
    assert edit_folder(client, "new", auto_approve=False).status_code == 200
    assert edit_folder(client, "new", auto_approve=True).status_code == 428


def test_risky_location_needs_confirmation_and_reused_name_is_refused(app_env, tmp_path):
    atlas, client, ctl = app_env
    login(client)
    r = add_folder(client, tmp_path)  # 裡面有設定檔與資料庫
    assert r.headers["X-FileAtlas-Confirm"] == "location"
    assert r.status_code == 428 and "FileAtlas 自己的檔案" in r.json()["detail"]
    root = tmp_path / "other"
    root.mkdir()
    # t 已不在設定檔裡，但索引還在：指到別的位置會把舊檔案都當成刪除
    r = client.post("/api/config/targets", headers=POST, json={
        "digest": client.get("/api/config/targets").json()["digest"], "name": "t", "root": str(root)})
    assert r.status_code == 400 and "換一個名稱" in r.json()["detail"]
    assert ctl.config.read_text(encoding="utf-8") == "targets: []\n"


def test_edits_are_audited_with_before_and_after_and_stale_pages_are_refused(app_env, tmp_path):
    atlas, client, ctl = app_env
    login(client)
    (tmp_path / "new").mkdir()
    add_folder(client, tmp_path / "new")
    stale = client.get("/api/config/targets").json()["digest"]
    assert edit_folder(client, "new", rename=True, remove="safe").status_code == 200
    row = audits(atlas, "app.target.edit")[-1]
    assert row.params["before"] == {"max_mode": "observe"} and row.params["after"] == {"max_mode": "full"}
    r = client.post("/api/config/targets/new", headers=POST, json={"digest": stale, "enabled": False})
    assert r.status_code == 409 and folder(client)["enabled"] is True
    assert edit_folder(client, "new", enabled=False).status_code == 200
    assert client.post("/api/config/targets/new/scan", headers=POST).status_code == 400  # 停用的不能掃描


def test_broken_config_is_shown_with_the_settings_still_in_use(app_env):
    _, client, ctl = app_env
    login(client)
    ctl.config.write_text("targets: [\n", encoding="utf-8")
    d = client.get("/api/config/targets").json()
    assert d["editable"] is False and "設定檔有錯誤" in d["reason"] and [t["name"] for t in d["items"]] == ["t"]
    assert "設定檔有錯誤" in client.get("/api/status").json()["config_error"]


def test_misspelled_settings_are_shown_but_do_not_lock_the_file(app_env):
    _, client, ctl = app_env
    login(client)
    assert client.get("/api/config/targets").json()["unknown"] is None
    with ctl.config.open("a", encoding="utf-8") as f:
        f.write("\ndatabase: x\n")
    for path in ("/api/config/targets", "/api/config/port"):
        d = client.get(path).json()
        assert "database" in d["unknown"] and d["editable"] is True


def test_folder_picker_exists_only_with_a_native_window(app_env):
    _, client, _ = app_env
    login(client)
    assert client.get("/api/config/targets").json()["can_pick"] is False
    assert client.post("/api/pick-folder", headers=POST).status_code == 404
    client.app.state.pick_folder = lambda: "D:/x"
    assert client.post("/api/pick-folder", headers=POST).json() == {"path": "D:/x"}


# ---- Controller（不經 HTTP）------------------------------------------------------


class FakeChild:
    """像 serve --stop-on-stdin：讀到 stop 就正常結束；terminate 只記錄（Windows 上是強制終止）。"""

    def __init__(self, exit_code: int | None = None) -> None:
        self.pid, self.code, self.terminated = 4242, exit_code, False
        self.stdin = io.StringIO()

    def poll(self):  # noqa: ANN201
        if self.code is None and self.stdin.getvalue() == "stop\n":
            self.code = 0
        return self.code

    def terminate(self) -> None:
        self.terminated, self.code = True, 1

    def wait(self, timeout=None) -> int:  # noqa: ANN001
        if self.poll() is None:
            raise subprocess.TimeoutExpired("serve", timeout)
        return self.code


def test_ephemeral_child_runs_serve_in_ephemeral_mode_and_refuses_a_busy_port(tmp_path):
    config = tmp_path / "c.yaml"
    config.write_text("targets: []\n", encoding="utf-8")
    launched = []

    def popen(argv, **kw):  # noqa: ANN001, ANN003, ANN202
        launched.append(argv)
        return FakeChild()

    ctl = Controller(config, 9000, popen=popen, prober=lambda _p: None, start_timeout=0)
    ctl.resident_state = lambda: None  # type: ignore[method-assign]
    assert ctl.start_ephemeral() == 4242
    assert launched[0][-6:] == ["serve", "--port", "9000", "--run-mode", "ephemeral", "--stop-on-stdin"]
    assert str(config) in launched[0]
    with pytest.raises(ControlError, match="臨時服務正在執行"):
        ctl.enable_resident()
    assert ctl.stop_ephemeral() is True and ctl.child_pid() is None

    busy = Controller(config, 9000, popen=popen, prober=lambda _p: "0.1.0")
    busy.resident_state = lambda: None  # type: ignore[method-assign]
    busy._genuine = lambda: True  # type: ignore[method-assign]
    with pytest.raises(ControlError, match="已經有 FileAtlas"):
        busy.start_ephemeral()


def test_stopping_asks_the_child_to_exit_normally_so_it_releases_the_worker_lease(tmp_path):
    """Windows 的 terminate() 是強制終止：worker 來不及釋放租約，2 分鐘內無法再啟動，所以先經 stdin 要求結束。"""
    config = tmp_path / "c.yaml"
    config.write_text("targets: []\n", encoding="utf-8")
    child = FakeChild()
    ctl = Controller(config, 9000, popen=lambda argv, **kw: child, prober=lambda _p: None, start_timeout=0)
    ctl.resident_state = lambda: None  # type: ignore[method-assign]
    ctl.start_ephemeral()
    assert ctl.stop_ephemeral() is True
    assert child.stdin.getvalue() == "stop\n" and child.terminated is False

    # 沒有在時限內結束時才強制終止
    stuck = FakeChild()
    stuck.stdin = io.StringIO()
    stuck.stdin.write = lambda _s: 0  # type: ignore[method-assign]  # 收不到 stop
    ctl2 = Controller(config, 9000, popen=lambda argv, **kw: stuck, prober=lambda _p: None, start_timeout=0,
                      stop_timeout=0)
    ctl2.resident_state = lambda: None  # type: ignore[method-assign]
    ctl2.start_ephemeral()
    assert ctl2.stop_ephemeral() is True and stuck.terminated is True


def test_a_child_that_fails_to_start_reports_why(tmp_path):
    """子行程啟動失敗（例如租約還被佔用）不能回報成功：取 stderr 最後一行當原因。"""
    config = tmp_path / "c.yaml"
    config.write_text("targets: []\n", encoding="utf-8")

    def popen(argv, **kw):  # noqa: ANN001, ANN003, ANN202
        kw["stderr"].write("2026-12-15 20:47:44,215 ERROR fileatlas.serve: 已有 worker 在執行；請等候 120 秒後再試\n"
                           .encode("utf-8"))
        return FakeChild(exit_code=2)

    ctl = Controller(config, 9000, popen=popen, prober=lambda _p: None)
    ctl.resident_state = lambda: None  # type: ignore[method-assign]
    with pytest.raises(ControlError) as exc:
        ctl.start_ephemeral()
    assert str(exc.value) == "臨時服務沒有啟動：已有 worker 在執行；請等候 120 秒後再試"


def test_resident_is_refused_while_another_fileatlas_answers_on_the_port(tmp_path, monkeypatch):
    """上次 App 留下的臨時服務或手動的 serve 佔著埠時，系統服務註冊了也起不來，所以先擋下。"""
    from fileatlas.app import control

    config = tmp_path / "c.yaml"
    config.write_text("targets: []\n", encoding="utf-8")
    installed = []
    monkeypatch.setattr(control, "service_platform", lambda: "linux")
    monkeypatch.setattr(control.service, "systemd_install", lambda cmd, start, **kw: installed.append(cmd))
    with pytest.raises(ControlError, match="埠 9001 上已經有 FileAtlas"):
        ctl = Controller(config, 9001, prober=lambda _p: "0.1.0")
        ctl._genuine = lambda: True  # type: ignore[method-assign]
        ctl.enable_resident()
    assert installed == []


def test_turning_the_resident_off_waits_until_it_stops_answering(tmp_path, monkeypatch):
    """還沒結束就回報，畫面會說「另一個 FileAtlas 服務正在執行」，其實就是剛關掉的那一個。"""
    from fileatlas.app import control

    monkeypatch.setattr(control, "service_platform", lambda: "linux")
    monkeypatch.setattr(control.service, "systemd_uninstall", lambda **kw: True)
    monkeypatch.setattr(control.service, "systemd_state", lambda **kw: None)
    answers = ["0.1.1", "0.1.1"]
    ctl = Controller(tmp_path / "c.yaml", 9001, prober=lambda _p: answers.pop() if answers else None, sleep=lambda _s: None)
    assert ctl.disable_resident() is True
    assert ctl.status().responding is None


def test_resident_install_uses_the_serve_command_in_resident_mode(tmp_path, monkeypatch):
    from fileatlas.app import control

    config = tmp_path / "c.yaml"
    config.write_text("targets: []\n", encoding="utf-8")
    seen = {}
    monkeypatch.setattr(control, "service_platform", lambda: "linux")
    monkeypatch.setattr(control.service, "systemd_install",
                        lambda cmd, start, **kw: seen.update(argv=cmd.argv(), start=start))
    Controller(config, 9001, prober=lambda _p: None).enable_resident()
    assert seen["start"] is True and seen["argv"][-5:] == ["serve", "--port", "9001", "--run-mode", "resident"]


def _non_loopback_addresses() -> set[str]:
    """這台電腦的非 loopback IPv4 位址。主機名稱可能解析成 127.0.0.1（部分 Linux 的 /etc/hosts），
    所以另外用 UDP connect 取得對外的位址（不會送出封包）；都沒有時回傳空集合。"""
    import ipaddress

    found: set[str] = set()
    try:
        found |= {ai[4][0] for ai in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.connect(("192.0.2.1", 9))  # TEST-NET-1，只用來讓系統選出對外介面
            found.add(u.getsockname()[0])
    except OSError:
        pass
    return {a for a in found if not ipaddress.ip_address(a).is_loopback and not ipaddress.ip_address(a).is_unspecified}


def test_launcher_serves_the_built_page_on_loopback_and_the_token_is_single_use(app_env, tmp_path):
    """真的啟動 uvicorn：只綁 127.0.0.1、開啟網址換到 cookie 後頁面與 API 可用，同一個網址第二次無效。"""
    import http.cookiejar
    import urllib.error
    import urllib.request

    from fileatlas.app.launcher import AdminServer

    atlas, _, _ = app_env
    server = AdminServer(atlas.settings, tmp_path / "fileatlas.yaml", 8765)
    server.start()
    try:
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        with opener.open(server.launch_url, timeout=5) as r:  # 303 → / （app.html）
            page, claim = r.read().decode("utf-8"), r.url.partition("#claim=")[2]
            assert r.headers["Content-Security-Policy"].startswith("default-src 'self'")
        assert "<div id=\"app\"></div>" in page and "<script type=\"module\"" in page
        base = f"http://127.0.0.1:{server.port}"
        with opener.open(urllib.request.Request(
                f"{base}/api/session", json.dumps({"claim": claim}).encode(), {**POST, "Content-Type": "application/json"}), timeout=5) as r:
            key = json.load(r)["key"]
        with opener.open(urllib.request.Request(f"{base}/api/keys", headers={"X-FileAtlas-Key": key}), timeout=5) as r:
            assert r.status == 200
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(server.launch_url, timeout=5)
        assert exc.value.code == 401
        # 沒有綁在其他介面上：監聽的位址只有 127.0.0.1，從本機其他位址也連不到
        assert {sock.getsockname()[0] for srv in server._server.servers for sock in srv.sockets} == {"127.0.0.1"}
        for addr in _non_loopback_addresses():
            with pytest.raises(OSError):
                with socket.create_connection((addr, server.port), timeout=2):
                    pass
    finally:
        server.stop()


def test_native_window_allows_the_csv_download(monkeypatch):
    """pywebview 預設取消所有下載而且沒有提示：沒有先打開，視窗裡按「匯出 CSV」就毫無反應。"""
    from types import SimpleNamespace

    from fileatlas.app import launcher

    class Event:
        def __iadd__(self, _handler):  # noqa: ANN001, ANN204
            return self

    window = SimpleNamespace(events=SimpleNamespace(closing=Event(), before_show=Event()), destroy=lambda: None)
    settings = {"ALLOW_DOWNLOADS": False}  # pywebview 的預設值
    at_start = {}
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(
        settings=settings, create_window=lambda *_a, **_k: window, start=lambda **kw: at_start.update(settings, **kw)))
    app = SimpleNamespace(state=SimpleNamespace(pick_folder=None))
    launcher.run_window(SimpleNamespace(launch_url="http://127.0.0.1:1/auth?t=x", app=app), "zh-Hant",
                        SimpleNamespace(signals=queue.Queue()))
    assert app.state.pick_folder is not None  # 視窗模式才有資料夾對話框
    assert at_start["ALLOW_DOWNLOADS"] is True
    assert Path(at_start["icon"]).is_file()  # 不指定就是執行檔的圖示，從原始碼執行會變成 Python 的


def test_the_page_is_told_when_the_window_is_closed_and_reopened(monkeypatch):
    """WebView2 的視窗隱藏時頁面不會知道：沒有通知，重新打開還會看到上一次的操作結果。"""
    import time
    from types import SimpleNamespace

    from fileatlas.app import launcher

    class Event:
        handler = None

        def __iadd__(self, handler):  # noqa: ANN001, ANN204
            self.handler = handler
            return self

    done: list[str] = []

    def run_js(script: str) -> None:
        done.append(script)
        if len(done) == 2:
            raise RuntimeError("頁面沒有回應")  # 通知失敗也不能讓系統匣圖示失去作用

    window = SimpleNamespace(events=SimpleNamespace(closing=Event(), before_show=Event()), run_js=run_js,
                             hide=lambda: done.append("hide"), show=lambda: done.append("show"), restore=lambda: None,
                             native=SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 0)),
                             destroy=lambda: done.append("destroy"))
    signals: queue.Queue[str] = queue.Queue()

    def start(**_kw) -> None:  # noqa: ANN003
        assert window.events.closing.handler() is False
        signals.put("show")
        signals.put("quit")
        deadline = time.monotonic() + 10
        while "destroy" not in done and time.monotonic() < deadline:
            time.sleep(0.01)

    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(settings={}, create_window=lambda *_a, **_k: window, start=start))
    monkeypatch.setattr(launcher, "bring_to_top", lambda _hwnd: None)
    app = SimpleNamespace(state=SimpleNamespace(pick_folder=None))
    launcher.run_window(SimpleNamespace(launch_url="http://127.0.0.1:1/auth?t=x", app=app), "zh-Hant",
                        SimpleNamespace(signals=signals))
    names = [next((n for n in ("fileatlas:hidden", "fileatlas:shown") if n in d), d) for d in done]
    assert names == ["hide", "fileatlas:hidden", "show", "fileatlas:shown", "destroy"]


def test_window_buttons_exist_only_without_a_title_bar(app_env):
    """瀏覽器模式或保留標題列時不能多出一組按鈕；有的時候要真的傳到視窗。"""
    _, client, _ = app_env
    login(client)
    assert client.get("/api/window").json() == {"controls": False}
    assert client.post("/api/window", json={"action": "close"}, headers=POST).status_code == 404
    done = []
    client.app.state.window_action = done.append
    assert client.get("/api/window").json() == {"controls": True}
    assert client.post("/api/window", json={"action": "minimize"}, headers=POST).status_code == 200
    assert client.post("/api/window", json={"action": "destroy"}, headers=POST).status_code == 422
    assert done == ["minimize"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 的視窗框")
def test_window_without_title_bar_keeps_its_size_and_frame():
    """拿掉標題列後，WinForms 每次還原都會把標題列高度再加一次；最大化時不補邊框，頂列會被切到螢幕外。"""
    pytest.importorskip("clr")
    code = """
import clr, ctypes, json
from ctypes import wintypes
clr.AddReference("System.Windows.Forms"); clr.AddReference("System.Threading")
import System.Windows.Forms as F
from System.Threading import Thread, ThreadStart, ApartmentState
from fileatlas.app.frame import TitleBar, fit_to_screen
def main():
    tall = F.Form(); tall.Width, tall.Height = 640, 9000; before = tall.Height; fit_to_screen(tall.Handle.ToInt64())
    work = F.Screen.FromHandle(tall.Handle).WorkingArea
    fits = [before > work.Height, tall.Width == 640, tall.Height <= work.Height, tall.Top >= work.Top]
    form = F.Form(); form.Width, form.Height = 640, 480; fit_to_screen(form.Handle.ToInt64())
    fits.append((form.Width, form.Height) == (640, 480))
    low = F.Form(); low.StartPosition = F.FormStartPosition.Manual; low.Width, low.Height = 640, 480
    low.Left, low.Top = work.Left + 50, work.Bottom - 200; fit_to_screen(low.Handle.ToInt64())
    fits += [low.Bottom == work.Bottom, low.Left == work.Left + 50, (low.Width, low.Height) == (640, 480)]
    bar = TitleBar(form.Handle.ToInt64())
    u = ctypes.windll.user32; h = wintypes.HWND(form.Handle.ToInt64()); out = []
    def measure():
        r, p = wintypes.RECT(), wintypes.POINT(0, 0)
        u.GetWindowRect(h, ctypes.byref(r)); u.ClientToScreen(h, ctypes.byref(p))
        out.append((r.right - r.left, r.bottom - r.top, p.y - r.top))
    plan = [measure, lambda: bar.act("minimize"), lambda: u.ShowWindow(h, 9), measure,
            lambda: bar.act("maximize"), measure, lambda: bar.act("maximize"), measure, lambda: bar.act("close")]
    timer = F.Timer(); timer.Interval = 400
    timer.Tick += lambda *_: plan.pop(0)() if plan else None
    form.Shown += lambda *_: timer.Start()
    F.Application.Run(form); print(json.dumps([fits, *out]))
t = Thread(ThreadStart(main)); t.SetApartmentState(ApartmentState.STA); t.Start(); t.Join()
"""
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=False)
    assert res.returncode == 0, res.stderr
    fits, start, after_minimize, maximized, after_maximize = json.loads(res.stdout)
    assert all(fits)  # 比螢幕高的視窗會縮小，底部的按鈕才按得到；放得下的不變；底部伸到工作列後面的移回來
    assert start[2] == 0  # 內容從視窗最上面開始：沒有標題列
    assert after_minimize == start and after_maximize == start
    assert maximized[2] > 0 and maximized[0] > start[0]


@pytest.mark.skipif(sys.platform != "win32", reason="下載標記是 NTFS 的 Zone.Identifier")
def test_blocked_portable_build_tells_the_user_how_to_unblock(tmp_path, monkeypatch):
    """.NET 不載入帶下載標記的 DLL：以前只丟出 Python.Runtime 的技術錯誤，使用者不知道要解除封鎖。"""
    from fileatlas.app import launcher

    dll = tmp_path / "it's" / "_internal" / "pythonnet" / "runtime" / "Python.Runtime.dll"
    dll.parent.mkdir(parents=True)
    dll.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "it's" / "_internal"), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "it's" / "fileatlas.exe"))
    launcher.check_not_blocked()  # 沒有標記：照常開啟

    mark = Path(f"{dll}:Zone.Identifier")
    mark.write_text("[ZoneTransfer]\nZoneId=3\n")
    with pytest.raises(launcher.WindowBlocked) as err:  # 管理端點啟動前就停下來
        launcher.run_app(None, None, 0, object())
    command = str(err.value).splitlines()[-1]
    done = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, check=False)
    assert done.returncode == 0
    launcher.check_not_blocked()  # 照提示的指令執行後就能開啟（路徑含單引號也可以）


def set_port(client: TestClient, port: int, **kw):  # noqa: ANN003, ANN201
    body = {"digest": client.get("/api/config/port").json()["digest"], "port": port, **kw}
    return client.post("/api/config/port", headers=POST, json=body)


def unused_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_changing_the_port_saves_it_and_moves_the_running_service(app_env):
    """只改設定檔、不重新啟動的話，服務會留在舊的埠，App 卻去問新的埠，看起來像服務壞了。"""
    from fileatlas.config import load_settings

    atlas, client, ctl = app_env
    login(client)
    ctl.config.write_text("# 我的註解\ntargets: []  # 之後再加\n", encoding="utf-8")
    ctl.resident = "Running"
    new = unused_port()
    r = set_port(client, new)
    assert r.json() == {"restarted": True, "port": new}
    assert ctl.calls == ["resident_off", "resident_on"] and ctl.port == new
    assert load_settings(ctl.config).port == new
    assert ctl.config.read_text(encoding="utf-8").startswith("# 我的註解\ntargets: []  # 之後再加\n")
    newer = unused_port()
    ctl.resident = None  # 沒有在執行：只儲存，不要替使用者啟動
    assert set_port(client, newer).json()["restarted"] is False
    assert ctl.config.read_text(encoding="utf-8").count("port:") == 1 and ctl.port == newer
    assert client.get("/api/status").json()["port"] == newer
    assert [(a.status, a.params["after"]) for a in audits(atlas, "app.config.port")] == [("ok", new), ("ok", newer)]


def test_an_unusable_port_changes_nothing(app_env):
    """先停掉服務才發現新埠不能用，服務就回不來了。"""
    _, client, ctl = app_env
    login(client)
    ctl.resident = "Running"
    before = ctl.config.read_bytes()
    for host in ("0.0.0.0", "127.0.0.1"):
        with socket.socket() as other:
            other.bind((host, 0))
            other.listen()
            r = set_port(client, other.getsockname()[1])
        assert r.status_code == 400 and "已被其他程式使用" in r.json()["detail"], host
    assert set_port(client, 80).status_code == 422
    assert set_port(client, unused_port(), digest="old").status_code == 409
    assert ctl.config.read_bytes() == before and ctl.calls == [] and ctl.port == 8765


def test_port_is_not_changed_under_a_service_the_app_does_not_manage(app_env):
    _, client, ctl = app_env
    login(client)
    ctl._probe, ctl._genuine = lambda _p: "0.1.0", lambda: True
    r = set_port(client, unused_port())
    assert r.status_code == 400 and "不是從這個 App 啟動" in r.json()["detail"] and ctl.port == 8765


def test_failed_restart_says_the_port_was_saved(app_env):
    _, client, ctl = app_env
    login(client)
    ctl.resident = "Running"

    def broken() -> None:
        raise ControlError("啟動排程工作失敗")

    ctl.enable_resident = broken  # type: ignore[method-assign]
    new = unused_port()
    r = set_port(client, new)
    assert "並儲存" in r.json()["detail"] and "啟動排程工作失敗" in r.json()["detail"]
    assert ctl.port == new  # 之後在「服務」頁啟動時要用新的埠


def test_agent_settings_point_at_a_console_program_and_this_config(app_env, tmp_path, monkeypatch):
    """App 由無視窗的 fileatlasw.exe 執行，agent 照著填會連不上；設定檔不在預設位置時也要指定。"""
    from fileatlas.app import server

    _, client, ctl = app_env
    assert client.get("/api/connect").status_code == 401
    login(client)
    exe = tmp_path / "fileatlasw.exe"
    exe.touch()
    console = tmp_path / "fileatlas.exe"
    console.touch()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(sys, "platform", "win32")
    r = client.get("/api/connect").json()
    assert (r["command"], r["args"]) == (str(console), ["mcp"])
    assert r["config"] == str(Path(ctl.config).resolve())
    monkeypatch.setattr(server, "default_config_path", lambda: ctl.config)
    assert client.get("/api/connect").json()["config"] is None


def _tray_says(monkeypatch, *words: str) -> None:
    """用一個只印出這些字的行程代替系統匣；印完後留著，像真的圖示一樣。"""
    from fileatlas.app import launcher

    code = f"import time; print({chr(10).join(words)!r}, flush=True); time.sleep(60)" if words else ""
    monkeypatch.setattr(launcher, "tray_command", lambda _lang: [sys.executable, "-c", code])


def test_the_icon_waits_until_the_user_opens_it(tmp_path, monkeypatch):
    from fileatlas.app.launcher import open_shell

    config = tmp_path / "fileatlas.yaml"
    _tray_says(monkeypatch, "show")
    shell = open_shell(config, background=True)
    assert shell is not None
    shell.close()
    _tray_says(monkeypatch, "quit")
    assert open_shell(config, background=True) is None  # 選「結束」：不載入視窗
    _tray_says(monkeypatch)
    with pytest.raises(RuntimeError):  # 圖示意外結束要以失敗收場，排程工作才會重試
        open_shell(config, background=True)
    _tray_says(monkeypatch, "show")
    again = open_shell(config, background=True)  # 前面幾次都放開了標記，不會以為還有一個開著
    assert again is not None
    again.close()


def test_the_icon_opens_the_web_page_without_the_settings_window(app_env, tmp_path, monkeypatch):
    """登入後只有圖示：選「開啟網頁」要直接開網頁，不能跳出設定視窗；失敗時沒有畫面，一定要另外顯示原因。"""
    from fileatlas.app import launcher

    atlas, _, _ = app_env
    config = tmp_path / "tray.yaml"
    config.write_text("port: 8791\n", encoding="utf-8")
    monkeypatch.setattr(launcher, "load_settings", lambda _c: atlas.settings.model_copy(update={"port": 8791}))
    opened, errors = queue.Queue(), queue.Queue()
    monkeypatch.setattr("fileatlas.app.server.open_private", lambda url: opened.put(url) or True)
    monkeypatch.setattr(launcher.Controller, "verify", lambda *_a: True)
    monkeypatch.setattr(launcher, "show_error", errors.put)
    monkeypatch.setattr(launcher.Controller, "responding", lambda _self: None)
    _tray_says(monkeypatch, "web", "quit")
    assert launcher.open_shell(config, background=True) is None  # 「開啟網頁」不算要開設定視窗
    assert "服務沒有執行" in errors.get(timeout=20) and opened.empty()

    monkeypatch.setattr(launcher.Controller, "responding", lambda _self: "0.1.0")
    launcher.open_web_from_tray(config, None)
    ticket = opened.get(timeout=5).removeprefix("http://127.0.0.1:8791/ui/open?t=")
    assert len(ticket) > 30 and errors.empty()
    assert [(a.status, a.interface, ticket in f"{a.params}{a.error}") for a in audits(atlas, "app.web.open")] == [
        ("error", "app", False), ("ok", "app", False)]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 的前景限制")
def test_the_browser_may_come_to_the_front_when_opened_from_the_icon(monkeypatch, capsys):
    """點圖示的是系統匣行程，瀏覽器由另一個行程開啟；沒有先讓出權利，網頁會開在其他視窗後面，像是沒有反應。"""
    import ctypes

    from fileatlas.app import tray

    printed_before = []
    monkeypatch.setattr(ctypes.windll.user32, "AllowSetForegroundWindow",
                        lambda who: printed_before.append((who, capsys.readouterr().out)))
    tray._open_web()
    assert printed_before == [(-1, "")]  # 要在通知另一個行程之前
    assert capsys.readouterr().out == "web\n"


@pytest.mark.skipif(sys.platform != "win32", reason="單一執行個體用 Windows 的具名物件")
def test_opening_again_shows_the_existing_window_but_signing_in_does_not(tmp_path, monkeypatch):
    """登入時已經有圖示：從開始功能表再開要叫出原本的視窗，不能多一個圖示；背景啟動則不能自己跳出視窗。"""
    from fileatlas.app.launcher import open_shell

    config = tmp_path / "fileatlas.yaml"
    _tray_says(monkeypatch, "")
    shell = open_shell(config, background=False)
    assert shell is not None and shell.signals.get(timeout=20) == ""
    try:
        assert open_shell(config, background=True) is None
        with pytest.raises(queue.Empty):
            shell.signals.get(timeout=1)
        assert open_shell(config, background=False) is None
        assert shell.signals.get(timeout=5) == "show"
        other = open_shell(tmp_path / "other.yaml", background=False)  # 另一份設定檔（例如免安裝版）互不影響
        assert other is not None
        other.close()
    finally:
        shell.close()


def test_tray_icon_file_is_part_of_the_package():
    """系統匣在另一個行程執行，缺圖檔時只會默默沒有圖示。"""
    from fileatlas.app.tray import icon_image

    img = icon_image()
    assert img.size == (64, 64) and img.convert("RGBA").getpixel((0, 0))[3] == 0  # 透明背景


def set_lan(client: TestClient, enabled: bool, **kw):  # noqa: ANN003, ANN201
    body = {"digest": client.get("/api/config/port").json()["digest"], "enabled": enabled, **kw}
    return client.post("/api/config/lan", headers=POST, json=body)


def test_opening_the_lan_needs_confirmation_and_restarts_the_service(app_env, monkeypatch):
    """監聽位址在啟動時決定：只存設定不重新啟動，畫面說已關閉，其他電腦卻還連得到。"""
    from fileatlas.app import server
    from fileatlas.config import load_settings

    atlas, client, ctl = app_env
    login(client)
    monkeypatch.setattr(server, "lan_addresses", lambda: ["192.168.1.20"])
    ctl.resident = "Running"
    before = ctl.config.read_bytes()
    assert client.get("/api/connect").json()["lan_urls"] == []
    assert client.get("/api/status").json()["lan_urls"] == []
    assert set_lan(client, True).status_code == 428
    assert ctl.config.read_bytes() == before and ctl.calls == []

    assert set_lan(client, True, confirm=True).json() == {"restarted": True, "enabled": True}
    assert load_settings(ctl.config).lan_access is True and ctl.calls == ["resident_off", "resident_on"]
    assert client.get("/api/connect").json()["lan_urls"] == ["http://192.168.1.20:8765/mcp"]
    assert client.get("/api/status").json()["lan_urls"] == ["http://192.168.1.20:8765/mcp"]
    assert client.get("/api/connect").json()["url"] == "http://127.0.0.1:8765/mcp"  # 本機的設定不變

    ctl.calls.clear()
    assert set_lan(client, False).json() == {"restarted": True, "enabled": False}  # 關閉不用再問
    assert load_settings(ctl.config).lan_access is False and ctl.calls == ["resident_off", "resident_on"]
    assert client.get("/api/connect").json()["lan_urls"] == []
    assert client.get("/api/status").json()["lan_urls"] == []
    assert [(a.status, a.params["enabled"]) for a in audits(atlas, "app.config.lan")] == [
        ("error", True), ("ok", True), ("ok", False)]


def test_turning_off_the_question_needs_confirmation_and_applies_at_once(app_env, tmp_path):
    """D55：關閉後 agent 的計畫會直接執行，所以後端也要求確認；不靠重新啟動，重新開啟才會立刻有效。"""
    from fileatlas.config import load_settings
    from fileatlas.store.targets import asks_before_run

    atlas, client, ctl = app_env

    def ask(on: bool, **kw):  # noqa: ANN003, ANN202
        digest = client.get("/api/config/port").json()["digest"]
        return client.post("/api/config/ask", headers=POST, json={"digest": digest, "ask": on, **kw})

    def in_db() -> list[bool]:
        with atlas.sf() as s:
            return [asks_before_run(t) for t in s.scalars(select(ScanTarget).where(ScanTarget.enabled.is_(True)))]

    assert client.post("/api/config/ask", headers=POST, json={"digest": "x", "ask": False, "confirm": True}).status_code == 401
    login(client)
    (tmp_path / "docs").mkdir()
    assert add_folder(client, tmp_path / "docs").status_code == 200
    before = ctl.config.read_bytes()
    assert client.get("/api/config/port").json()["ask"] is True
    assert ask(False).status_code == 428 and ctl.config.read_bytes() == before
    assert ask(False, confirm=True).json() == {"ask": False}
    assert load_settings(ctl.config).ask_before_run is False and in_db() and not any(in_db())
    assert ask(True).json() == {"ask": True}  # 恢復詢問不用再確認
    assert load_settings(ctl.config).ask_before_run is True and all(in_db())
    assert ctl.calls == []
    assert [(a.status, a.params["ask"]) for a in audits(atlas, "app.config.ask")] == [
        ("error", False), ("ok", False), ("ok", True)]


def test_lan_is_not_changed_under_a_service_the_app_does_not_manage(app_env):
    _, client, ctl = app_env
    login(client)
    before = ctl.config.read_bytes()
    ctl._probe = lambda _p: "0.1.0"
    for genuine, reason in ((True, "不是從這個 App 啟動"), (False, "無法證明")):  # 後者也可能是升級前啟動的服務
        ctl._genuine = lambda genuine=genuine: genuine
        r = set_lan(client, True, confirm=True)
        assert r.status_code == 400 and reason in r.json()["detail"] and ctl.config.read_bytes() == before


def test_errors_are_chinese_without_a_language_header_and_with_zh_hant(app_env):
    """CLI 與舊的呼叫端不送 Accept-Language：文字必須和多語言化之前一字不差。"""
    _, client, _ = app_env
    for headers in ({}, {"Accept-Language": "zh-Hant"}):
        r = client.get("/api/keys", headers=headers)
        assert (r.status_code, r.json()["detail"]) == (401, "請從 FileAtlas App 重新開啟設定視窗")
    login(client)
    for headers in ({}, {"Accept-Language": "zh-Hant"}):
        r = client.post("/api/keys/ghost/rotate", headers={**POST, **headers})
        assert (r.status_code, r.json()["detail"]) == (400, "找不到有效的 key：ghost")


def test_app_errors_follow_the_requested_language(app_env):
    """需要 en 語言檔。audit 不跟著畫面語言變，事後追查才看得懂。"""
    atlas, client, _ = app_env
    login(client)
    r = client.post("/api/keys/ghost/rotate", headers={**POST, "Accept-Language": "en"})
    assert r.status_code == 400 and "ghost" in r.json()["detail"]
    assert r.json()["detail"] != "找不到有效的 key：ghost"
    assert audits(atlas, "app.apikey.rotate")[0].error == "找不到有效的 key：ghost"


def test_the_chosen_language_is_remembered_and_only_for_the_logged_in_window(app_env):
    """管理端點的埠每次不同，記在瀏覽器裡下次就讀不到，所以存在設定檔旁邊。"""
    atlas, client, ctl = app_env
    saved = ctl.config.with_name("language")
    assert client.get("/api/language").status_code == 401
    assert client.post("/api/language", headers=POST, json={"language": "ja"}).status_code == 401
    assert not saved.exists()
    login(client)
    r = client.post("/api/language", headers=POST, json={"language": "ja"})
    assert (r.status_code, r.json()) == (200, {"language": "ja"})
    assert saved.read_text(encoding="utf-8").strip() == "ja"
    assert client.get("/api/language").json() == {"language": "ja"}

    r = client.post("/api/language", headers=POST, json={"language": "../x"})
    assert (r.status_code, r.json()["detail"]) == (400, "不支援這個語言：../x")
    assert saved.read_text(encoding="utf-8").strip() == "ja"
    assert [(a.status, a.params) for a in audits(atlas, "app.language")] == [
        ("ok", {"language": "ja"}), ("error", {"language": "../x"})]


def test_the_app_serves_only_language_files_without_login(app_env):
    _, client, _ = app_env
    assert "zh-Hant" in client.get("/locales/languages.json").json()
    for path in ("/locales/%2e%2e/i18n.py", "/locales/..%2fi18n.py", "/locales/..%5ci18n.py",
                 "/locales/zh-Hant/%2e%2e/%2e%2e/i18n.py"):
        r = client.get(path)
        assert r.status_code == 404 and "def localize" not in r.text, path


# ---- 進階設定（D53）----------------------------------------------------------------


def saved_folder(ctl, name: str = "new"):  # noqa: ANN001, ANN201
    from fileatlas.config import load_settings

    return load_settings(ctl.config).target(name)


def test_folder_options_can_be_set_when_adding_and_changed_later(app_env, tmp_path):
    atlas, client, ctl = app_env
    login(client)
    write_file(tmp_path / "new" / "keep.txt")
    write_file(tmp_path / "new" / "tmp" / "x.txt")
    r = add_folder(client, tmp_path / "new", exclude=[" tmp ", ""], full_policy={"window": "01:00-06:00"}, content_index=True)
    assert r.status_code == 200, r.text
    cfg = saved_folder(ctl)
    assert (cfg.exclude, cfg.full_policy.window, cfg.full_policy.min_interval_hours, cfg.content_index) == (
        ["tmp"], "01:00-06:00", 24, True)
    assert edit_folder(client, "new", full_cron="0 4 * * sun", max_depth=2, include=[]).status_code == 200
    assert (saved_folder(ctl).full_cron, saved_folder(ctl).max_depth, saved_folder(ctl).include) == ("0 4 * * sun", 2, ["**"])
    assert edit_folder(client, "new", full_cron=None, max_depth=None).status_code == 200  # null＝取消，不是「沒有送」
    assert (saved_folder(ctl).full_cron, saved_folder(ctl).max_depth, saved_folder(ctl).exclude) == (None, None, ["tmp"])
    row = audits(atlas, "app.target.edit")[-1]
    assert row.params["before"] == {"full_cron": "0 4 * * sun", "max_depth": 2}
    assert row.params["after"] == {"full_cron": None, "max_depth": None}
    before = ctl.config.read_bytes()
    assert edit_folder(client, "new", full_policy={"window": "03:00-03:00"}).status_code == 400
    assert ctl.config.read_bytes() == before


def test_letting_ai_see_content_needs_confirmation(app_env, tmp_path):
    _, client, ctl = app_env
    login(client)
    (tmp_path / "new").mkdir()
    r = add_folder(client, tmp_path / "new", text_snippet=True)
    assert r.status_code == 428 and r.headers["X-FileAtlas-Confirm"] == "options"  # 畫面依它決定要問什麼
    assert ctl.config.read_text(encoding="utf-8") == "targets: []\n"
    assert add_folder(client, tmp_path / "new").status_code == 200
    assert edit_folder(client, "new", text_snippet=True).status_code == 428
    assert saved_folder(ctl).text_snippet is False
    assert edit_folder(client, "new", text_snippet=True, confirm_options=True).status_code == 200
    assert edit_folder(client, "new", text_snippet_chars=100).status_code == 200  # 已經開啟的不再問


def test_built_in_sensitive_patterns_cannot_be_removed_and_own_ones_need_confirmation(app_env, tmp_path):
    """內建清單擋的是私鑰與 .env：App 少送一項，不能變成開始讀取它們。"""
    from fileatlas.config import DEFAULT_SENSITIVE

    _, client, ctl = app_env
    login(client)
    (tmp_path / "new").mkdir()
    assert add_folder(client, tmp_path / "new", sensitive_extra=["secrets/**"]).status_code == 200
    assert saved_folder(ctl).sensitive == [*DEFAULT_SENSITIVE, "secrets/**"]
    assert folder(client)["sensitive_extra"] == ["secrets/**"]
    r = edit_folder(client, "new", sensitive_extra=[])
    assert r.status_code == 428 and saved_folder(ctl).sensitive[-1] == "secrets/**"
    assert edit_folder(client, "new", sensitive_extra=[], confirm_options=True).status_code == 200
    assert saved_folder(ctl).sensitive == DEFAULT_SENSITIVE


def test_shortening_history_needs_confirmation_but_keeping_longer_does_not(app_env, tmp_path):
    _, client, ctl = app_env
    login(client)
    (tmp_path / "new").mkdir()
    assert add_folder(client, tmp_path / "new", history_days=100).status_code == 200  # 新資料夾沒有舊紀錄可清
    assert edit_folder(client, "new", history_days=0).status_code == 200  # 0＝永久，不是縮短
    r = edit_folder(client, "new", history_days=400)
    assert r.status_code == 428 and "400 天" in r.json()["detail"] and saved_folder(ctl).history_days == 0
    assert edit_folder(client, "new", history_days=400, confirm_options=True).status_code == 200


def set_settings(client: TestClient, **kw):  # noqa: ANN003, ANN201
    return client.post("/api/config/settings", headers=POST,
                       json={"digest": client.get("/api/config/port").json()["digest"], **kw})


def test_service_settings_are_saved_and_restart_the_running_service(app_env):
    """這些設定只在服務啟動時讀取：不重新啟動，畫面顯示的是新值，實際執行的卻是舊值。"""
    from fileatlas.config import load_settings

    atlas, client, ctl = app_env
    login(client)
    ctl.resident = "Running"
    r = set_settings(client, ephemeral_idle_minutes=15, web={"idle_minutes": 10}, log={"level": "DEBUG"})
    assert r.json() == {"restarted": True} and ctl.calls == ["resident_off", "resident_on"]
    s = load_settings(ctl.config)
    assert (s.ephemeral_idle_minutes, s.web.idle_minutes, s.web.max_session_hours, s.log.level) == (15, 10, 12, "DEBUG")
    assert client.get("/api/config/port").json()["settings"]["web"]["idle_minutes"] == 10
    assert client.get("/api/status").json()["idle_minutes"] == 15
    row = audits(atlas, "app.config.settings")[-1]
    assert row.params["after"] == {"ephemeral_idle_minutes": 15, "web.idle_minutes": 10, "log.level": "DEBUG"}
    assert row.params["before"] == {"ephemeral_idle_minutes": 5, "web.idle_minutes": 30, "log.level": "INFO"}
    ctl.calls.clear()
    assert set_settings(client, web={"idle_minutes": 10}).json() == {"restarted": False} and ctl.calls == []  # 沒有變更


def test_clearing_agent_records_sooner_needs_confirmation(app_env):
    from fileatlas.config import load_settings

    _, client, ctl = app_env
    login(client)
    before = ctl.config.read_bytes()
    r = set_settings(client, audit_days=30)
    assert r.status_code == 428 and "30 天" in r.json()["detail"] and ctl.config.read_bytes() == before
    assert set_settings(client, audit_days=30, confirm=True).status_code == 200
    assert set_settings(client, audit_days=0).status_code == 200
    assert load_settings(ctl.config).audit_days == 0


def test_settings_outside_the_agreed_list_are_refused(app_env):
    _, client, ctl = app_env
    login(client)
    before = ctl.config.read_bytes()
    for bad in ({"database_url": "sqlite:///x"}, {"mask_secret": "x"}, {"profile": "nas"}, {"run_mode": "ephemeral"},
                {"targets": []}, {"lan_access": True}, {"web": {"x": 1}}, {"web": {"max_failed_logins": 0}}):
        assert set_settings(client, **bad).status_code == 422, bad
    assert ctl.config.read_bytes() == before
    text = client.get("/api/config/port").text
    assert "database_url" not in text and "mask_secret" not in text


def test_the_general_settings_endpoint_cannot_turn_off_asking(app_env):
    """關閉「執行計畫前先問我」一定要確認（D55）：不能從不問這件事的 /api/config/settings 繞過。"""
    _, client, ctl = app_env
    login(client)
    digest = client.get("/api/config/port").json()["digest"]
    body = {"digest": digest, "ask_before_run": False, "confirm": True}
    assert client.post("/api/config/settings", json=body, headers=POST).status_code == 422
    assert client.post("/api/config/ask", json={"digest": digest, "ask": False}, headers=POST).status_code == 428
    assert client.get("/api/config/port").json()["ask"] is True


def test_loosening_protection_needs_confirmation_and_tightening_does_not(app_env, tmp_path):
    """放寬的方向每一項不同：寬限時間是調低，其他是調高。方向弄反的話，放寬時不會問。"""
    _, client, ctl = app_env
    login(client)
    (tmp_path / "new").mkdir()
    assert add_folder(client, tmp_path / "new", min_idle_minutes=30).status_code == 200
    rule = {"ext": ["tmp"]}
    loose = ({"delete_threshold": 0.9}, {"max_remove_per_plan": 201}, {"remove_confirm_files": 21},
             {"remove_confirm_bytes": 2 * 1024**3}, {"min_idle_minutes": 29}, {"replace_identical": True},
             {"replaceable": [rule]}, {"follow_symlinks": True})
    before = ctl.config.read_bytes()
    for change in loose:
        r = edit_folder(client, "new", **change)
        assert (r.status_code, r.headers.get("X-FileAtlas-Confirm")) == (428, "options"), change
    assert ctl.config.read_bytes() == before
    for change in ({"delete_threshold": 0.1}, {"max_remove_per_plan": 10}, {"remove_confirm_files": 0},
                   {"remove_confirm_bytes": 0}, {"min_idle_minutes": 60}):
        assert edit_folder(client, "new", **change).status_code == 200, change
    assert edit_folder(client, "new", replaceable=[rule], replace_identical=True, confirm_options=True).status_code == 200
    assert edit_folder(client, "new", replaceable=[rule], max_depth=3).status_code == 200  # 已經有的規則不再問
    assert edit_folder(client, "new", replaceable=[], replace_identical=False).status_code == 200


def test_rules_set_in_the_app_tag_files_on_the_next_scan(app_env, tmp_path):
    from fileatlas.config import load_settings
    from fileatlas.store.models import EntryTag
    from fileatlas.worker import Worker

    atlas, client, ctl = app_env
    login(client)
    write_file(tmp_path / "new" / "a.PDF")
    write_file(tmp_path / "new" / "b.txt")
    r = add_folder(client, tmp_path / "new", tag_rules=[{"tag": "文件", "ext": [" .Pdf ", ""]}], case_sensitive=False)
    assert r.status_code == 200, r.text
    assert folder(client)["tag_rules"] == [{"ext": ["pdf"], "mime": [], "glob": [], "tag": "文件"}]
    client.post("/api/config/targets/new/scan", headers=POST)
    assert Worker(atlas.sf, load_settings(ctl.config), ctl.config).tick()["scans"] == 1
    with atlas.sf() as s:
        assert list(s.scalars(select(EntryTag.tag))) == ["文件"]


def test_an_incomplete_rule_says_which_one(app_env, tmp_path):
    _, client, ctl = app_env
    login(client)
    (tmp_path / "new").mkdir()
    add_folder(client, tmp_path / "new")
    before = ctl.config.read_bytes()
    good = {"tag": "ok", "ext": ["pdf"]}
    for bad in ({"tag": "x"}, {"tag": "a b", "ext": ["pdf"]}, {"tag": "", "ext": ["pdf"]}):
        r = edit_folder(client, "new", tag_rules=[good, bad])
        assert r.status_code == 400 and "第 2 條" in r.json()["detail"], bad
    assert edit_folder(client, "new", replaceable=[{}]).status_code == 400
    assert ctl.config.read_bytes() == before


def test_the_cookie_alone_is_not_enough(app_env):
    """cookie 不分埠：瀏覽器也會把它送給本機其他埠上的程式，拿到 cookie 不能等於拿到管理權限。"""
    _, client, _ = app_env
    r = client.get("/auth", params={"t": "one-time-token"}, follow_redirects=False)
    claim = r.headers["location"].removeprefix("/#claim=")
    thief = TestClient(client.app, base_url=HOST, cookies=dict(client.cookies))
    # 頁面還沒領取時就搶先也不行：領取憑證只在轉址的 # 之後，瀏覽器不會送給任何伺服器
    for body in ({}, {"claim": ""}, {"claim": "x" * 43}, {"claim": client.cookies["fa_app"]}):
        r = thief.post("/api/session", json=body, headers=POST)
        assert r.status_code in (401, 422) and claim not in r.text, body
    r = client.post("/api/session", json={"claim": claim}, headers=POST)
    client.headers["X-FileAtlas-Key"] = r.json()["key"]
    assert client.get("/api/keys").status_code == 200
    assert thief.get("/api/keys").status_code == 401
    assert thief.post("/api/keys", json={"name": "x"}, headers=POST).status_code == 401
    assert thief.post("/api/session", json={"claim": claim}, headers=POST).status_code == 401  # 瀏覽紀錄裡的已經用過了
    assert thief.get("/api/audit.csv").status_code == 401
    assert client.get("/api/audit.csv").status_code == 401  # 下載連結不帶標頭，要用 ticket
    ticket = client.post("/api/audit/ticket", headers=POST).json()["ticket"]
    link = {"ticket": ticket}
    assert TestClient(client.app, base_url=HOST).get("/api/audit.csv", params=link).status_code == 401
    ticket = client.post("/api/audit/ticket", headers=POST).json()["ticket"]
    assert client.get("/api/audit.csv", params={"ticket": ticket}).status_code == 200
    assert client.get("/api/audit.csv", params={"ticket": ticket}).status_code == 401  # 只能用一次


def test_the_service_proves_it_is_the_same_fileatlas(app_env):
    """真正的服務答得出來；換一個埠或位址答案就不同，冒充的程式不能把問題轉給它。"""
    from fileatlas.services import webauth
    from fileatlas.web import build_web_app

    atlas, _, ctl = app_env
    web = build_web_app(build_service(atlas.settings, atlas.sf), mcp=False)

    def ask(listening: int, host: str = "127.0.0.1"):  # noqa: ANN202
        def _ask(_port: int, ticket_id: int, nonce: str) -> str | None:
            with TestClient(web, base_url=f"http://{host}:{listening}") as c:
                return c.get("/ui/open/check", params={"id": ticket_id, "nonce": nonce}).json()["proof"]
        return _ask

    with atlas.sf() as s:
        ticket = webauth.create_ticket(s)
    ctl._ask = ask(8765)
    assert ctl.verify(atlas.sf, ticket)
    ctl._ask = ask(9000)
    assert not ctl.verify(atlas.sf, ticket)
    for elsewhere in ("127.0.0.2", "192.168.1.20"):  # 服務聽 0.0.0.0 或另一個位址，127.0.0.1 是別的程式
        ctl._ask = ask(8765, elsewhere)
        assert not ctl.verify(atlas.sf, ticket)
    with atlas.sf() as s:  # 登入後的 session 不能拿來問
        token, _ = webauth.redeem_ticket(s, ticket)
        sid, _ = webauth.ticket_challenge(s, token, "n" * 16, 8765)
        assert webauth.prove_ticket(s, sid, "n" * 16, 8765) is None
