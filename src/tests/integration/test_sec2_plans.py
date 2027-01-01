"""計畫的提出與核准：成本與份數的上限、masked 不透露真名、規則在搬移後仍然有效、只取代內容真的相同的檔案。"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import tracemalloc

import pytest
from sqlalchemy import event, insert, select, update

from fileatlas.app import approvals
from fileatlas.app.approvals import ApprovalPrompter
from fileatlas.executor.export import export_script
from fileatlas.executor.runner import Executor, _Context
from fileatlas.services import plan_admin, plans
from fileatlas.services.errors import BadRequest, TooManyRequests
from fileatlas.store.models import ApiKey, Entry, Feature, Plan, PlanOp
from fileatlas.store.tree import tree_digest, tree_fingerprint, tree_matches
from tests.conftest import OLD_NS, write_file
from tests.integration.test_approvals import Child, ask_before_run
from tests.integration.test_plans import plan_count, propose
from tests.integration.test_security_plans import op_error, pseudonym, refusal
from tests.integration.test_service import env  # noqa: F401 — env 是 fixture

PERMANENT = {"max_mode": "full", "max_remove": "permanent", "allow_permanent_remove": True}


def problems(atlas, plan_id: int) -> str:
    with atlas.sf() as s:
        _, target, ops = plan_admin.get_plan(s, plan_id)
        return "\n".join(plan_admin.check_preconditions(s, target, ops))


# ---- 直接執行的資料夾移除 ---------------------------------------------------


def test_folder_with_files_outside_the_index_is_not_removed_without_asking(env):
    """上限只算索引中的檔案；平常由核准畫面說明還有其他檔案，不詢問時沒有人會看到。"""
    atlas, svc, key = env
    write_file(atlas.root / "plain" / "a.txt")
    write_file(atlas.root / "plain" / "Thumbs.db")  # 系統自動產生的不算
    write_file(atlas.root / "mixed" / "a.txt")
    for i in range(7):
        write_file(atlas.root / "mixed" / "node_modules" / f"{i}.js")
    atlas.reconfigure(max_mode="full")
    ask_before_run(atlas, False)
    atlas.scan()
    k = key("f", mode="full")
    assert propose(svc, k, [{"op": "remove", "source": "plain"}])["status"] == "approved"
    r = propose(svc, k, [{"op": "remove", "source": "mixed"}])
    assert r["status"] == "pending_approval"
    ask_before_run(atlas, True)  # agent 看到的回應與平常等待核准時完全相同，不說明原因與數量
    usual = propose(svc, key("g", mode="full"), [{"op": "remove", "source": "mixed"}])
    texts = [json.dumps({**x, "created": "", "plan_id": 0}).replace(f"approve {x['plan_id']}`", "approve N`") for x in (r, usual)]
    assert texts[0] == texts[1]
    with atlas.sf() as s:
        assert approvals.plan_detail(s, r["plan_id"])["removal"]["unindexed"] == 7


def test_folder_that_cannot_be_checked_in_time_waits_for_the_user(env, monkeypatch):
    atlas, svc, key = env
    write_file(atlas.root / "plain" / "a.txt")
    atlas.reconfigure(max_mode="full")
    ask_before_run(atlas, False)
    atlas.scan()
    monkeypatch.setattr(plans, "UNINDEXED_SECONDS", -1)
    assert propose(svc, key("f", mode="full"), [{"op": "remove", "source": "plain"}])["status"] == "pending_approval"


# ---- masked 與確認字串 ------------------------------------------------------


def test_masked_confirmation_phrase_does_not_count_replaced_files(env):
    """取代的檔案數等於目的資料夾有幾個同名檔案；使用者核准時仍要輸入包含它們的數量。"""
    atlas, svc, key = env
    write_file(atlas.root / "g" / "readme.txt", "old")
    write_file(atlas.root / "h" / "other.txt")
    atlas.reconfigure(**PERMANENT, remove_confirm_files=0, replaceable=[{"ext": ["txt"]}])
    atlas.scan()
    k = key("m", mode="full", display="masked", remove="permanent")
    img0, img1, src = (atlas.entry(f"public/{n}").id for n in ("img0.jpg", "img1.jpg", "readme.txt"))
    seen, pids = [], []
    for d in ("g", "h"):
        r = propose(svc, k, [{"op": "remove", "source_id": img0, "permanent": True}, {"op": "remove", "source_id": img1},
                             {"op": "move", "source_id": src, "dest_dir": pseudonym(svc, atlas, d), "replace": True}])
        pids.append(r["plan_id"])
        for v in (r, svc.invoke("get_plan", k, "test", target="t", plan_id=r["plan_id"])):
            seen.append((v["status"], v["approval_phrase"], v["permanent_files"],
                         v["next_step"].replace(f"approve {r['plan_id']}`", "approve N`")))
    assert len(set(seen)) == 1 and seen[0][1] == "DELETE 1 REMOVE 1" and "核准時顯示的為準" in seen[0][3]
    with atlas.sf() as s:
        with pytest.raises(plan_admin.PlanStateError, match="DELETE 1 REMOVE 2"):
            plan_admin.approve(s, pids[0], "DELETE 1 REMOVE 1")
        assert plan_admin.approve(s, pids[1], "DELETE 1 REMOVE 1").status == "approved"


# ---- 移除數量只算這份計畫的對象 ---------------------------------------------


def permanent_plan(atlas, svc, key) -> tuple[str, int]:
    write_file(atlas.root / "inbox" / "x" / "1.txt")
    write_file(atlas.root / "private" / "p.txt")
    atlas.reconfigure(**PERMANENT)
    atlas.scan()
    k = key("s", mode="full", remove="permanent", scope={"t": ["inbox"]})
    r = propose(svc, k, [{"op": "remove", "source": "inbox/x", "permanent": True}])
    assert r["permanent_files"] == 1
    return k, r["plan_id"]


def test_counts_stop_when_the_folder_leaves_the_allowlist(env):
    atlas, svc, key = env
    k, pid = permanent_plan(atlas, svc, key)
    os.rename(atlas.root / "inbox" / "x", atlas.root / "private" / "x")
    atlas.scan()
    write_file(atlas.root / "private" / "x" / "2.txt")
    atlas.scan()
    assert atlas.entry("private/x") is not None
    seen = svc.invoke("get_plan", k, "test", target="t", plan_id=pid)
    assert seen["permanent_files"] == 0 and seen["approval_phrase"] == "DELETE 0"


def test_counts_ignore_another_item_that_got_the_same_id(env):
    """SQLite 會把刪除項目的 id 給之後新增的項目，可能屬於別的 target。"""
    atlas, svc, key = env
    k, pid = permanent_plan(atlas, svc, key)
    with atlas.sf() as s:
        s.execute(update(PlanOp).where(PlanOp.plan_id == pid).values(entry_id=atlas.entry("public").id))
        s.commit()
        _, target, ops = plan_admin.get_plan(s, pid)
        assert plan_admin.removal_files(s, ops, permanent=True) == []
        assert plan_admin.unindexed_files(s, target, ops) == (0, True)
    assert svc.invoke("get_plan", k, "test", target="t", plan_id=pid)["permanent_files"] == 0


def test_counts_are_hidden_after_the_allowlist_shrinks(env):
    atlas, svc, key = env
    k, pid = permanent_plan(atlas, svc, key)
    with atlas.sf() as s:
        s.execute(update(ApiKey).where(ApiKey.name == "s").values(scope={"t": ["public"]}))
        s.commit()
    seen = svc.invoke("get_plan", k, "test", target="t", plan_id=pid)
    assert "permanent_files" not in seen and "approval_phrase" not in seen
    assert "DELETE" not in seen["next_step"] and f"plan approve {pid}" in seen["next_step"]


# ---- 內容相同才能取代 -------------------------------------------------------


@pytest.fixture
def lookalike(env):
    """兩個內容不同、索引中 xxh3 卻相同的同名檔案（xxh3 不是密碼學雜湊）。"""
    atlas, svc, key = env
    write_file(atlas.root / "tools" / "setup.bin", "trusted")
    write_file(atlas.root / "in" / "setup.bin", "altered")

    def configure(**kw):
        atlas.reconfigure(max_mode="full", replace_identical=True, **kw)
        atlas.scan(full=True)
        with atlas.sf() as s:
            s.execute(update(Entry).where(Entry.name == "setup.bin").values(hash_xx="0" * 32))
            s.commit()

    return atlas, svc, key, configure, [{"op": "move", "source": "in/setup.bin", "dest_dir": "tools", "replace": True}]


def test_different_sha256_means_the_files_are_not_identical(lookalike):
    _, svc, key, configure, ops = lookalike
    configure(hash_sha256=True)
    assert "可取代規則" in refusal(svc, key("f", mode="full"), ops)


def test_executor_compares_the_bytes_before_replacing(lookalike, monkeypatch):
    atlas, svc, key, configure, ops = lookalike
    configure()
    monkeypatch.setattr(_Context, "_check_hash", lambda *_a, **_k: None)  # 代表兩個檔案的 xxh3 真的相同
    pid = propose(svc, key("f", mode="full"), ops)["plan_id"]
    with atlas.sf() as s:
        plan_admin.approve(s, pid)
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "failed"
    assert "內容也不相同" in op_error(atlas, pid)
    assert (atlas.root / "tools" / "setup.bin").read_text() == "trusted"
    assert (atlas.root / "in" / "setup.bin").exists()


def test_files_matching_a_replaceable_rule_may_differ(lookalike, monkeypatch):
    """規則允許取代的檔案本來就不必相同（例如新版本）。"""
    atlas, svc, key, configure, ops = lookalike
    configure(replaceable=[{"glob": ["tools/*"]}])
    monkeypatch.setattr(_Context, "_check_hash", lambda *_a, **_k: None)
    pid = propose(svc, key("f", mode="full"), ops)["plan_id"]
    with atlas.sf() as s:
        plan_admin.approve(s, pid)
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "succeeded"
    assert (atlas.root / "tools" / "setup.bin").read_text() == "altered"


def test_export_compares_the_bytes_because_the_script_cannot(lookalike):
    atlas, svc, key, configure, ops = lookalike
    configure()
    pid = propose(svc, key("o"), ops)["plan_id"]
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="內容也不相同"):
        export_script(s, pid, "sh")
    write_file(atlas.root / "in" / "setup.bin", "trusted")
    with atlas.sf() as s:
        assert export_script(s, pid, "sh")


# ---- 提出計畫的成本 ---------------------------------------------------------


@pytest.mark.parametrize("hashed", [True, False])
def test_fingerprint_keeps_the_value_older_plans_recorded(env, hashed):
    """指紋存在等待核准的計畫中；算法的結果改變，升級後那些計畫就全部不能核准。"""
    atlas, *_ = env
    for name in ("a b.txt", "a/z.txt", "a.txt", "a-1.txt", "é.txt", "Ａ.txt", "😀.txt", "Z.txt", "引\"號.txt"):
        if '"' not in name:
            write_file(atlas.root / "tree" / name, name)
    atlas.scan()
    with atlas.sf() as s:
        if not hashed:
            s.execute(update(Entry).where(Entry.rel_path == "tree/a.txt").values(hash_xx=None))
            s.commit()
        e = s.scalar(select(Entry).where(Entry.rel_path == "tree"))
        rows = s.execute(select(Entry.rel_path, Entry.kind, Entry.size, Entry.mtime_ns, Entry.hash_xx)
                         .where(Entry.rel_path.startswith("tree/"))).all()

        def digest(hashes: bool) -> str:
            items = sorted([p[5:], k, *(() if k == "dir" else (n, m, h) if hashes else (n, m))] for p, k, n, m, h in rows)
            return hashlib.sha256(json.dumps(items).encode()).hexdigest()

        assert tree_digest(s, e) == digest(True) and tree_fingerprint(s, e) == digest(hashed)
        assert tree_matches(s, e, digest(True)) and tree_matches(s, e, digest(False)) and not tree_matches(s, e, "x")
        empty = s.scalar(select(Entry).where(Entry.rel_path == "tree/a.txt"))
        assert tree_digest(s, empty) == hashlib.sha256(b"[]").hexdigest()


def test_fingerprint_does_not_hold_the_whole_folder_in_memory(env):
    atlas, *_ = env
    with atlas.sf() as s:
        e = s.scalar(select(Entry).where(Entry.rel_path == "public"))
        s.execute(insert(Entry), [
            {"target_id": e.target_id, "parent_id": e.id, "kind": "file", "rel_path": f"public/{'n' * 60}{i:06d}",
             "name": f"{'n' * 60}{i:06d}", "ext": "", "depth": 2, "size": i, "mtime_ns": OLD_NS, "hash_xx": f"{i:032x}"}
            for i in range(20_000)])
        s.commit()
        tracemalloc.start()
        try:
            tree_fingerprint(s, e)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    assert peak < 4 * 1024**2  # 全部放進清單會超過 15 MB


def test_overlapping_folders_are_refused_before_reading_their_contents(env):
    """每一層都各自讀完整棵子樹之後才發現重疊，等於用一個小請求讓索引被讀很多次。"""
    atlas, svc, key = env
    write_file(atlas.root / "a" / "b" / "c" / "x.txt")
    atlas.scan()
    k, reads = key("k"), []

    @event.listens_for(atlas.engine, "before_cursor_execute")
    def _record(_conn, _cur, statement, *_a):  # noqa: ANN001, ANN002, ANN202
        reads.extend(["x"] if "substr(entries.rel_path" in statement else [])

    ops = [{"op": "rename", "source": p, "name": f"n{i}"} for i, p in enumerate(("a", "a/b", "a/b/c"))]
    assert "底下的項目" in refusal(svc, k, ops) and not reads
    propose(svc, k, ops[:1])
    assert reads


def test_a_full_size_plan_is_still_accepted(env):
    atlas, svc, key = env
    for i in range(500):
        write_file(atlas.root / "many" / f"{i:03d}.txt", str(i))
    atlas.reconfigure(max_mode="organize")
    atlas.scan()
    ops = [{"op": "mkdir", "dest_dir": "many", "name": f"d{i:03d}"} for i in range(500)]
    ops += [{"op": "move", "source": f"many/{i:03d}.txt", "dest_dir": f"many/d{i:03d}"} for i in range(500)]
    r = propose(svc, key("o", mode="organize"), ops)
    assert r["count"] == 1000 and r["status"] == "pending_approval" and problems(atlas, r["plan_id"]) == ""


def test_destination_length_and_depth_are_limited_on_every_platform(env, monkeypatch):
    atlas, svc, key = env
    for k in (key("c"), key("m", display="masked")):
        assert "不能超過 4096 個字元" in refusal(svc, k, [{"op": "mkdir", "dest_dir": "a" * 4097, "name": "x"}])
        for sep in "/\\":
            assert "不能超過 256 層" in refusal(svc, k, [{"op": "mkdir", "dest_dir": f"a{sep}" * 257, "name": "x"}])
    monkeypatch.setattr(plans, "MAX_TOTAL_DEST_CHARS", 10)
    assert "合計" in refusal(svc, k, [{"op": "mkdir", "name": "abcdef"}] * 2)
    assert plan_count(atlas) == 0


# ---- 份數 -------------------------------------------------------------------


def test_one_key_cannot_pile_up_plans_waiting_for_the_user(env, monkeypatch):
    """等待核准的計畫太多，使用者會看不出哪一份重要；決定之後就能再提出，別的 key 不受影響。"""
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    monkeypatch.setattr(plans, "MAX_PENDING", 2)
    k, other = key("a", mode="organize"), key("b", mode="organize")
    pids = [propose(svc, k, [{"op": "mkdir", "name": f"n{i}"}])["plan_id"] for i in range(2)]
    with pytest.raises(TooManyRequests, match="使用者先核准或拒絕"):
        propose(svc, k, [{"op": "mkdir", "name": "n3"}])
    propose(svc, other, [{"op": "mkdir", "name": "n3"}])
    with atlas.sf() as s:
        plan_admin.reject(s, pids[0])
    propose(svc, k, [{"op": "mkdir", "name": "n3"}])


def test_suggestions_are_limited_by_rate_not_by_how_many_are_open(env, monkeypatch):
    """observe 的建議不會有人核准或拒絕，一直留著；以總數計算的話，用久了就再也不能提出。"""
    from datetime import timedelta

    atlas, svc, key = env
    monkeypatch.setattr(plans, "MAX_PENDING", 1)
    monkeypatch.setattr(plans, "PLAN_LIMITS", ((timedelta(minutes=10), 3),))
    k = key("o")
    for i in range(3):
        propose(svc, k, [{"op": "mkdir", "name": f"n{i}"}])
    with pytest.raises(TooManyRequests, match="10 分鐘 3 份"):
        propose(svc, k, [{"op": "mkdir", "name": "n4"}])
    with atlas.sf() as s:
        for p in s.scalars(select(Plan)):
            p.created_at -= timedelta(minutes=11)
        s.commit()
    propose(svc, k, [{"op": "mkdir", "name": "n4"}])
    monkeypatch.setattr(plans, "MAX_DAILY_OPS", 5)
    with pytest.raises(TooManyRequests, match="操作數已達上限"):
        propose(svc, k, [{"op": "mkdir", "name": f"m{i}"} for i in range(2)])


def test_proposals_from_one_key_do_not_run_without_limit_at_the_same_time(env, monkeypatch):
    atlas, svc, key = env
    monkeypatch.setattr(plans, "MAX_RUNNING", 1)
    k, other = key("a"), key("b")
    entered, go, real = threading.Event(), threading.Event(), plans.PlanBuilder.check_overlap

    def slow(self):
        if threading.current_thread() is worker and not entered.is_set():
            entered.set()
            go.wait(20)
        return real(self)

    monkeypatch.setattr(plans.PlanBuilder, "check_overlap", slow)
    done = []
    worker = threading.Thread(target=lambda: done.append(propose(svc, k, [{"op": "mkdir", "name": "a"}])))
    worker.start()
    try:
        assert entered.wait(20)
        with pytest.raises(TooManyRequests, match="正在處理"):
            propose(svc, k, [{"op": "mkdir", "name": "b"}])
        propose(svc, other, [{"op": "mkdir", "name": "b"}])
    finally:
        go.set()
        worker.join(20)
    assert done
    with pytest.raises(BadRequest):  # 失敗的提案也要讓出名額
        propose(svc, k, [{"op": "mkdir", "name": "a/b"}])
    propose(svc, k, [{"op": "mkdir", "name": "c"}])


def test_window_backs_off_when_the_user_keeps_closing_it(env, tmp_path):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    k, now, opened = key("o", mode="organize"), [1000.0], []

    def popen(*_a, **_kw):
        opened.append(Child())
        return opened[-1]

    p = ApprovalPrompter(atlas.sf, tmp_path / "c.yaml", popen, clock=lambda: now[0])

    def new_plan() -> int:
        pid = propose(svc, k, [{"op": "mkdir", "name": f"n{len(opened)}-{now[0]:g}"}])["plan_id"]
        p.check()
        return pid

    for i in range(3):
        new_plan()
        assert len(opened) == i + 1  # 前幾次照常立刻詢問
        opened[-1].returncode = 0
        p.check()
    last = new_plan()
    assert len(opened) == 3
    now[0] += approvals.DISMISS_SECONDS
    p.check()
    assert len(opened) == 4  # 只是延後，不會漏掉
    with atlas.sf() as s:
        plan_admin.reject(s, last)
    opened[-1].returncode = 0
    p.check()
    new_plan()
    assert len(opened) == 5  # 使用者決定過，恢復立刻詢問


# ---- 核准前檢查 -------------------------------------------------------------


def test_plan_whose_template_data_disappeared_is_reported_not_an_error(env):
    """拍攝日期在提出之後消失：要列為問題讓使用者拒絕，不能讓確認視窗打不開。"""
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    eid = atlas.entry("public/img0.jpg").id
    with atlas.sf() as s:
        s.execute(Feature.__table__.delete().where(Feature.entry_id == eid, Feature.extractor == "image"))
        s.add(Feature(entry_id=eid, extractor="image", extractor_version=1, data={"exif_datetime": "2024-01-02T03:04:05"}))
        s.commit()
    pid = propose(svc, key("m", mode="organize", display="masked"), [
        {"op": "rename", "source_id": eid, "template": "{exif_date:%Y-%m-%d}{ext}"}])["plan_id"]
    with atlas.sf() as s:
        s.execute(Feature.__table__.delete().where(Feature.entry_id == eid))
        s.commit()
        assert any("沒有 exif_date" in p for p in approvals.plan_detail(s, pid)["problems"])


@pytest.mark.parametrize("template", ["x{ext:/<1}y.txt", "x{name:/<99}y.txt", "x{parent:\\>99}y.txt", "x{seq:/>3}{ext}"])
def test_template_padding_cannot_be_a_path_separator(env, template):
    """補幾個字元由真名的長度決定，masked 提出時看不出來；改名就會變成搬進別的資料夾。"""
    atlas, svc, key = env
    e = atlas.entry("public/readme.txt").id
    assert "不支援這個格式" in refusal(svc, key("m", display="masked"), [{"op": "rename", "source_id": e, "template": template}])


def test_rename_that_leaves_the_folder_cannot_be_approved(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    pid = propose(svc, key("o", mode="organize"), [{"op": "rename", "source": "public/readme.txt", "name": "r.txt"}])["plan_id"]
    with atlas.sf() as s:
        s.execute(update(PlanOp).where(PlanOp.plan_id == pid).values(dst_rel_path="public/sub/r.txt"))
        s.commit()
        with pytest.raises(plan_admin.PlanStateError, match="移到別的資料夾"):
            plan_admin.approve(s, pid)


# ---- 規則在搬移後仍然有效 ---------------------------------------------------


@pytest.mark.parametrize(("rules", "op", "refused"), [
    ({"sensitive": ["hr/salary/*.xlsx"]}, {"op": "rename", "source": "hr", "name": "people"}, "敏感檔規則"),
    ({"sensitive": ["HR/salary/*.xlsx"]}, {"op": "move", "source": "hr", "dest_dir": "public"}, "敏感檔規則"),
    ({"sensitive": ["**/salary/*.xlsx"]}, {"op": "rename", "source": "hr/salary", "name": "pay"}, "敏感檔規則"),
    ({"sensitive": ["**/salary/*.xlsx"]}, {"op": "rename", "source": "hr", "name": "people"}, None),
    ({"sensitive": ["*.key"]}, {"op": "rename", "source": "hr", "name": "people"}, None),
    ({"exclude": ["hr/private"]}, {"op": "rename", "source": "hr", "name": "people"}, "排除規則"),
    ({"exclude": ["**/hr/private"]}, {"op": "rename", "source": "hr", "name": "people"}, "排除規則"),
    ({"exclude": ["h*/private"]}, {"op": "rename", "source": "hr", "name": "people"}, "排除規則"),
    ({"exclude": ["*/private/*.txt"]}, {"op": "move", "source": "hr", "dest_dir": "public"}, "排除規則"),
    ({"exclude": ["hr/**/private"]}, {"op": "move", "source": "hr/salary", "dest_dir": "public"}, "排除規則"),
    ({"exclude": ["hr/**/private"]}, {"op": "rename", "source": "hr/salary", "name": "pay"}, None),
    ({"exclude": ["h*/private"]}, {"op": "rename", "source": "hr", "name": "hq"}, None),
    ({"exclude": ["*/private/*.txt"]}, {"op": "rename", "source": "hr", "name": "people"}, None),
    ({"exclude": ["hr/private", "people/private"]}, {"op": "rename", "source": "hr", "name": "people"}, None),
    ({"exclude": ["other/private"]}, {"op": "rename", "source": "hr", "name": "people"}, None),
])
def test_rules_naming_a_place_below_the_folder_must_survive_the_move(env, rules, op, refused):
    """目前沒有符合的項目也一樣：之後才放進去的檔案，使用者仍以為受到規則保護。"""
    atlas, svc, key = env
    write_file(atlas.root / "hr" / "salary" / "a.txt")
    atlas.reconfigure(max_mode="organize", case_sensitive=True, **rules)
    atlas.scan()
    k = key("o", mode="organize")
    if refused:
        assert refused in refusal(svc, k, [op])
        op = {**{f: v for f, v in op.items() if f != "source"}, "source_id": atlas.entry(op["source"]).id}
        masked = key("m", mode="organize", display="masked")  # masked 不能知道規則寫了什麼；由使用者看到
        if op["op"] == "rename":
            op["template"] = op.pop("name")
        else:
            op["dest_dir"] = pseudonym(svc, atlas, op["dest_dir"])
        assert refused in problems(atlas, propose(svc, masked, [op])["plan_id"])
    else:
        assert problems(atlas, propose(svc, k, [op])["plan_id"]) == ""


def test_folder_that_was_too_deep_to_scan_cannot_move_up(env):
    """max_depth 以外的內容沒有進入索引；搬到較淺的位置，下次掃描就會讓 AI 看到。"""
    atlas, svc, key = env
    write_file(atlas.root / "a" / "b" / "deep.txt")
    write_file(atlas.root / "a" / "x.txt")
    write_file(atlas.root / "c" / "d" / "e" / "deep.txt")
    atlas.reconfigure(max_mode="organize", max_depth=2)
    atlas.scan()
    assert atlas.entry("a/b") is not None and atlas.entry("a/b/deep.txt") is None
    k = key("o", mode="organize")
    assert "沒有掃描" in refusal(svc, k, [{"op": "move", "source": "a/b", "dest_dir": ""}])
    propose(svc, k, [{"op": "move", "source": "a/b", "dest_dir": "c"}])  # 同一層：範圍沒有改變
    propose(svc, k, [{"op": "move", "source": "a/x.txt", "dest_dir": ""}])
    atlas.reconfigure(max_mode="organize", max_depth=3)
    atlas.scan()
    assert "沒有掃描" in refusal(svc, k, [{"op": "move", "source": "c/d", "dest_dir": ""}])  # 底下的 e 在上限
    propose(svc, k, [{"op": "move", "source": "a/b", "dest_dir": ""}])
