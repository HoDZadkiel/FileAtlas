"""檢查更新與直接升級（D58）：會執行從網路下載的程式，所以驗的是「什麼情況絕對不能執行」。"""

from __future__ import annotations

import hashlib
import io
import json
import time
import urllib.error

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from fileatlas.app import update
from fileatlas.app.control import ControlError
from fileatlas.app.server import create_admin_app
from fileatlas.app.update import DOWNLOAD, Release, Updater, child_env, latest_release, parse_version
from fileatlas.store.models import AuditLog, Plan, ScanTarget
from tests.integration.test_app_admin import HOST, PORT, POST, FakeController, login

SETUP = b"new installer" * 1000
NAME = "fileatlas-9.0.0-windows-x64-setup.exe"
NEW = Release("9.0.0", len(SETUP), f"{DOWNLOAD}v9.0.0/{NAME}", f"{DOWNLOAD}v9.0.0/SHA256SUMS.txt")


def files(sums: str | None = None, setup: bytes = SETUP):  # noqa: ANN201
    sums = sums if sums is not None else f"{hashlib.sha256(SETUP).hexdigest()}  {NAME}\n"
    return lambda url: io.BytesIO(sums.encode() if url == NEW.sums_url else setup)


@pytest.fixture
def make(tmp_path):
    def _make(opener=None, release=NEW, target=tmp_path / "app"):  # noqa: ANN001, ANN202
        launched: list = []
        u = Updater(tmp_path / "updates", fetch=lambda: release, opener=opener or files(), target=lambda: target,
                    launch=lambda setup, where: launched.append((setup.read_bytes(), where)))
        return u, launched
    return _make


def finish(u: Updater) -> dict:
    deadline = time.monotonic() + 10
    while u.state()["phase"] == "downloading" and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.05)  # installing 之後才呼叫 launch
    return u.state()


def test_a_verified_download_is_installed_over_the_current_copy(make, tmp_path):
    u, launched = make()
    assert u.check()["newer"]
    u.install("9.0.0")
    assert finish(u)["phase"] == "installing"
    assert launched == [(SETUP, tmp_path / "app")]
    with pytest.raises(ControlError):  # 安裝程式已經在執行，不能再跑第二個
        u.install("9.0.0")


@pytest.mark.parametrize("opener", [
    files(setup=SETUP[:-1]),                          # 下載不完整
    files(sums=f"{'0' * 64}  {NAME}\n"),              # 內容被換過
    files(sums=f"{hashlib.sha256(SETUP).hexdigest()}  other.exe\n"),  # 檢查碼不是這個檔案的
])
def test_a_file_that_does_not_match_the_checksum_is_never_run(make, tmp_path, opener):
    u, launched = make(opener)
    u.check()
    u.install("9.0.0")
    s = finish(u)
    assert s["phase"] == "failed" and s["error"] and launched == []
    assert not (tmp_path / "updates").exists()  # 不留下可能被誤點的安裝程式


def test_a_broken_connection_is_reported_and_can_be_retried(make):
    def broken(url):  # noqa: ANN001, ANN202
        raise urllib.error.URLError("斷線")
    u, launched = make(broken)
    u.check()
    u.install("9.0.0")
    assert "斷線" in str(finish(u)["error"]) and launched == []
    u._open = files()
    u.install("9.0.0")
    assert finish(u)["phase"] == "installing"


def test_a_setup_that_stops_early_does_not_leave_the_page_waiting(make):
    """安裝成功時這個 App 會被結束；還活著就表示沒有裝成。"""
    u, _ = make()
    u._launch = lambda setup, where: 1
    u.check()
    u.install("9.0.0")
    s = finish(u)
    assert s["phase"] == "failed" and "1" in str(s["error"])


def test_only_a_newer_version_the_user_agreed_to_is_installed(make):
    u, launched = make()
    with pytest.raises(ControlError):  # 還沒檢查過
        u.install("9.0.0")
    u.check()
    with pytest.raises(ControlError):  # 畫面上看到的是別的版本
        u.install("8.0.0")
    for release in (Release("0.0.1", 1, NEW.setup_url, NEW.sums_url), Release("9.0.0", 1, None, None), None):
        old, _ = make(release=release)
        old.check()
        with pytest.raises(ControlError):
            old.install(release.version if release else "9.0.0")
    portable, _ = make(target=None)  # 免安裝版：安裝程式會另外裝出一份
    portable.check()
    with pytest.raises(ControlError):
        portable.install("9.0.0")
    assert launched == []


