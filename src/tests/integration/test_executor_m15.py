"""M15a 的 Executor 變更：安全移除改到 .fileatlasdelete（D41）、永久移除（D42）。"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import select, update
from typer.testing import CliRunner

from fileatlas.cli import app
from fileatlas.executor import quarantine
from fileatlas.executor import runner as runner_mod
from fileatlas.executor.runner import Executor, ExecutorError
from fileatlas.services import plan_admin
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import create_key
from fileatlas.services.errors import BadRequest, Forbidden
from fileatlas.services.masking import Masker
from fileatlas.store.audit import list_audit
from fileatlas.store.models import Entry, EntryHistory, Plan, PlanOp, QuarantineItem
from tests.conftest import OLD_NS, link_dir, write_file
from tests.integration.test_executor import op_states
from tests.integration.test_executor_m12 import ws  # noqa: F401 — ws 是 fixture


def test_safe_remove_goes_to_fileatlasdelete_keeping_the_layout(ws):
    atlas, root, plan, configure = ws
    ex = configure()
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    assert ex.execute(pid) == "succeeded"
    assert (root / ".fileatlasdelete" / str(pid) / "inbox" / "a.txt").exists()
    atlas.scan()
    assert not any(p.startswith(".fileatlasdelete") for p in atlas.paths())


def test_items_in_the_old_quarantine_dir_stay_restorable_after_upgrade(ws):
    atlas, root, plan, configure = ws
    ex = configure(quarantine_dir=".fileatlas-quarantine")  # 升級前的預設位置
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    assert ex.execute(pid) == "succeeded"
    configure()  # 升級後：預設改為 .fileatlasdelete
    atlas.scan()
    # 舊目錄不會被當成新檔案掃回索引
    assert not any(p.startswith(".fileatlas-quarantine") for p in atlas.paths())
    with atlas.sf() as s:
        item_id = s.scalar(select(QuarantineItem.id))
    quarantine.restore(atlas.sf, atlas.settings, item_id)
    assert (root / "inbox" / "a.txt").exists() and atlas.entry("inbox/a.txt") is not None


# ---- 永久移除（D42）---------------------------------------------------------

PERMANENT = {"max_mode": "full", "max_remove": "permanent", "allow_permanent_remove": True}


@pytest.fixture
def pws(tmp_path, make_atlas):
    root = tmp_path / "ws"
    write_file(root / "inbox" / "a.txt", "aaa")
    write_file(root / "inbox" / "sub" / "c.txt", "c")
    write_file(root / "inbox" / "sub" / "d.txt", "dd")
    write_file(root / "keep.txt", "keep")
    for d in (root / "inbox" / "sub", root / "inbox"):
        os.utime(d, ns=(OLD_NS, OLD_NS))
    atlas = make_atlas(root, **PERMANENT)
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, deleter = create_key(s, "deleter", None, "full", "clear", False, remove="permanent")
        _, full = create_key(s, "full", None, "full", "clear", False)
        _, observer = create_key(s, "observer", None, "observe", "clear", False)
    keys = {"deleter": deleter, "full": full, "observer": observer}

    def propose(ops, key="deleter"):
        return svc.invoke("propose_plan", keys[key], "test", target="t", title="t", ops=ops)

    def approve(pid, phrase=None):
        with atlas.sf() as s:
            plan_admin.approve(s, pid, phrase)

    return atlas, root, propose, approve, Executor(atlas.sf, atlas.settings)


def test_permanent_remove_needs_the_permanent_permission_and_target_opt_in(pws, make_atlas):
    atlas, root, propose, approve, ex = pws
    op = [{"op": "remove", "source": "inbox/a.txt", "permanent": True}]
    for key in ("full", "observer"):  # safe 不夠；只能提建議的 key 也不能提出「會真的刪除」的建議
        with pytest.raises(Forbidden, match="permanent remove"):
            propose(op, key)
    with pytest.raises(BadRequest, match="只能用在 remove"):
        propose([{"op": "mkdir", "dest_dir": "", "name": "x", "permanent": True}])
    atlas.reconfigure(max_mode="full")  # target 沒有開啟：key 的 permanent 被降為 safe
    with pytest.raises(Forbidden, match="permanent remove"):
        propose(op)


def test_permanent_remove_is_never_auto_approved_and_needs_the_typed_phrase(pws):
    atlas, root, propose, approve, ex = pws
    atlas.reconfigure(**PERMANENT, auto_approve_organize=True)
    r = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True}])
    assert r["status"] == "pending_approval" and r["ops"][0]["permanent"] is True
    for wrong in (None, "DELETE 2", "REMOVE 1"):
        with pytest.raises(plan_admin.PlanStateError, match="DELETE 1"):
            approve(r["plan_id"], wrong)
    approve(r["plan_id"], "DELETE 1")


def test_permanent_remove_does_not_hide_a_large_quarantine_removal(pws):
    """只要求 DELETE 的話，同一份 Plan 裡超過門檻的一般移除就沒有人確認過（D27）。"""
    atlas, root, propose, approve, ex = pws
    ops = [{"op": "remove", "source": "inbox/a.txt", "permanent": True}, {"op": "remove", "source": "inbox/sub"}]
    atlas.reconfigure(**PERMANENT, remove_confirm_files=2)  # 剛好等於門檻：不用另外確認
    assert propose(ops)["approval_phrase"] == "DELETE 1"
    atlas.reconfigure(**PERMANENT, remove_confirm_files=1)
    r = propose(ops)
    assert r["approval_phrase"] == "DELETE 1 REMOVE 2" and "「DELETE 1 REMOVE 2」" in r["next_step"]
    for wrong in (None, "DELETE 1", "REMOVE 2", "DELETE 2 REMOVE 1"):
        with pytest.raises(plan_admin.PlanStateError, match="DELETE 1 REMOVE 2"):
            approve(r["plan_id"], wrong)
    approve(r["plan_id"], "DELETE 1 REMOVE 2")


def test_plan_view_counts_the_same_files_the_approval_phrase_asks_for(pws):
    # 網頁依這個數字顯示「會永久刪除 N 個檔案」與 DELETE N；資料夾以底下的檔案數計，移入隔離區的不算
    atlas, _, propose, *_ = pws
    r = propose([{"op": "remove", "source": "inbox/a.txt"}, {"op": "remove", "source": "inbox/sub", "permanent": True}])
    with atlas.sf() as s:
        with pytest.raises(plan_admin.PlanStateError, match=f"DELETE {r['permanent_files']}」"):
            plan_admin.approve(s, r["plan_id"])
    assert "permanent_files" not in propose([{"op": "remove", "source": "inbox/a.txt"}])


def test_permanent_remove_deletes_for_real_and_cannot_be_undone(pws):
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "mkdir", "dest_dir": "", "name": "new"},
                   {"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 2")
    assert ex.execute(pid) == "succeeded"
    assert not (root / "inbox" / "sub").exists()
    assert not list((root / ".fileatlasdelete").rglob("*.txt"))  # 沒有留在隔離區
    assert atlas.entry("inbox/sub") is None and atlas.entry("inbox/sub/c.txt") is None
    with atlas.sf() as s:
        hist = {h.change_type for h in s.scalars(select(EntryHistory).where(EntryHistory.plan_id == pid))}
        item = s.scalar(select(QuarantineItem).where(QuarantineItem.plan_id == pid))
    assert "deleted" in hist and item.reason == "delete" and item.purged_at is not None
    with pytest.raises(ExecutorError, match="已永久刪除"):  # 不標成 undone：使用者會以為檔案回來了
        ex.undo(pid)
    with atlas.sf() as s:
        assert s.get(Plan, pid).status == "succeeded"
    with pytest.raises(ExecutorError):
        ex.undo(pid, op_seq=2)


def test_undo_restores_the_rest_and_says_what_is_gone(pws):
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt"},
                   {"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 2")
    assert ex.execute(pid) == "succeeded"
    assert ex.undo(pid) == "undone"
    assert (root / "inbox" / "a.txt").exists() and not (root / "inbox" / "sub").exists()
    with atlas.sf() as s:
        assert "永久刪除的部分無法還原" in s.get(Plan, pid).notes


def test_content_changed_with_same_size_and_mtime_stops_the_delete(pws):
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 1")
    f = root / "inbox" / "a.txt"
    st = f.stat()
    f.write_text("bbb")  # 大小相同、還原 mtime：只有 hash 看得出來（D28）
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert ex.execute(pid) == "failed"
    assert f.read_text() == "bbb"


def test_files_without_an_indexed_hash_cannot_be_permanently_removed(pws):
    """沒有 hash 就無法在刪除前比對內容（D28），永久移除在提出時就被拒絕。"""
    atlas, root, propose, approve, ex = pws
    with atlas.sf() as s:  # 尚未擷取或擷取失敗的檔案
        s.execute(update(Entry).where(Entry.rel_path == "inbox/sub/d.txt").values(hash_xx=None))
        s.commit()
    with pytest.raises(BadRequest, match="hash"):
        propose([{"op": "remove", "source": "inbox/sub/d.txt", "permanent": True}])
    with pytest.raises(BadRequest, match="hash"):  # 資料夾底下有一個沒有 hash 也不行
        propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])
    # 一般 remove（移入 .fileatlasdelete，可還原）不受影響
    propose([{"op": "remove", "source": "inbox/sub/d.txt"}])


@pytest.mark.parametrize(("source", "phrase", "unhash"), [
    ("inbox/a.txt", "DELETE 1", "plan_op"),  # 檔案：Plan 記錄的 hash
    ("inbox/sub", "DELETE 2", "entry"),  # 資料夾：底下檔案在索引中的 hash
])
def test_executor_refuses_to_delete_without_a_hash(pws, source, phrase, unhash):
    """Executor 不只信任提出時的檢查：執行當下沒有 hash 可比對就停止。"""
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": source, "permanent": True}])["plan_id"]
    approve(pid, phrase)
    with atlas.sf() as s:
        if unhash == "plan_op":
            s.execute(update(PlanOp).where(PlanOp.plan_id == pid).values(expect_hash=None))
        else:
            s.execute(update(Entry).where(Entry.rel_path == "inbox/sub/c.txt").values(hash_xx=None))
        s.commit()
    assert ex.execute(pid) == "failed"
    assert (root / source).exists()
    with atlas.sf() as s:
        assert "hash" in s.scalar(select(PlanOp.error).where(PlanOp.plan_id == pid))


def test_folder_with_a_file_added_after_the_proposal_is_not_deleted(pws):
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 2")
    write_file(root / "inbox" / "sub" / "new.txt", "someone's work")
    os.utime(root / "inbox" / "sub", ns=(OLD_NS, OLD_NS))
    assert ex.execute(pid) == "failed"
    assert (root / "inbox" / "sub" / "new.txt").exists() and (root / "inbox" / "sub" / "c.txt").exists()
    with atlas.sf() as s:
        assert "不在 Plan 中" in s.scalar(select(PlanOp.error).where(PlanOp.plan_id == pid))


def _add(root):
    write_file(root / "inbox" / "sub" / "new.txt", "someone's work")


def _edit(root):
    write_file(root / "inbox" / "sub" / "c.txt", "edited after approval")


def _delete(root):
    (root / "inbox" / "sub" / "d.txt").unlink()


@pytest.mark.parametrize("change", [_add, _edit, _delete])
def test_folder_changed_then_rescanned_after_approval_is_not_deleted(pws, change):
    # worker 會先掃描再執行：變動已進索引、磁碟與索引一致，但那不是使用者核准刪除的內容
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 2")
    change(root)
    os.utime(root / "inbox" / "sub", ns=(OLD_NS, OLD_NS))
    left = sorted(p.name for p in (root / "inbox" / "sub").iterdir())
    atlas.scan()
    assert ex.execute(pid) == "failed"
    assert sorted(p.name for p in (root / "inbox" / "sub").iterdir()) == left
    with atlas.sf() as s:
        assert "與提出 Plan 時不同" in s.scalar(select(PlanOp.error).where(PlanOp.plan_id == pid))


def test_folder_changed_before_approval_cannot_be_approved(pws):
    # 檔案數沒變時，DELETE <數量> 看不出內容已經不同
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    _edit(root)
    atlas.scan()
    with pytest.raises(plan_admin.PlanStateError, match="內容已變更"):
        approve(pid, "DELETE 2")


def test_rescan_without_changes_does_not_block_the_folder_delete(pws):
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    atlas.scan(full=True)
    approve(pid, "DELETE 2")
    atlas.scan()
    assert ex.execute(pid) == "succeeded"
    assert not (root / "inbox" / "sub").exists()


def test_folder_plan_without_recorded_contents_is_refused(pws):
    # 舊版提出的 Plan 沒有記錄資料夾內容，無從確認核准的是什麼：不能刪，要重新提出
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 2")
    with atlas.sf() as s:
        s.execute(update(PlanOp).where(PlanOp.plan_id == pid).values(expect_hash=None))
        s.commit()
    assert ex.execute(pid) == "failed"
    assert (root / "inbox" / "sub" / "c.txt").exists()


@pytest.mark.parametrize(("source", "phrase"), [("inbox/a.txt", "DELETE 1"), ("inbox/sub", "DELETE 2")])
def test_failed_delete_leaves_a_restorable_quarantine_item(pws, monkeypatch, source, phrase):
    # 刪不掉（唯讀、被鎖住）時檔案已離開原位；沒有隔離紀錄的話，使用者用 CLI 找不回來也清不掉
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": source, "permanent": True},
                   {"op": "remove", "source": "keep.txt", "permanent": True}])["plan_id"]
    approve(pid, f"DELETE {int(phrase.split()[1]) + 1}")

    def locked(*_a, **_k):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(runner_mod.fsops, "purge_path", locked)
    assert ex.execute(pid) == "failed"
    monkeypatch.undo()
    assert (root / "keep.txt").exists()  # 失敗後不繼續下一步
    assert not (root / source).exists() and atlas.entry(source) is None
    with atlas.sf() as s:
        first = s.scalar(select(PlanOp).where(PlanOp.plan_id == pid, PlanOp.seq == 1))
        item = s.scalar(select(QuarantineItem).where(QuarantineItem.plan_id == pid))
        assert first.status == "failed" and "quarantine purge" in first.error and "沒有權限" in first.error
        assert "in use" in s.get(Plan, pid).notes  # 系統的訊息可能含隱藏項目的路徑，只給使用者看
        assert item.purged_at is None and item.reason == "delete"
        item_id = item.id
    quarantine.restore(atlas.sf, atlas.settings, item_id)
    assert (root / source).exists() and atlas.entry(source) is not None


def test_permanent_remove_refuses_a_quarantine_dir_outside_the_target(pws, monkeypatch):
    # 永久移除先經過 .fileatlasdelete；它指向外部時必須在搬動之前就停止
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 1")
    real = runner_mod.is_within
    monkeypatch.setattr(runner_mod, "is_within", lambda r, p: ".fileatlasdelete" not in p and real(r, p))
    assert ex.execute(pid) == "failed"
    assert (root / "inbox" / "a.txt").exists() and not (root / ".fileatlasdelete").exists()


def test_turning_off_permanent_remove_after_approval_blocks_execution(pws):
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 1")
    atlas.reconfigure(max_mode="full")
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "failed"
    assert (root / "inbox" / "a.txt").exists()


def test_interrupted_between_move_and_delete_leaves_it_recoverable(pws, monkeypatch):
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 1")

    def crash(*_a, **_k):
        raise KeyboardInterrupt  # 模擬行程在移入之後、刪除之前被終止

    monkeypatch.setattr(runner_mod._Context, "_purge_now", crash)
    with pytest.raises(KeyboardInterrupt):
        ex.execute(pid)
    monkeypatch.undo()
    [(report, _target)] = Executor(atlas.sf, atlas.settings).recover(pid, force=True)
    q = root / ".fileatlasdelete" / str(pid) / "inbox" / "a.txt"
    assert q.exists() and "quarantine purge" in report  # 不自動刪除，由人決定
    with atlas.sf() as s:
        item = s.scalar(select(QuarantineItem).where(QuarantineItem.plan_id == pid))
        assert item.purged_at is None
        quarantine.purge(s, atlas.settings, item)
    assert not q.exists()


def test_cli_approve_always_asks_for_the_phrase_even_with_yes(pws, tmp_path, monkeypatch):
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True}])["plan_id"]
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets:\n  - name: t\n    root: {root.as_posix()}\n"
                   "    max_mode: full\n    max_remove: permanent\n    allow_permanent_remove: true\n",
                   encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)

    def run(*args, input=None):  # noqa: A002
        return CliRunner().invoke(app, ["-c", str(cfg), *args], input=input)

    out = run("plan", "approve", str(pid), "--yes", input="\n")
    assert out.exit_code == 1 and "無法復原" in out.output
    out = run("plan", "approve", str(pid), "--yes", input="DELETE 1\n")
    assert out.exit_code == 0, out.output


@pytest.fixture
def cli(pws, tmp_path, monkeypatch):
    """run(*args, limits=…)：以 CLI 執行；limits 是 target 的權限設定，預設允許永久移除。"""
    atlas, root, *_ = pws
    cfg = tmp_path / "fa.yaml"
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)
    allowed = "    max_remove: permanent\n    allow_permanent_remove: true\n"

    def run(*args, limits=allowed, input=None):  # noqa: A002
        cfg.write_text(f"database_url: {atlas.db_url}\ntargets:\n  - name: t\n    root: {root.as_posix()}\n"
                       f"    max_mode: full\n{limits}", encoding="utf-8")
        return CliRunner().invoke(app, ["-c", str(cfg), *map(str, args)], input=input)

    return run


def test_cli_says_why_a_plan_failed(pws, cli):
    # 只寫 failed 的話，使用者分不出是設定擋下還是檔案變了；腳本則要靠結束碼知道沒有完成
    atlas, root, propose, approve, ex = pws
    op = [{"op": "remove", "source": "inbox/a.txt", "permanent": True}]
    blocked = propose(op)["plan_id"]
    approve(blocked, "DELETE 1")
    cli("targets", "sync", limits="")  # 核准後關掉永久移除：第一步之前就停下
    r = cli("plan", "execute", blocked, limits="")
    assert r.exit_code == 1 and "不允許：permanent remove" in r.output
    assert "不允許：permanent remove" in cli("plan", "show", blocked, limits="").output
    with atlas.sf() as s:  # 沒有任何一步可記，也要留下這次嘗試，並算在提出 Plan 的 key
        [row] = list_audit(s, key="deleter", interface="executor")
        assert (row.tool, row.status) == ("plan.blocked", "error") and "permanent remove" in row.error

    cli("targets", "sync")  # 檔案在核准後變了：停在某一步
    changed = propose(op)["plan_id"]
    approve(changed, "DELETE 1")
    (root / "inbox" / "a.txt").write_text("changed after approval", encoding="utf-8")
    r = cli("plan", "execute", changed)
    assert r.exit_code == 1 and "來源內容已變更" in r.output
    assert "來源內容已變更" in cli("plan", "show", changed).output


def test_plan_show_tells_how_many_files_will_be_gone(pws, cli):
    # 網頁請使用者先看 plan show 再核准：資料夾會刪掉幾個檔案必須在這裡就看得到
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    assert "永久刪除 2 個檔案" in cli("plan", "show", pid).output
    approve(pid, "DELETE 2")
    ex.execute(pid)
    assert "會永久刪除" not in cli("plan", "show", pid).output  # 已經刪除，不再是預告


def test_refused_approvals_say_why_in_the_audit_log(pws, cli):
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True}])["plan_id"]
    assert cli("plan", "approve", pid, input="my-typo\n").exit_code == 1
    suggested = propose([{"op": "remove", "source": "inbox/a.txt"}], "observer")["plan_id"]
    r = cli("plan", "approve", suggested, "--yes")
    assert r.exit_code == 1 and "不能核准" in r.output
    assert "隔離區" not in r.output  # 先檢查狀態，免得看起來像已經要動檔案
    with atlas.sf() as s:
        late, typo = list_audit(s, tool="plan.approve")
    assert "狀態為 suggested" in late.error
    assert "輸入不符" in typo.error and "my-typo" not in typo.error


def test_bad_config_is_explained_in_one_line_without_values(cli, tmp_path):
    r = cli("plan", "list", limits="    max_remove: permanent\n    allow_permanent_remove: false\n")
    assert r.exit_code == 2 and "allow_permanent_remove" in r.output
    assert len(r.output.strip().splitlines()) == 1 and "Traceback" not in r.output
    bad = tmp_path / "bad.yaml"
    bad.write_text("database_url: postgresql://u:hunter2@h/db\n  targets: [\n", encoding="utf-8")
    r = CliRunner().invoke(app, ["-c", str(bad), "plan", "approve", "1"])
    assert r.exit_code == 2 and "YAML" in r.output and "hunter2" not in r.output
    assert len(r.output.strip().splitlines()) == 1


def test_every_refused_plan_command_says_why_in_the_audit_log(pws, cli):
    # 只記 exit 1 的話，事後查紀錄看不出是狀態不對、檔案變了，還是根本沒有這份 Plan
    atlas, root, propose, approve, ex = pws
    gone = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True}])["plan_id"]
    approve(gone, "DELETE 1")
    ex.execute(gone)
    for args, why in ((("undo", gone, "--yes"), "已永久刪除"), (("execute", gone), "succeeded"),
                      (("reject", gone), "不能拒絕"), (("export", gone), str(gone)), (("approve", 999), "找不到")):
        assert cli("plan", *args).exit_code == 1
        with atlas.sf() as s:
            row = list_audit(s, tool=f"plan.{args[0]}")[0]
        assert row.status == "error" and why in row.error, (args, row.error)


def test_refusals_of_masked_plans_leave_no_path_in_the_audit_log(pws, cli):
    atlas, root, propose, approve, ex = pws
    with atlas.sf() as s:
        _, key = create_key(s, "hidden", None, "full", "masked", False)
    eid = atlas.entry("inbox/a.txt").id
    pid = AtlasService(atlas.sf, Masker(b"k" * 32)).invoke(
        "propose_plan", key, "test", target="t", title="t", ops=[{"op": "remove", "source_id": eid}])["plan_id"]
    (root / "inbox" / "a.txt").write_text("changed", encoding="utf-8")
    atlas.scan()
    r = cli("plan", "approve", pid, "--yes")
    assert r.exit_code == 1 and "inbox/a.txt" in r.output  # 畫面給本人看，照樣顯示真實路徑
    with atlas.sf() as s:
        assert list_audit(s, tool="plan.approve")[0].error == "(masked)"


def test_agent_is_told_what_the_user_has_to_type(pws):
    # agent 才能告訴使用者要輸入什麼；數字必須和核准時要求的一致
    atlas, root, propose, approve, ex = pws
    r = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])
    assert f"plan approve {r['plan_id']}`" in r["next_step"] and "DELETE 2" in r["next_step"]
    approve(r["plan_id"], "DELETE 2")
    assert "DELETE" not in propose([{"op": "remove", "source": "inbox/a.txt"}])["next_step"]


def test_approval_screen_names_the_files_right_above_the_prompt(pws, cli):
    # 刪除整個資料夾時，只寫資料夾名稱看不出會失去什麼；重點要緊鄰輸入處，不能被操作清單推走
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    out = cli("plan", "approve", pid, input="no\n").output
    ops, impact = out.index("操作（1 個）"), out.index("會永久刪除 2 個檔案")
    assert ops < impact < out.index("inbox/sub/c.txt") < out.index("DELETE 2")
    assert "inbox/sub/d.txt" in out and "【永久刪除｜無法復原】" in out
    out = cli("plan", "approve", propose([{"op": "remove", "source": "keep.txt"}])["plan_id"], input="n\n").output
    assert "【移入隔離區｜可以還原】" in out and "永久刪除" not in out  # 兩種後果不能混用


def test_outdated_plan_is_refused_before_asking_for_the_phrase(pws, cli):
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True}])["plan_id"]
    (root / "inbox" / "a.txt").write_text("changed", encoding="utf-8")
    atlas.scan()
    r = cli("plan", "approve", pid, input="DELETE 1\n")
    assert r.exit_code == 1 and "來源內容已變更" in r.output and "請輸入" not in r.output


def test_agent_text_cannot_forge_the_approval_screen(pws, cli):
    # 標題與理由由 agent 填寫：換行、ANSI 控制碼、反向書寫都可能把警告蓋掉或偽造成別的內容
    atlas, root, propose, approve, ex = pws
    with atlas.sf() as s:
        _, key = create_key(s, "forger", None, "full", "clear", False)
    pid = AtlasService(atlas.sf, Masker(b"k" * 32)).invoke(
        "propose_plan", key, "test", target="t", title="ok\x1b[2J\n會移入隔離區 0 個檔案", rationale="a\u202eb\rc",
        ops=[{"op": "remove", "source": "inbox/a.txt"}])["plan_id"]
    for args in (("show", pid), ("list",)):
        out = cli("plan", *args).output
        assert not {"\x1b", "\r", "\u202e"} & set(out.replace("\r\n", "\n"))
        assert "\n會移入隔離區 0 個檔案" not in out


def test_failed_purge_is_not_reported_as_success(pws, cli):
    # 檔案還在磁碟上，紀錄卻寫成功的話，使用者會以為已經刪掉
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt"}])["plan_id"]
    approve(pid)
    ex.execute(pid)
    q = root / ".fileatlasdelete" / str(pid) / "inbox" / "a.txt"
    q.write_text("tampered in quarantine", encoding="utf-8")
    r = cli("quarantine", "purge", 1, input="1\n")
    assert r.exit_code == 1 and "刪除失敗" in r.output and q.exists()
    with atlas.sf() as s:
        row = list_audit(s, tool="quarantine.purge")[0]
    assert row.status == "error" and "1 個沒有刪除" in row.error


def test_permanent_remove_stops_before_moving_when_the_plan_folder_is_a_link(pws):
    # 連結指向 target 內的另一個資料夾：範圍檢查會通過，但刪除會發生在別的地方
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/a.txt", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 1")
    (root / "elsewhere").mkdir()
    (root / ".fileatlasdelete").mkdir()
    link_dir(root / ".fileatlasdelete" / str(pid), root / "elsewhere")
    assert ex.execute(pid) == "failed"
    assert (root / "inbox" / "a.txt").exists()
