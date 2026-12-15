"""本機設定 App 的管理端點（M15b，D43）：只有本機、一次性 token、寫入都進 audit，且沒有 Plan 核准等功能。"""

from __future__ import annotations

import csv
import socket
import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from fileatlas.app.control import ControlError, Controller
from fileatlas.app.server import create_admin_app
from fileatlas.services.auth import authenticate
from fileatlas.store.models import ApiKey, AuditLog
from tests.conftest import write_file

PORT = 47123
HOST = f"http://127.0.0.1:{PORT}"
POST = {"X-FileAtlas-App": "1"}


class FakeController(Controller):
    """不安裝系統服務、不啟動行程：只記錄呼叫。"""

    def __init__(self, config, resident=None, responding=None):  # noqa: ANN001
        super().__init__(config, 8765, prober=lambda _port: responding)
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
    return client


def audits(atlas, tool_prefix: str) -> list[AuditLog]:
    with atlas.sf() as s:
        return list(s.scalars(select(AuditLog).where(AuditLog.tool.startswith(tool_prefix))))


def test_the_launch_token_works_once_and_everything_else_needs_the_cookie(app_env):
    atlas, client, _ = app_env
    assert client.get("/api/keys").status_code == 401
    login(client)
    assert client.get("/api/keys").status_code == 200
    # 第二次（例如網址被別的程式看到）不能再換到 session
    other = TestClient(client.app, base_url=HOST)
    assert other.get("/auth", params={"t": "one-time-token"}).status_code == 401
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
        "name": "agent", "prefix": plaintext[:11], "revoked": False, "targets": ["t"], "preset": "full",
        "rename": True, "remove": "safe", "display": "masked", "can_trigger_scan": False,
        "scope": {"t": ["public"]}, "created": None}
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


def test_invalid_input_is_rejected_and_the_failure_is_audited(app_env):
    atlas, client, _ = app_env
    login(client)
    r = client.post("/api/keys", headers=POST, json={"name": "k", "targets": ["t"], "scope": {"t": ["../etc"]}})
    assert r.status_code == 400 and "相對路徑" in r.json()["detail"]
    r = client.post("/api/keys", headers=POST, json={"name": "k", "targets": ["t"], "scope": {"other": ["x"]}})
    assert r.status_code == 400
    assert [x.status for x in audits(atlas, "app.apikey.create")] == ["error", "error"]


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
    r = client.get("/api/audit.csv", params={"interface": "app"})
    assert r.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(r.text.lstrip("﻿"))))
    assert rows[0][:4] == ["ts", "interface", "caller", "tool"] and rows[1][3] == "app.apikey.create"
    assert client.get("/api/audit", params={"since": "not a date"}).status_code == 400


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
    """D43：核准只在 CLI；App 不提供 purge、掃描、檔案內容。"""
    _, client, _ = app_env
    paths = {getattr(r, "path", "") for r in client.app.routes}
    for word in ("plan", "approve", "purge", "quarantine", "scan", "content", "download", "file"):
        assert not any(word in p for p in paths), (word, paths)


# ---- Controller（不經 HTTP）------------------------------------------------------


class FakeChild:
    def __init__(self) -> None:
        self.pid, self.alive = 4242, True

    def poll(self):  # noqa: ANN201
        return None if self.alive else 0

    def terminate(self) -> None:
        self.alive = False

    def wait(self, timeout=None) -> int:  # noqa: ANN001
        return 0


def test_ephemeral_child_runs_serve_in_ephemeral_mode_and_refuses_a_busy_port(tmp_path):
    config = tmp_path / "c.yaml"
    config.write_text("targets: []\n", encoding="utf-8")
    launched = []

    def popen(argv, **kw):  # noqa: ANN001, ANN003, ANN202
        launched.append(argv)
        return FakeChild()

    ctl = Controller(config, 9000, popen=popen, prober=lambda _p: None)
    ctl.resident_state = lambda: None  # type: ignore[method-assign]
    assert ctl.start_ephemeral() == 4242
    assert launched[0][-5:] == ["serve", "--port", "9000", "--run-mode", "ephemeral"]
    assert str(config) in launched[0]
    with pytest.raises(ControlError, match="臨時服務正在執行"):
        ctl.enable_resident()
    assert ctl.stop_ephemeral() is True and ctl.child_pid() is None

    busy = Controller(config, 9000, popen=popen, prober=lambda _p: "0.1.0")
    busy.resident_state = lambda: None  # type: ignore[method-assign]
    with pytest.raises(ControlError, match="已經有 FileAtlas"):
        busy.start_ephemeral()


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
            page = r.read().decode("utf-8")
            assert r.headers["Content-Security-Policy"].startswith("default-src 'self'")
        assert "<div id=\"app\"></div>" in page and "<script type=\"module\"" in page
        with opener.open(f"http://127.0.0.1:{server.port}/api/keys", timeout=5) as r:
            assert r.status == 200
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(server.launch_url, timeout=5)
        assert exc.value.code == 401
        with pytest.raises(OSError):  # 沒有綁在其他介面上
            with socket.create_connection((socket.gethostname(), server.port), timeout=2):
                pass
    finally:
        server.stop()
