"""專案檢視時發現的問題：undo 的狀態與結束碼、格式錯誤的 cursor、終端機輸出的控制字元。"""

from __future__ import annotations

import shutil
import sqlite3
import subprocess

import pytest
from sqlalchemy import select

from fileatlas.config import Settings, TargetConfig
from fileatlas.executor import fsops, quarantine
from fileatlas.executor.export import export_script
from fileatlas.executor.runner import Executor, ExecutorError
from fileatlas.services import plan_admin
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import create_key
from fileatlas.services.errors import BadRequest, Forbidden, NotFound
from fileatlas.services.masking import Masker
from fileatlas.services.shaping import encode_cursor
from fileatlas.store.models import AuditLog, Entry, Plan, PlanOp, QuarantineItem, ScanError, ScanRun, utcnow
from fileatlas.store.targets import sync_targets
from fileatlas.surveyor import runner as scan_mod
from fileatlas.worker import Worker
from tests.conftest import write_file
from tests.integration.test_executor import op_states, ws  # noqa: F401 — ws 是 fixture
from tests.integration.test_executor_safety import (  # noqa: F401 — cli 是 fixture
    cli,
    crash_at,
    make_stale,
    plan_status,
    replaceable,
    run_until_crash,
)
from tests.integration.test_service import env  # noqa: F401 — fixture


# ---- undo ---------------------------------------------------------------


