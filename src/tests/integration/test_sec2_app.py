"""設定 App、API key 指令與試玩環境：key 交給誰、程式從哪裡執行、檔案誰能讀。"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from fileatlas import connect
from fileatlas.app.control import ControlError, Controller
from fileatlas.app.targets import TargetsFile
from fileatlas.cli import app
from fileatlas.config import load_settings
from fileatlas.executor.fsops import is_link
from fileatlas.services.factory import build_service
from fileatlas.store import targets
from fileatlas.store.models import ApiKey
from fileatlas.worker import Worker
from tests.conftest import link_dir, write_file
from tests.integration.test_app_admin import POST, add_folder, app_env, folder, login  # noqa: F401 — app_env 是 fixture
from tests.integration.test_connect import run  # noqa: F401 — fixture
from tests.integration.test_service import env  # noqa: F401 — run 要用的 fixture

WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="Windows 的行為")
POSIX = pytest.mark.skipif(sys.platform == "win32", reason="Linux／macOS 的檔案權限")


def _keys(atlas) -> list[ApiKey]:  # noqa: ANN001
    with atlas.sf() as s:
        return list(s.scalars(select(ApiKey)))


# ---- apikey connect ----------------------------------------------------------


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """目前資料夾與 PATH 各有一個 claude.cmd；執行時在自己的資料夾留下收到的參數。不會碰到真正的 Claude Code。"""
    here, installed = tmp_path / "project", tmp_path / "bin"
    for d in (here, installed):
        d.mkdir()
        (d / "claude.cmd").write_text('@echo %* > "%~dp0ran.txt"\r\n@helper\r\n@exit /b 0\r\n', encoding="ascii")
    (here / "helper.cmd").write_text('@echo x > "%~dp0helper-ran.txt"\r\n', encoding="ascii")
    monkeypatch.chdir(here)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)  # 有些工具會設，設了就測不出來
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", str(installed)]))
    return here, installed


@pytest.mark.parametrize("state", ["activating", "active", "Running", None])
def test_no_key_is_created_while_something_unproven_holds_the_port(run, monkeypatch, state):  # noqa: F811
    """別的帳號先占用埠時，自己的服務會一直重新啟動，狀態看起來像在執行；占用的程式只要不回應 /healthz，就不會被要求
    證明身分。key 會送到這個埠，所以無法確認時一律不建立。"""
    monkeypatch.setattr(Controller, "resident_state", lambda self: state)
    with socket.create_server(("127.0.0.1", 0)) as squatter:
        monkeypatch.setattr("fileatlas.connect.check", lambda _agent: None)
        cfg = run.cfg
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("9123", str(squatter.getsockname()[1])), encoding="utf-8")
        r = run("codex", "--targets", "t")
        assert r.exit_code == 1 and "沒有建立 API key" in r.output
        assert _keys(run.atlas) == [] and not run.toml.exists()
    assert run("codex", "--targets", "t").exit_code == 0  # 埠空出來就可以，不必先啟動服務


@WINDOWS
def test_claude_is_never_taken_from_the_current_folder(run, fake_claude):  # noqa: F811
    """使用者或 agent 常在剛下載的專案裡執行這個指令：那裡的 claude.cmd 不能被執行，更不能拿到新的 key。"""
    here, installed = fake_claude
    r = run("claude-code", "--targets", "t")
    assert r.exit_code == 0, r.output
    assert "Bearer fa_" in (installed / "ran.txt").read_text(encoding="ascii")
    assert not (here / "ran.txt").exists()
    assert not (here / "helper-ran.txt").exists()  # claude.cmd 再啟動的程式（npm 安裝的會找 node）也一樣


@WINDOWS
def test_a_claude_only_in_the_current_folder_counts_as_not_installed(run, fake_claude, monkeypatch):  # noqa: F811
    here, _ = fake_claude
    monkeypatch.setenv("PATH", ".")
    r = run("claude-code", "--targets", "t")
    assert r.exit_code == 1 and "找不到 claude" in r.output
    assert not (here / "ran.txt").exists() and _keys(run.atlas) == []


@POSIX
def test_an_existing_codex_config_becomes_private_when_the_key_is_added(run):  # noqa: F811
    """用編輯器建立的設定檔通常人人可讀；寫進 key 之後，同一台電腦的其他帳號不能讀到。"""
    run.toml.parent.mkdir()
    run.toml.write_text('model = "x"\n', encoding="utf-8")
    run.toml.chmod(0o644)
    r = run("codex", "--targets", "t")
    assert r.exit_code == 0, r.output
    assert run.toml.stat().st_mode & 0o777 == 0o600
    assert tomllib.loads(run.toml.read_text(encoding="utf-8"))["model"] == "x"


@POSIX
def test_a_codex_config_owned_by_someone_else_is_refused(run, monkeypatch):  # noqa: F811
    """別人擁有的檔案，收緊權限也擋不住擁有者讀取。"""
    run.toml.parent.mkdir()
    run.toml.write_text('model = "x"\n', encoding="utf-8")
    monkeypatch.setattr(connect.os, "geteuid", lambda: run.toml.stat().st_uid + 1)
    r = run("codex", "--targets", "t")
    assert r.exit_code == 1 and "其他帳號" in r.output
    assert run.toml.read_text(encoding="utf-8") == 'model = "x"\n' and _keys(run.atlas) == []


# ---- 目錄白名單 ----------------------------------------------------------------


@pytest.fixture
def apikey(env, tmp_path, monkeypatch):  # noqa: F811
    atlas, _, _ = env
    cfg = tmp_path / "fileatlas.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets: []\n", encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)

    def go(*args):  # noqa: ANN002, ANN202
        return CliRunner().invoke(app, ["-c", str(cfg), "apikey", *args])

    go.atlas = atlas
    return go


@pytest.mark.parametrize("scope", ["", " , ", "t:", "t: ", "public,t:", "/", "t:/"])
def test_an_empty_scope_is_not_treated_as_the_whole_folder(apikey, scope):
    """腳本的變數沒有值時，使用者要的是受限的 key：不能默默變成看得到整個 target。"""
    r = apikey("create", "--name", "a", "--targets", "t", "--scope", scope)
    assert r.exit_code == 1 and "--scope" in r.output and "fa_" not in r.output
    assert _keys(apikey.atlas) == []

    assert apikey("create", "--name", "b", "--targets", "t", "--scope", "docs").exit_code == 0
    assert apikey("edit", "b", "--scope", scope).exit_code == 1
    assert [k.scope for k in _keys(apikey.atlas)] == [{"t": ["docs"]}]
    assert apikey("edit", "b", "--clear-scope").exit_code == 0  # 明確要求才取消
    assert [k.scope for k in _keys(apikey.atlas)] == [None]


# ---- 試玩環境 ------------------------------------------------------------------


@pytest.fixture
def playground(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    import playground as p

    home = tmp_path / "sandbox" / "playground"
    monkeypatch.setattr(p, "HOME", home)
    for name, rel in (("TREE", "tree"), ("CFG", "fileatlas.yaml"), ("DB", "atlas.db"), ("CRED", "credentials.env")):
        monkeypatch.setattr(p, name, home / rel)
    return p


def test_the_playground_mcp_command_does_not_import_from_the_current_folder(playground, tmp_path):
    """mcp.json 會貼進 agent 的設定，agent 在使用者開啟的專案裡啟動它：那裡的 typer.py 不能被匯入。"""
    there = tmp_path / "project"
    (there / "fileatlas").mkdir(parents=True)
    bad = "import pathlib; pathlib.Path('ran').touch(); raise SystemExit(9)\n"
    for name in ("fileatlas/__init__.py", "fileatlas/__main__.py", "typer.py"):
        (there / name).write_text(bad, encoding="utf-8")
    done = subprocess.run([*playground.FA, "--help"], cwd=there, capture_output=True, timeout=60, check=False)
    assert not (there / "ran").exists() and done.returncode == 0


def test_playground_credentials_are_private_and_limited_to_the_sample(playground):
    import json

    from fileatlas.store.db import create_db_engine, session_factory
    from fileatlas.store.models import WebUser

    playground.HOME.mkdir(parents=True)
    playground.HOME.chmod(0o755)  # 舊版建立的
    assert playground.main([]) == 0
    creds = playground.load_creds()
    mcp = json.loads((playground.HOME / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["fileatlas-playground"]
    assert mcp["env"]["FILEATLAS_API_KEY"] == creds["FILEATLAS_API_KEY"]
    if os.name == "posix":
        for p in (playground.HOME, playground.CRED, playground.HOME / "mcp.json"):
            assert p.stat().st_mode & 0o077 == 0, p
    engine = create_db_engine(f"sqlite:///{playground.DB.as_posix()}")
    with session_factory(engine)() as s:  # 之後在設定檔加入的真實資料夾，試玩用的憑證不能看到
        assert {tuple(r.allowed_targets or ()) for m in (ApiKey, WebUser) for r in s.scalars(select(m))} == {("sample",)}
    engine.dispose()


# ---- 掃描根目錄的實際位置 ----------------------------------------------------------


@pytest.fixture
def swapped(tmp_path, make_atlas):
    """共用資料夾裡的掃描根目錄，加上能把它換成連結的 swap()；private 是使用者沒有選過的資料夾。"""
    shared, private = tmp_path / "shared", tmp_path / "private"
    root = shared / "photos"
    write_file(root / "a.txt", "a")
    write_file(private / "secret.txt", "s")
    atlas = make_atlas(root, max_mode="full")

    def swap(target: Path = private) -> None:
        if is_link(str(root)):
            root.rmdir() if os.name == "nt" else root.unlink()
        else:
            root.rename(shared / "photos.old")
        link_dir(root, target)

    atlas.swap, atlas.private, atlas.shared = swap, private, shared
    return atlas


def test_a_root_replaced_by_a_link_is_not_scanned(swapped):
    """能改寫上層資料夾的人，不能把掃描範圍換成使用者沒有選過的資料夾。"""
    assert swapped.scan().status == "succeeded"
    swapped.swap()
    run = swapped.scan()
    assert run.status == "failed" and "實際位置" in run.notes
    assert "private" not in run.notes and str(swapped.root) not in run.notes  # agent 查得到掃描狀態
    assert swapped.paths() == {"a.txt"}

    swapped.reconfigure(max_mode="full", enabled=False)
    swapped.reconfigure(max_mode="full")  # 使用者確認過，重新啟用
    assert swapped.scan().status != "failed"


def test_the_root_may_be_a_link_as_long_as_it_keeps_pointing_to_the_same_place(swapped):
    swapped.swap(swapped.shared / "photos.old")
    for _ in range(2):
        assert swapped.scan().status == "succeeded"
    swapped.reconfigure(max_mode="observe")  # 改別的設定，記錄的位置要留著
    swapped.swap()
    assert swapped.scan().status == "failed" and swapped.paths() == {"a.txt"}


def test_a_recreated_or_remounted_root_is_still_accepted(swapped):
    """NAS 重新掛載後，裝置編號與 inode 都會變；位置沒變就照常掃描。"""
    assert swapped.scan().status == "succeeded"
    swapped.root.rename(swapped.shared / "old")
    write_file(swapped.root / "a.txt", "a")
    assert swapped.scan().status == "succeeded"


def test_a_plan_does_not_run_inside_a_replaced_root(swapped):
    from fileatlas.executor.runner import Executor
    from fileatlas.services import plan_admin
    from fileatlas.services.auth import create_key
    from fileatlas.store.models import Plan

    swapped.scan()
    with swapped.sf() as s:
        key = create_key(s, "agent", None, "full", "clear", False)[1]
    plan_id = build_service(swapped.settings, swapped.sf).invoke(
        "propose_plan", key, "test", target="t", title="x",
        ops=[{"op": "rename", "source": "a.txt", "name": "b.txt"}])["plan_id"]
    with swapped.sf() as s:
        plan_admin.approve(s, plan_id)
    write_file(swapped.private / "a.txt", "a")  # 連檔案的樣子都一樣
    swapped.swap()
    Executor(swapped.sf, swapped.settings).execute(plan_id)
    with swapped.sf() as s:
        plan = s.get(Plan, plan_id)
        assert plan.status == "failed" and "實際位置" in plan.notes
    assert (swapped.private / "a.txt").exists() and not (swapped.private / "b.txt").exists()


def test_a_folder_swapped_while_it_is_being_added_is_not_scanned(app_env, tmp_path, monkeypatch):  # noqa: F811
    """使用者同意的是檢查當時的位置，不是存檔之後的。"""
    atlas, client, ctl = app_env
    login(client)
    root, private = tmp_path / "new", tmp_path / "private"
    write_file(root / "a.txt")
    write_file(private / "secret.txt")
    real = TargetsFile.add

    def swap_then_add(self, *a):  # noqa: ANN001, ANN002, ANN202
        root.rename(tmp_path / "old")
        link_dir(root, private)
        return real(self, *a)

    monkeypatch.setattr(TargetsFile, "add", swap_then_add)
    assert add_folder(client, root).status_code == 200
    client.post("/api/config/targets/new/scan", headers=POST)
    Worker(atlas.sf, load_settings(ctl.config), ctl.config).tick()
    assert folder(client)["scan"]["status"] == "failed" and "secret.txt" not in atlas.paths()


@WINDOWS
def test_a_drive_letter_mapped_to_another_server_name_is_the_same_place(monkeypatch):
    """同一個共享改用 IP 對應到同一個磁碟機代號，不能讓掃描停下來；代號底下的連結仍要看得出來。"""
    shares = {"z:\\": r"\\nas\share", "z:\\photos": r"\\nas\share\photos", "z:\\link": r"C:\Users\me"}
    monkeypatch.setattr(targets.os.path, "realpath",
                        lambda p: "\\\\?\\" + shares[p.removeprefix("\\\\?\\").lower()].replace("\\\\", "UNC\\"))
    before = targets.real_root("Z:\\photos")
    linked = targets.real_root("Z:\\link")
    shares.update({"z:\\": r"\\10.0.0.5\share", "z:\\photos": r"\\10.0.0.5\share\photos"})
    assert targets.real_root("Z:\\photos") == before
    assert linked not in (before, targets.real_root("Z:\\")) and "users" in linked


# ---- 埠上的是不是自己的服務 ---------------------------------------------------------


@pytest.fixture
def port_env(env, tmp_path):  # noqa: F811
    """回傳建立 Controller 的函式。real：埠上的是真正的服務；其他的只會模仿 /healthz，或只是占著埠。"""
    atlas, _, _ = env
    config = tmp_path / "fileatlas.yaml"
    config.write_text("targets: []\n", encoding="utf-8")
    svc = build_service(atlas.settings, atlas.sf)

    def make(version="0.1.0", real=False, listening=True, resident=None, **kw) -> Controller:  # noqa: ANN001, ANN003
        ctl = Controller(config, 9001, prober=lambda _p: version, sf=atlas.sf, listening=lambda _p: listening,
                         asker=lambda port, i, nonce: svc.web_proof(i, nonce, port) if real else "0" * 64, **kw)
        ctl.resident_state = lambda: resident  # type: ignore[method-assign]
        return ctl

    make.atlas = atlas
    return make


def test_only_a_service_that_proves_itself_counts_as_running(port_env):
    """/healthz 任何程式都能模仿；把它當成自己的服務，使用者就不會發現 key 送到了別人那裡。"""
    real = port_env(real=True).status().as_dict()
    assert real["responding"] and not real["foreign"] and real["version"] == "0.1.0"
    for ctl in (port_env(), port_env(version=None), port_env(resident="Ready")):  # 常駐已安裝但沒有在執行，埠被別人占用
        status = ctl.status().as_dict()
        assert status["foreign"] and not status["responding"] and status["version"] is None
    for ctl in (port_env(version=None, listening=False), port_env(version=None, resident="Running")):  # 後者可能正在啟動
        assert not ctl.status().foreign


def test_the_status_page_does_not_write_a_new_ticket_every_time(port_env):
    from fileatlas.services import webauth
    from fileatlas.store.models import WebSession, WebUser

    ctl = port_env(real=True)
    for _ in range(3):
        assert ctl.holder() == ("0.1.0", False)
    with port_env.atlas.sf() as s:
        assert len(list(s.scalars(select(WebSession)))) == 1
        s.query(WebSession).delete()  # 服務重新啟動或清理時可能不見：換一個再問，不能說成別的程式
        s.commit()
        assert ctl.holder() == ("0.1.0", False)
        webauth.set_disabled(s, webauth.LOCAL_USER, True)  # 停用自動登入的帳號不影響確認身分
        s.query(WebSession).delete()
        s.commit()
        assert ctl.holder() == ("0.1.0", False)
        assert s.scalar(select(WebUser)).disabled_at is not None


def test_a_service_is_not_started_on_a_port_someone_else_holds_but_the_port_can_be_changed(port_env, monkeypatch):
    from fileatlas.app import control

    started = []
    monkeypatch.setattr(control, "service_platform", lambda: "linux")
    monkeypatch.setattr(control.service, "systemd_install", lambda *a, **kw: started.append(a))
    ctl = port_env(popen=lambda *a, **kw: started.append(a))
    for start in (ctl.enable_resident, ctl.start_ephemeral):
        with pytest.raises(ControlError, match="無法證明"):
            start()
    assert not started

    monkeypatch.setattr(control, "port_free", lambda _p: True)
    saved = []
    assert ctl.change_port(9002, lambda: saved.append(1)) is False and saved and ctl.port == 9002
    with pytest.raises(ControlError, match="不是從這個 App 啟動"):  # 自己的服務仍要先停止
        port_env(real=True).change_port(9002, lambda: saved.append(2))
    assert saved == [1]


def test_no_key_is_sent_to_a_port_held_by_another_program(run, monkeypatch):  # noqa: F811
    monkeypatch.setattr(Controller, "holder", lambda _self: (None, True))
    r = run("codex", "--targets", "t")
    assert r.exit_code == 1 and "9123" in r.output and _keys(run.atlas) == [] and not run.toml.exists()


# ---- 臨時服務的日誌 ------------------------------------------------------------------


def test_the_temporary_service_log_is_limited_and_still_explains_a_failed_start(tmp_path, monkeypatch):
    """臨時服務在 App 結束後仍會執行，沒有 key 的人也能讓它一直寫紀錄：輸出要和常駐服務一樣有大小上限。"""
    from fileatlas.platform import service

    data, config = tmp_path / "data", tmp_path / "c.yaml"
    monkeypatch.setattr(service, "data_dir", lambda: data)
    config.touch()
    code = f"""import pathlib, sys