def test_versions_compare_as_numbers():
    assert parse_version("v0.10.0") > parse_version("0.9.9")
    assert parse_version("v1.0.0rc1") is None  # 試用版不自動提供


def test_only_files_from_this_repo_and_release_are_accepted(monkeypatch):
    def answer(url_of_setup: str):  # noqa: ANN202
        body = {"tag_name": "v9.0.0", "assets": [{"name": NAME, "size": 5, "browser_download_url": url_of_setup},
                                                 {"name": "SHA256SUMS.txt", "browser_download_url": NEW.sums_url}]}
        monkeypatch.setattr(update, "_open", lambda url: io.BytesIO(json.dumps(body).encode()))
        return latest_release()
    assert answer(NEW.setup_url) == Release("9.0.0", 5, NEW.setup_url, NEW.sums_url)
    for bad in (f"https://example.com/{NAME}", NEW.setup_url.replace("v9.0.0/", "v8.0.0/"), NEW.setup_url.replace("https", "http")):
        assert answer(bad).setup_url is None


def test_no_release_is_not_an_error_but_a_failed_check_is(monkeypatch):
    def status(code: int):  # noqa: ANN202
        def fail(url):  # noqa: ANN001, ANN202
            raise urllib.error.HTTPError(url, code, "x", {}, None)
        monkeypatch.setattr(update, "_open", fail)
        return latest_release()
    assert status(404) is None
    with pytest.raises(ControlError):  # 不能說成「已經是最新版本」
        status(403)


def test_the_new_version_does_not_inherit_the_packager_environment(monkeypatch):
    """收到的話，安裝程式啟動的新版會以為自己是舊版的子行程，去找已經被換掉的檔案。"""
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "x")
    monkeypatch.setenv("FILEATLAS_CONFIG", "keep")
    env = child_env()
    assert "_PYI_APPLICATION_HOME_DIR" not in env and env["FILEATLAS_CONFIG"] == "keep"


@pytest.fixture
def client(tmp_path, make_atlas, make):
    (tmp_path / "ws").mkdir()
    atlas = make_atlas(tmp_path / "ws")
    atlas.scan()
    config = tmp_path / "fileatlas.yaml"
    config.write_text("targets: []\n", encoding="utf-8")
    app = create_admin_app(atlas.sf, atlas.settings, FakeController(config), PORT, "one-time-token")
    app.state.updater, launched = make()
    return atlas, login(TestClient(app, base_url=HOST)), launched


def test_installing_needs_the_cookie_and_a_confirmation_and_is_audited(client):
    atlas, c, launched = client
    assert TestClient(c.app, base_url=HOST).post("/api/update/check", headers=POST).status_code == 401
    assert c.get("/api/update").json()["phase"] == "idle"  # 看狀態不會連線
    assert c.post("/api/update/check", headers=POST).json()["latest"] == "9.0.0"
    assert c.post("/api/update/install", json={"version": "9.0.0"}, headers=POST).status_code == 428
    assert launched == []
    assert c.post("/api/update/install", json={"version": "9.0.0", "confirm": True}, headers=POST).status_code == 200
    assert finish(c.app.state.updater)["phase"] == "installing" and len(launched) == 1
    with atlas.sf() as s:
        rows = s.scalars(select(AuditLog).where(AuditLog.tool == "app.update.install").order_by(AuditLog.id))
        assert [r.status for r in rows] == ["error", "ok"]


def test_an_update_waits_for_a_running_plan(client):
    """安裝程式會直接結束服務：檔案搬到一半被中斷，要人工恢復。"""
    atlas, c, launched = client
    c.post("/api/update/check", headers=POST)
    with atlas.sf() as s:
        s.add(Plan(target_id=s.scalar(select(ScanTarget.id)), status="executing", title="搬移", mode_at_submit="organize",
                   rename_at_submit=True, remove_at_submit="none", display_at_submit="clear"))
        s.commit()
    r = c.post("/api/update/install", json={"version": "9.0.0", "confirm": True}, headers=POST)
    assert r.status_code == 400 and "正在執行" in r.json()["detail"] and launched == []