def test_undo_of_a_plan_that_did_nothing_keeps_it_failed(ws):  # noqa: F811
    """第一步就失敗、什麼都沒動過：標成「已還原」會讓人以為執行過。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    write_file(root / "inbox" / "a.txt", "changed")
    assert ex.execute(pid) == "failed"
    with pytest.raises(ExecutorError, match="沒有已完成的操作"):
        ex.undo(pid)
    with atlas.sf() as s:
        assert s.get(Plan, pid).status == "failed"


@pytest.mark.parametrize("args", [[], ["--op", "1"]])
def test_failed_undo_exits_nonzero_and_is_audited_as_error(cli, args):  # noqa: F811
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    ex.execute(pid)
    write_file(root / "inbox" / "a.txt", "原位置又有了新檔案")
    r = run("plan", "undo", str(pid), "--yes", *args)
    assert r.exit_code == 1 and "undo 失敗" in r.output
    with atlas.sf() as s:
        assert s.scalar(select(AuditLog.status).where(AuditLog.tool == "plan.undo")) == "error"


def test_undo_of_one_step_succeeds_even_though_the_plan_is_only_partly_undone(cli):  # noqa: F811
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a2.txt"},
                {"op": "rename", "source": "inbox/b.txt", "name": "b2.txt"}])
    ex.execute(pid)
    assert run("plan", "undo", str(pid), "--op", "1", "--yes").exit_code == 0


# ---- cursor -------------------------------------------------------------

BIG = 2**70
SEARCH = {"s": "path", "o": "asc"}


@pytest.mark.parametrize("tool,cursor", [
    ("find_duplicates", {"offset": "abc"}), ("find_duplicates", {"offset": None}), ("find_duplicates", {"offset": [1]}),
    ("find_duplicates", {"offset": -1}), ("find_duplicates", {"offset": BIG}), ("find_duplicates", {}),
    ("get_changes", {"before": "abc"}), ("get_changes", {"before": {}}), ("get_changes", {"before": BIG}),
    ("get_changes", {"before": True}),
    ("search_files", SEARCH), ("search_files", {**SEARCH, "k": "a"}), ("search_files", {**SEARCH, "id": 1}),
    ("search_files", {**SEARCH, "k": None, "id": 1}), ("search_files", {**SEARCH, "k": 5, "id": 1}),
    ("search_files", {**SEARCH, "k": "a", "id": "x"}), ("search_files", {**SEARCH, "k": "a\x00", "id": 1}),
    ("search_files", {**SEARCH, "k": "\ud800", "id": 1}),
])
def test_malformed_cursor_is_a_bad_request(env, tool, cursor):  # noqa: F811
    _, svc, key = env
    with pytest.raises(BadRequest, match="cursor"):
        svc.invoke(tool, key("k"), "test", target="t", cursor=encode_cursor(cursor))


@pytest.mark.parametrize("raw", ["不是 base64", "e30", "W10", "WyJ" * 5, "W1tb" * 20000],
                         ids=["text", "empty", "list", "cut", "deep"])
def test_garbage_cursor_is_a_bad_request(env, raw):  # noqa: F811
    _, svc, key = env
    with pytest.raises(BadRequest, match="cursor"):
        svc.invoke("search_files", key("k"), "test", target="t", cursor=raw)


@pytest.mark.parametrize("sort,order", [("size", "desc"), ("modified", "asc"), ("name", "desc")])
def test_valid_cursors_still_page_through_everything(env, sort, order):  # noqa: F811
    _, svc, key = env
    k = key("k")
    seen, cursor = [], None
    while True:
        r = svc.invoke("search_files", k, "test", target="t", kind="any", sort=sort, order=order, limit=2, cursor=cursor)
        seen += [i["id"] for i in r["items"]]
        cursor = r["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(set(seen)) == r["total"] > 2


# ---- MCP 的類型篩選 ----------------------------------------------------------


def test_mcp_can_filter_changes_by_quarantined():
    """紀錄裡有 quarantined，工具的參數定義也要讓 agent 選得到。"""
    import asyncio

    from fileatlas.mcp.server import create_actions

    tools = {t.name: t for t in asyncio.run(create_actions(None).list_tools())}
    assert "quarantined" in str(tools["get_changes"].parameters)


# ---- 終端機輸出 -------------------------------------------------------------

EVIL = "x\x1b[2J\r\u202egpj.exe"


def test_lists_do_not_print_control_characters_from_names_or_agents(cli):  # noqa: F811
    """檔名與 agent 填的文字會出現在這些清單；控制字元可以清掉畫面或偽造內容。"""
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a2.txt"}])
    ex.execute(pid)
    with atlas.sf() as s:
        s.add(AuditLog(caller=EVIL, interface="rest", tool="search_files", params={"q": EVIL}, status="error", error=EVIL,
                       duration_ms=1))
        s.add(ScanError(run_id=1, rel_path=EVIL, error_type="io", message=EVIL))
        op = s.scalar(select(PlanOp).where(PlanOp.plan_id == pid))
        op.error, op.src_rel_path = EVIL, EVIL
        s.add(QuarantineItem(target_id=1, plan_id=pid, plan_op_id=op.id, kind="file", original_rel_path=EVIL,
                             quarantine_rel_path="q", expires_at=utcnow()))
        s.commit()
    for args in (["audit", "list", "--params"], ["runs", "show", "1"], ["oplog"], ["quarantine", "list"]):
        r = run(*args)
        assert r.exit_code == 0, r.output
        assert "gpj.exe" in r.output, args
        assert not {"\x1b", "\u202e"} & set(r.output) and "\r" not in r.output.replace("\r\n", "\n"), args


# ---- 匯出的 PowerShell 腳本 ----------------------------------------------------


@pytest.mark.skipif(shutil.which("powershell") is None, reason="需要 Windows PowerShell")
def test_exported_ps1_treats_curly_quotes_in_names_as_text(ws, tmp_path):  # noqa: F811
    """PowerShell 把 U+2018～U+201B 也當成單引號：檔名不能結束字串，否則其中的文字會被當成指令執行。"""
    atlas, root, plan, _ = ws
    atlas.reconfigure(max_mode="observe")
    marker = tmp_path / "injected"
    names = [f"a{q}; New-Item {marker.name} -ItemType File; {q}b.txt" for q in "\u2018\u2019\u201a\u201b'"]
    for n in names:
        write_file(root / "inbox" / n, n)
    atlas.scan()
    pid = plan([{"op": "move", "source": f"inbox/{n}", "dest_dir": ""} for n in names])
    script = tmp_path / "p.ps1"
    with atlas.sf() as s:
        script.write_bytes(export_script(s, pid, "ps1"))
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                       cwd=tmp_path, capture_output=True, check=False)
    assert not marker.exists()
    assert r.returncode == 0, r.stderr
    assert [(root / n).read_text(encoding="utf-8") for n in names] == names


# ---- 含敏感檔的資料夾 ----------------------------------------------------------


FOLDER_OPS = [
    {"op": "move", "source": "inbox/sub", "dest_dir": ""},
    {"op": "rename", "source": "inbox/sub", "name": "sub2"},
    {"op": "remove", "source": "inbox/sub"},
]


@pytest.mark.parametrize("op", FOLDER_OPS, ids=lambda o: o["op"])
def test_folder_containing_a_sensitive_file_cannot_be_planned(ws, op):  # noqa: F811
    """敏感檔不能成為操作對象：經由上層資料夾一起動到也不行。"""
    atlas, root, plan, _ = ws
    write_file(root / "inbox" / "sub" / "deep" / ".env", "SECRET=1")
    atlas.scan()
    with pytest.raises(Forbidden, match="敏感檔"):
        plan([op])


@pytest.mark.parametrize("op", FOLDER_OPS, ids=lambda o: o["op"])
@pytest.mark.parametrize("scanned", [True, False])
def test_sensitive_file_added_after_approval_stops_the_step(ws, op, scanned):  # noqa: F811
    """核准之後才出現的敏感檔，不論掃描過沒有，Executor 都不能動。"""
    atlas, root, plan, ex = ws
    pid = plan([op])
    write_file(root / "inbox" / "sub" / "deep" / "id_rsa", "KEY")
    if scanned:
        atlas.scan()
    assert ex.execute(pid) == "failed"
    assert (root / "inbox" / "sub" / "deep" / "id_rsa").read_text() == "KEY"


def test_plan_cannot_be_approved_after_a_sensitive_file_appears(ws):  # noqa: F811
    atlas, root, plan, _ = ws
    pid = plan([FOLDER_OPS[0]], approve=False)
    write_file(root / "inbox" / "sub" / ".env", "SECRET=1")
    atlas.scan()
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="敏感檔"):
        plan_admin.approve(s, pid)


def test_excluded_folders_do_not_block_moving_their_parent(ws):  # noqa: F811
    """被排除的資料夾本來就不在索引中（套件常附測試用的 *.pem）：不能讓提得出的 Plan 永遠執行不了。"""
    atlas, root, plan, ex = ws
    write_file(root / "inbox" / "sub" / "node_modules" / "pkg" / "test.pem", "x")
    atlas.scan()
    assert ex.execute(plan([FOLDER_OPS[0]])) == "succeeded"
    assert (root / "sub" / "node_modules" / "pkg" / "test.pem").exists()


def test_scoped_key_does_not_learn_of_sensitive_files_outside_its_scope(ws):  # noqa: F811
    atlas, root, _, _ = ws
    write_file(root / "inbox" / ".env", "SECRET=1")
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, k = create_key(s, "scoped", None, "full", "clear", False, scope={"t": ["inbox/sub"]})
    with pytest.raises(Forbidden) as exc:
        svc.invoke("propose_plan", k, "test", target="t", title="t", ops=[{"op": "remove", "source": "inbox"}])
    assert "敏感檔" not in str(exc.value)


# ---- 取代的還原 ----------------------------------------------------------------


def _replaced(ws):  # noqa: ANN001, ANN202, F811
    atlas, root, plan, ex = ws
    write_file(root / "a.txt", "old!")
    replaceable(atlas)
    atlas.scan()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "", "replace": True}])
    ex = Executor(atlas.sf, atlas.settings)
    assert ex.execute(pid) == "succeeded"
    return atlas, root, ex, pid


def test_undo_of_a_replace_whose_old_file_was_purged_changes_nothing(ws):  # noqa: F811
    atlas, root, ex, pid = _replaced(ws)
    with atlas.sf() as s:
        quarantine.purge(s, atlas.settings, s.scalar(select(QuarantineItem)))
    ex.undo(pid)
    assert op_states(atlas, pid) == [("move", "done")]
    assert (root / "a.txt").read_text() == "aaa" and not (root / "inbox" / "a.txt").exists()
    assert atlas.entry("a.txt") is not None and atlas.entry("inbox/a.txt") is None


def test_undo_of_a_replace_can_be_retried_after_the_old_file_failed_to_move(ws, monkeypatch):  # noqa: F811
    """搬回來源之後才失敗：磁碟要回到執行後的狀態，和索引一致，之後才能再還原一次。"""
    atlas, root, ex, pid = _replaced(ws)
    real = fsops.move

    def locked(src, *args):  # noqa: ANN001, ANN202
        if ".fileatlasdelete" in src:
            raise PermissionError(13, "locked")
        real(src, *args)

    monkeypatch.setattr(fsops, "move", locked)
    ex.undo(pid)
    assert (root / "a.txt").read_text() == "aaa" and not (root / "inbox" / "a.txt").exists()
    monkeypatch.setattr(fsops, "move", real)
    assert ex.undo(pid) == "undone"
    assert (root / "a.txt").read_text() == "old!" and (root / "inbox" / "a.txt").read_text() == "aaa"


# ---- 中斷的 Plan 與設定 ----------------------------------------------------------


def test_interrupted_plan_of_a_removed_target_does_not_stop_the_worker(ws, tmp_path, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    with monkeypatch.context() as m:
        crash_at(m, fsops, "move")
        run_until_crash(ex, pid)
    make_stale(atlas, pid)
    write_file(tmp_path / "other" / "x.txt")
    others = Settings(database_url=atlas.db_url, targets=[TargetConfig(name="other", root=tmp_path / "other")])
    with atlas.sf() as s:
        sync_targets(s, others)
    w = Worker(atlas.sf, others)
    run_id = w.enqueue_scan("other")
    w.tick()
    with atlas.sf() as s:
        assert s.get(ScanRun, run_id).status == "succeeded"
    assert plan_status(atlas, pid) == "executing"  # 沒有設定就不能判斷，等設定加回來再復原
    with atlas.sf() as s:
        sync_targets(s, atlas.settings)
    Worker(atlas.sf, atlas.settings).tick()
    assert plan_status(atlas, pid) == "failed"


# ---- 非 ASCII 大寫名稱 -----------------------------------------------------------


@pytest.mark.parametrize("folder", ["Документы", "Été", "ＡＢＣ"])
def test_names_with_non_ascii_capitals_match_when_case_is_ignored(tmp_path, make_atlas, folder):
    write_file(tmp_path / "r" / folder / "x.txt", "x")
    write_file(tmp_path / "r" / "y.txt", "y")
    write_file(tmp_path / "r" / "z" / "x.txt", "z")
    atlas = make_atlas(tmp_path / "r", case_sensitive=False, max_mode="full")
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, scoped = create_key(s, "scoped", None, "observe", "clear", False, scope={"t": [folder]})
        _, k = create_key(s, "k", None, "full", "clear", False)
    found = svc.invoke("search_files", scoped, "test", target="t")
    assert [i["path"] for i in found["items"]] == [f"{folder}/x.txt"]
    assert svc.invoke("list_targets", scoped, "test")["items"][0]["files"] == 1

    def propose(source, dest):  # noqa: ANN001, ANN202
        return svc.invoke("propose_plan", k, "test", target="t", title="t",
                          ops=[{"op": "move", "source": source, "dest_dir": dest}])

    assert propose("y.txt", folder.lower())["status"] == "pending_approval"
    with pytest.raises(BadRequest, match="已存在"):
        propose("z/x.txt", folder)


# ---- 掃描與查詢同時進行 ------------------------------------------------------------


def _can_write(db_url: str) -> bool:
    con = sqlite3.connect(db_url.removeprefix("sqlite:///"), timeout=0, isolation_level=None)
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        con.close()


def test_reading_files_does_not_hold_the_sqlite_write_lock(tree, make_atlas, monkeypatch):
    """每個查詢都要寫 audit_log：讀大檔或列舉慢速 NAS 時占著寫入鎖，agent 的查詢會全部失敗。"""
    atlas = make_atlas(tree)
    if not atlas.db_url.startswith("sqlite"):
        pytest.skip("只有 SQLite 是整個資料庫一把寫入鎖")
    atlas.settings.extract_workers, atlas.settings.extract_batch = 1, 2
    monkeypatch.setattr(scan_mod, "MAX_LOCK_SECONDS", -1, raising=False)  # 每個資料夾都提交；0 不行，計時器可能還沒前進
    free = {"read": [], "list": []}
    run_job, list_dir = scan_mod.run_job, scan_mod.list_dir

    def reading(*args):  # noqa: ANN002, ANN202
        free["read"].append(_can_write(atlas.db_url))
        return run_job(*args)

    def listing(*args):  # noqa: ANN002, ANN202
        free["list"].append(_can_write(atlas.db_url))
        return list_dir(*args)

    monkeypatch.setattr(scan_mod, "run_job", reading)
    monkeypatch.setattr(scan_mod, "list_dir", listing)
    assert atlas.scan().status == "succeeded"
    assert len(free["read"]) == 6 and all(free["read"])
    assert len(free["list"]) == 4 and all(free["list"][1:])  # 第一次之前剛建立根目錄


@pytest.mark.parametrize("racy", [False, True])
def test_changed_file_is_read_again_if_the_scan_was_killed_before_reading_it(tree, make_atlas, monkeypatch, racy):
    """讀檔前已先寫入新的大小與時間：此時中斷，下次掃描不能以為這個檔案已經讀過。"""
    atlas = make_atlas(tree)
    atlas.scan()
    old = atlas.entry("docs/a.txt").hash_xx
    if racy:  # 上次掃描時檔案可能還在寫入，大小與時間沒變也要複查
        write_file(tree / "docs" / "a.txt", "HELLO")
        with atlas.sf() as s:
            s.scalar(select(Entry).where(Entry.rel_path == "docs/a.txt")).needs_recheck = True
            s.commit()
    else:
        write_file(tree / "docs" / "a.txt", "changed content")
    with monkeypatch.context() as m:
        def killed(*_):  # noqa: ANN002, ANN202
            raise KeyboardInterrupt

        m.setattr(scan_mod, "run_job", killed)
        with pytest.raises(KeyboardInterrupt):
            atlas.scan()
    atlas.scan()
    e = atlas.entry("docs/a.txt")
    assert e.hash_xx not in (None, old) and not e.needs_recheck


# ---- masked 與未掃描的 target ------------------------------------------------------


@pytest.mark.parametrize("display", ["clear", "masked"])
def test_target_without_a_scan_yet_is_reported_as_not_found(tree, make_atlas, display):
    atlas = make_atlas(tree)
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, k = create_key(s, "k", None, "observe", display, False)
    for path in ("", "docs"):
        with pytest.raises(NotFound):
            svc.invoke("get_tree", k, "test", target="t", path=path)