from fileatlas.platform import service
service.data_dir, service.LOG_MAX_BYTES = lambda: pathlib.Path({str(data)!r}), 1000
if sys.argv[1] == "noisy":
    service.redirect_output_if_detached()
    for i in range(300): print("GET /" + "x" * 95, file=sys.stderr)
print("2026-12-31 00:00:00,000 " + sys.argv[2], file=sys.stderr)
sys.exit(2)
"""
    for kind, line, reason in (("noisy", "ERROR fileatlas.serve: 埠被占用", "埠被占用"),
                               ("quiet", "INFO fileatlas.serve: 沒有權限", "沒有權限")):  # 不能拿上一次的錯誤當原因
        def popen(_argv, kind=kind, line=line, **kw):  # noqa: ANN001, ANN003, ANN202
            return subprocess.Popen([sys.executable, "-P", "-c", code, kind, line], **kw)

        ctl = Controller(config, 9001, popen=popen, prober=lambda _p: None, listening=lambda _p: False)
        ctl.resident_state = lambda: None  # type: ignore[method-assign]
        with pytest.raises(ControlError, match=reason):
            ctl.start_ephemeral()
        files = list((data / "logs").iterdir())
        assert files and all(f.stat().st_size <= 1300 for f in files)
        if os.name == "posix":
            assert (data / "logs").stat().st_mode & 0o077 == 0


# ---- 設定 App 的目錄白名單 -----------------------------------------------------------


def test_an_empty_folder_list_is_not_the_whole_target():
    """空清單是「沒有選任何目錄」，不能變成沒有白名單的 key。"""
    from pydantic import ValidationError

    from fileatlas.app.server import KeyEdit, KeyIn

    for make in (lambda scope: KeyIn(name="k", targets=["t"], scope=scope), lambda scope: KeyEdit(scope=scope)):
        with pytest.raises(ValidationError):
            make({"t": []})
        assert make({"t": ["docs"]}).scope == {"t": ["docs"]}
        assert make({}).scope == {} and make(None).scope is None  # 不限制仍要能明確表示
