"""變更計畫：驗證規則、模式、masked、CLI 核准流程、腳本匯出與實際執行。"""

from __future__ import annotations

import ctypes
import json
import shutil
import subprocess
import sys

import pytest
from PIL import Image
from sqlalchemy import func, select

from fileatlas.executor.export import export_script
from fileatlas.services import plan_admin
from fileatlas.services.errors import BadRequest, Forbidden, NotFound
from fileatlas.services.shaping import estimate_tokens
from fileatlas.store.models import AuditLog, Plan
from tests.conftest import OLD_NS, write_file
from tests.integration.test_service import SECRETS, env  # noqa: F401 — env 是 fixture


def propose(svc, key, ops, title="整理", target="t"):
    return svc.invoke("propose_plan", key, "test", target=target, title=title, ops=ops)


def plan_count(atlas) -> int:
    with atlas.sf() as s:
        return s.scalar(select(func.count()).select_from(Plan))


# ---- 模式 -----------------------------------------------------------------


def test_observe_plan_is_only_a_suggestion(env):
    atlas, svc, key = env
    r = propose(svc, key("obs"), [{"op": "remove", "source": "public/readme.txt"}])
    assert r["status"] == "suggested" and "export" in r["next_step"]


def test_organize_mode_cannot_propose_remove_and_nothing_is_saved(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    k = key("org", mode="organize")
    with pytest.raises(Forbidden):
        propose(svc, k, [{"op": "mkdir", "name": "a"}, {"op": "remove", "source": "public/readme.txt"}])
    assert plan_count(atlas) == 0  # 整份拒絕，不會留下半份計畫


def test_approval_requirements(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="full", auto_approve_organize=True)
    k = key("full", mode="full")
    assert propose(svc, k, [{"op": "mkdir", "name": "a"}])["status"] == "approved"  # 設定允許自動核准
    # remove 無論設定一律需要人工核准
    assert propose(svc, k, [{"op": "remove", "source": "public/readme.txt"}])["status"] == "pending_approval"
    atlas.reconfigure(max_mode="full", auto_approve_organize=False)
    assert propose(svc, k, [{"op": "mkdir", "name": "b"}])["status"] == "pending_approval"


def test_key_mode_is_capped_by_target(env):
    atlas, svc, key = env  # target 預設 max_mode=observe
    r = propose(svc, key("wants-full", mode="full"), [{"op": "mkdir", "name": "a"}])
    assert r["mode"] == "observe" and r["status"] == "suggested"


# ---- 驗證規則 -------------------------------------------------------------


@pytest.mark.parametrize(
    ("ops", "message"),
    [
        ([{"op": "move", "source": "public/readme.txt", "dest_dir": "public"}], "已經在目的資料夾"),
        ([{"op": "rename", "source": "public/img0.jpg", "name": "img1.jpg"}], "已存在"),
        ([{"op": "move", "source": "public", "dest_dir": "public"}], "自己底下"),
        ([{"op": "mkdir", "dest_dir": "public", "name": "x"},
          {"op": "move", "source": "public", "dest_dir": "public/x"}], "自己底下"),
        ([{"op": "remove", "source": "public/img0.jpg"}, {"op": "rename", "source": "public/img0.jpg", "name": "z.jpg"}],
         "只能出現在一個操作"),
        ([{"op": "move", "source": "public", "dest_dir": "人事資料"},
          {"op": "remove", "source": "public/img0.jpg"}], "底下的項目"),
        ([{"op": "mkdir", "name": "a/b"}], "不允許的字元"),
        ([{"op": "mkdir", "name": "CON"}], "Windows"),
        ([{"op": "move", "source": "nope.txt", "dest_dir": ""}], "找不到"),
        ([{"op": "rename", "source": "public/img0.jpg", "template": "{path}"}], "不支援"),
        ([{"op": "rename", "source": "public/img0.jpg", "template": "{exif_date:%Y}{ext}"}], "沒有 exif_date"),
    ],
)
def test_invalid_plans_are_rejected_with_op_number(env, ops, message):
    atlas, svc, key = env
    with pytest.raises((BadRequest, NotFound)) as exc:
        propose(svc, key("k"), ops)
    assert message in str(exc.value) and "第" in str(exc.value)
    assert plan_count(atlas) == 0


def test_two_ops_cannot_claim_the_same_destination(env):
    atlas, svc, key = env
    with pytest.raises(BadRequest, match="衝突"):
        propose(svc, key("k"), [{"op": "mkdir", "name": "dup"}, {"op": "mkdir", "name": "dup"}])


def test_vacated_name_can_be_reused_in_same_plan(env):
    # 先把 img0 改名，再把另一個檔案改成 img0 這個名字：依序執行是合法的
    atlas, svc, key = env
    r = propose(svc, key("k"), [
        {"op": "rename", "source": "public/img0.jpg", "name": "old0.jpg"},
        {"op": "rename", "source": "public/img1.jpg", "name": "img0.jpg"},
    ])
    assert r["status"] == "suggested"


def test_sensitive_files_cannot_be_planned(tmp_path, make_atlas):
    from fileatlas.services.atlas import AtlasService
    from fileatlas.services.auth import create_key
    from fileatlas.services.masking import Masker

    write_file(tmp_path / "r" / ".env", "SECRET=1")
    atlas = make_atlas(tmp_path / "r")
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, k = create_key(s, "k", None, "observe", "clear", False)
    with pytest.raises(Forbidden, match="敏感檔"):
        propose(svc, k, [{"op": "move", "source": ".env", "dest_dir": ""}, ])


def test_move_into_folder_created_in_same_plan_and_template_rename(env):
    atlas, svc, key = env
    r = propose(svc, key("k"), [
        {"op": "mkdir", "dest_dir": "public", "name": "2020"},
        {"op": "move", "source": "public/img0.jpg", "dest_dir": "public/2020"},
        {"op": "rename", "source": "public/img1.jpg", "template": "{mtime:%Y}_{seq:03d}{ext}"},
    ])
    ops = {o["seq"]: o for o in r["ops"]}
    assert ops[2]["dest"] == "public/2020/img0.jpg"
    assert ops[3]["dest"] == "public/2020_001.jpg"  # OLD_NS = 2020-09-13


def test_exif_date_template(tmp_path, make_atlas):
    from fileatlas.services.atlas import AtlasService
    from fileatlas.services.auth import create_key
    from fileatlas.services.masking import Masker

    root = tmp_path / "photos"
    root.mkdir()
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = "2023:12:24 18:00:00"
    Image.new("RGB", (4, 4)).save(root / "DSC0001.JPG", format="JPEG", exif=exif)
    atlas = make_atlas(root)
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, k = create_key(s, "k", None, "observe", "clear", False)
    r = propose(svc, k, [{"op": "rename", "source": "DSC0001.JPG", "template": "{exif_date:%Y-%m-%d}_{name}{ext}"}])
    assert r["ops"][0]["dest"] == "2023-12-24_DSC0001.JPG"


@pytest.mark.parametrize("fmt", [
    pytest.param("ps1", marks=pytest.mark.skipif(sys.platform != "win32", reason="PowerShell 腳本在 Windows 上實際執行")),
    pytest.param("sh", marks=pytest.mark.skipif(shutil.which("sh") is None, reason="需要 POSIX sh"))])
def test_exported_script_can_reuse_a_name_freed_earlier(env, tmp_path, fmt):
    atlas, svc, key = env
    contents = [(atlas.root / "public" / f"img{i}.jpg").read_text() for i in range(2)]
    r = propose(svc, key("k"), [{"op": "rename", "source": "public/img0.jpg", "name": "old0.jpg"},
                                {"op": "rename", "source": "public/img1.jpg", "name": "img0.jpg"}])
    script = _export(atlas, r["plan_id"], fmt, tmp_path / f"plan.{fmt}")
    done = _run_ps1(script) if fmt == "ps1" else subprocess.run(["sh", str(script)], capture_output=True)
    assert done.returncode == 0, done.stderr
    assert [(atlas.root / "public" / n).read_text() for n in ("old0.jpg", "img0.jpg")] == contents


# ---- masked ----------------------------------------------------------------


@pytest.mark.parametrize("template", ["{name}?", "{parent}:", "{name}.", "{name:>300}", "{seq:{name}}", "{mtime:{parent}}"])
def test_masked_template_errors_do_not_reveal_the_real_name(env, template):
    # 樣板由伺服器代入真名：故意寫成不合法的名稱，就能從錯誤訊息把真名套出來
    atlas, svc, key = env
    txt = atlas.entry("人事資料/薪資/notes-acquisition.txt")
    with pytest.raises(BadRequest) as exc:
        propose(svc, key("m", display="masked"), [{"op": "rename", "source_id": txt.id, "template": template}])
    with atlas.sf() as s:
        logged = s.scalar(select(AuditLog.error).order_by(AuditLog.id.desc()).limit(1))
    for text in (str(exc.value), logged):
        assert "acquisition" not in text and "薪資" not in text


# 每一項：(猜的對象, 用猜測 g 組出操作)。d＝薪資、hr＝人事資料、pdf／txt＝薪資底下的檔案，都以 id 或假名指定
GUESS_OPS = {
    "改成自己的名稱": ("notes-acquisition", lambda g, p: [{"op": "rename", "source": p["txt"], "template": g + "{ext}"}]),
    "改成旁邊檔案的名稱": ("2024", lambda g, p: [{"op": "rename", "source": p["txt"], "template": g + ".pdf"}]),
    "新增同名資料夾": ("薪資", lambda g, p: [{"op": "mkdir", "dest_dir": p["hr"], "name": g}]),
    "用新資料夾比對前幾個字": ("not", lambda g, p: [
        {"op": "mkdir", "dest_dir": p["d"], "name": g}, {"op": "rename", "source": p["txt"], "template": "{name:.3}"}]),
    "加長到上限量名稱長度": ("238", lambda g, p: [
        {"op": "rename", "source": p["txt"], "template": "{name}" + "a" * int(g)}]),
    "搬進同名資料夾": ("薪資", lambda g, p: [
        {"op": "mkdir", "dest_dir": p["hr"], "name": g},
        {"op": "move", "source": p["txt"], "dest_dir": f"{p['hr']}/{g}"}]),
    "搬動資料夾並搬進同名資料夾": ("薪資", lambda g, p: [
        {"op": "mkdir", "dest_dir": p["hr"], "name": g}, {"op": "move", "source": p["d"], "dest_dir": p["public"]},
        {"op": "move", "source": p["docx"], "dest_dir": f"{p['hr']}/{g}"}]),
    "假名資料夾底下找得到新資料夾": ("薪資", lambda g, p: [
        {"op": "mkdir", "dest_dir": p["hr"], "name": g}, {"op": "mkdir", "dest_dir": f"{p['hr']}/{g}", "name": "sub"},
        {"op": "move", "source": p["docx"], "dest_dir": f"{p['hr']}/{g}/sub"}]),
    "同一份 Plan 的搬移與新資料夾撞名": ("併購計畫書.docx", lambda g, p: [
        {"op": "mkdir", "dest_dir": p["public"], "name": g},
        {"op": "move", "source": p["docx"], "dest_dir": p["public"]}]),
}


def _outcome(svc, k, ops, guess):
    """agent 看得到的全部結果；去掉每次都不同的編號、時間與自己填的猜測。"""
    try:
        r = propose(svc, k, ops)
    except (BadRequest, NotFound, Forbidden) as exc:
        return type(exc).__name__, str(exc).replace(guess, "G")
    # 估計的 token 數由回傳內容本身算出，會隨 agent 自己填的猜測長度改變：確認沒有別的來源後去掉
    assert r.pop("estimated_tokens") == estimate_tokens(r)
    r.pop("created")
    for op in r["ops"]:
        op.pop("template", None)
    pid = str(r.pop("plan_id"))
    return json.dumps(r, ensure_ascii=False).replace(guess, "G").replace(f" {pid}`", " N`")


@pytest.mark.parametrize("mode", ["observe", "organize"])
@pytest.mark.parametrize("case", GUESS_OPS)
def test_masked_key_cannot_tell_a_right_guess_from_a_wrong_one(env, case, mode):
    """猜中與猜錯只要有任何差別（錯誤、狀態、欄位），agent 就能反覆提出 Plan 套出真名。"""
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize", auto_approve_organize=True)
    k = key("m", mode=mode, display="masked")
    masker = svc._masker

    def shown(rel):
        parts, out = rel.split("/"), []
        for i in range(1, len(parts) + 1):
            e = atlas.entry("/".join(parts[:i]))
            out.append(masker.name(e.target_id, e.id, e.kind, e.ext))
        return "/".join(out)

    paths = {"hr": shown("人事資料"), "d": shown("人事資料/薪資"), "public": shown("public"),
             "txt": shown("人事資料/薪資/notes-acquisition.txt"), "docx": shown("人事資料/併購計畫書.docx")}
    right, build = GUESS_OPS[case]
    wrong = "239" if right == "238" else "".join("Z" if c.isascii() else "測" for c in right)
    # 239：真名 17 位元組，加 239 就超過 255
    outcomes = [_outcome(svc, k, build(g, paths), g) for g in (right, wrong)]
    assert outcomes[0] == outcomes[1]
    assert isinstance(outcomes[0], str), outcomes[0]  # 正常的提案要收下，不是一律拒絕
    with atlas.sf() as s:  # 自動核准後的執行成敗也會透露結果
        assert set(s.scalars(select(Plan.status))) == {"suggested" if mode == "observe" else "pending_approval"}


@pytest.mark.parametrize(("template", "problem"), [
    ("2024.pdf", "目的地已存在"), ("notes-acquisition{ext}", "名稱沒有改變"), ("{name}" + "a" * 240, "名稱過長")])
def test_problems_hidden_from_a_masked_key_still_stop_the_approval(env, template, problem):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    txt = atlas.entry("人事資料/薪資/notes-acquisition.txt")
    r = propose(svc, key("m", mode="organize", display="masked"),
                [{"op": "rename", "source_id": txt.id, "template": template}])
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match=problem):
        plan_admin.approve(s, r["plan_id"])


def test_same_destination_inside_a_masked_plan_stops_the_approval_and_the_export(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    ids = [atlas.entry(f"public/img{i}.jpg").id for i in range(2)]
    ops = [{"op": "rename", "source_id": i, "template": "same{ext}"} for i in ids]
    r = propose(svc, key("m", mode="organize", display="masked"), ops)
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="#2 目的地與 #1 相同"):
        plan_admin.approve(s, r["plan_id"])
    r = propose(svc, key("o", display="masked"), ops)
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="#2 目的地與 #1 相同"):
        export_script(s, r["plan_id"], "sh")


def test_name_freed_only_by_a_later_step_still_stops_the_approval(env):
    """操作依序執行：名稱要在前面的步驟就騰出來。masked 提出時不檢查，所以由核准把關。"""
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    k = key("m", mode="organize", display="masked")
    img0, img1 = (atlas.entry(f"public/img{i}.jpg").id for i in range(2))
    free = {"op": "rename", "source_id": img0, "template": "old{ext}"}
    reuse = {"op": "rename", "source_id": img1, "template": "img0{ext}"}
    wrong, right = (propose(svc, k, ops)["plan_id"] for ops in ([reuse, free], [free, reuse]))
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="#1 目的地已存在"):
        plan_admin.approve(s, wrong)
    with atlas.sf() as s:
        assert plan_admin.approve(s, right).status == "approved"


def test_masked_plans_without_problems_can_still_be_approved(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize", auto_approve_organize=True)
    k = key("m", mode="organize", display="masked")
    img = atlas.entry("public/img0.jpg")
    r = propose(svc, k, [{"op": "rename", "source_id": img.id, "template": "{name}-{seq:03d}{ext}"}])
    assert "不檢查新名稱" in r["next_step"]
    with atlas.sf() as s:
        assert plan_admin.approve(s, r["plan_id"]).status == "approved"
    # 只有搬移、沒有自訂名稱：猜不出東西，照設定自動核准
    e = atlas.entry("public")
    dest = svc._masker.name(e.target_id, e.id, e.kind, e.ext)
    docx = atlas.entry("人事資料/併購計畫書.docx")
    assert propose(svc, k, [{"op": "move", "source_id": docx.id, "dest_dir": dest}])["status"] == "approved"


def test_masked_rename_cannot_use_replace_to_test_whether_a_file_exists(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="full")
    img = atlas.entry("public/img0.jpg")
    with pytest.raises(BadRequest, match="replace"):
        propose(svc, key("m", mode="full", display="masked"),
                [{"op": "rename", "source_id": img.id, "template": "img1{ext}", "replace": True}])


def test_clear_template_errors_still_show_the_resulting_name(env):
    atlas, svc, key = env
    with pytest.raises(BadRequest, match=r"img0\?"):
        propose(svc, key("k"), [{"op": "rename", "source": "public/img0.jpg", "template": "{name}?"}])


def test_masked_plan_uses_pseudonyms_and_does_not_leak(env):
    atlas, svc, key = env
    k = key("m", display="masked")
    tree = svc.invoke("get_tree", k, "test", target="t", depth=3)["tree"]
    hr = next(c for c in tree["children"] if c["files"] == 3)  # 人事資料
    salary = next(c for c in hr["children"] if c["kind"] == "dir")  # 薪資
    pdf = next(c for c in salary["children"] if c.get("ext") == "pdf")
    txt = next(c for c in salary["children"] if c.get("ext") == "txt")
    with pytest.raises(BadRequest, match="template"):
        propose(svc, k, [{"op": "rename", "source": pdf["path"], "name": "x.pdf"}])
    r = propose(svc, k, [
        {"op": "mkdir", "dest_dir": hr["path"], "name": "歸檔"},
        {"op": "move", "source": pdf["path"], "dest_dir": f"{hr['path']}/歸檔"},
        {"op": "rename", "source": txt["path"], "template": "{name}-old{ext}"},
    ], title="歸檔")
    blob = json.dumps([r, svc.invoke("get_plan", k, "test", target="t", plan_id=r["plan_id"])], ensure_ascii=False)
    assert [s for s in SECRETS if s in blob] == []


def test_plans_are_only_visible_to_the_key_that_proposed_them(env):
    atlas, svc, key = env
    r = propose(svc, key("clear-agent"), [{"op": "mkdir", "name": "人事資料備份"}], title="備份人事資料")
    other = key("masked-agent", display="masked")
    with pytest.raises(NotFound):
        svc.invoke("get_plan", other, "test", target="t", plan_id=r["plan_id"])
    assert svc.invoke("list_plans", other, "test", target="t")["items"] == []


# ---- CLI 核准流程 ---------------------------------------------------------


def test_approve_refuses_when_index_changed_since_proposal(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    r = propose(svc, key("o", mode="organize"), [{"op": "rename", "source": "public/readme.txt", "name": "README.md"}])
    write_file(atlas.root / "public" / "readme.txt", "edited after proposal", mtime_ns=OLD_NS + 10**9)
    atlas.scan()
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="內容已變更"):
        plan_admin.approve(s, r["plan_id"])
    with atlas.sf() as s:
        assert plan_admin.reject(s, r["plan_id"], "過時").status == "rejected"


def test_approve_pending_plan(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    r = propose(svc, key("o", mode="organize"), [{"op": "mkdir", "name": "new"}])
    with atlas.sf() as s:
        p = plan_admin.approve(s, r["plan_id"])
        assert p.status == "approved" and p.decided_by
        # 已核准的 Plan 不能再核准第二次
        with pytest.raises(plan_admin.PlanStateError):
            plan_admin.approve(s, r["plan_id"])


# ---- 腳本匯出與實際執行 ---------------------------------------------------


@pytest.fixture
def messy(tmp_path, make_atlas):
    """含特殊字元檔名的資料夾，用來驗證腳本的跳脫。"""
    from fileatlas.services.atlas import AtlasService
    from fileatlas.services.auth import create_key
    from fileatlas.services.masking import Masker

    root = tmp_path / "messy"
    write_file(root / "inbox" / "it's $(calc) `x`.txt", "quote")
    write_file(root / "inbox" / "photo.jpg", "jpg")
    write_file(root / "inbox" / "junk.tmp", "junk")
    atlas = make_atlas(root)
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, k = create_key(s, "k", None, "observe", "clear", False)
    r = propose(svc, k, [
        {"op": "mkdir", "dest_dir": "", "name": "已整理"},
        {"op": "move", "source": "inbox/it's $(calc) `x`.txt", "dest_dir": "已整理"},
        {"op": "rename", "source": "inbox/photo.jpg", "template": "{mtime:%Y}_{name}{ext}"},
        {"op": "remove", "source": "inbox/junk.tmp"},
    ])
    return atlas, root, r["plan_id"]


def _export(atlas, plan_id, fmt, path):
    with atlas.sf() as s:
        path.write_bytes(export_script(s, plan_id, fmt))
    return path


def _run_ps1(script):
    # 輸出被導向時，PowerShell 5.1 以主控台輸出字碼頁編碼（繁中 Windows 為 cp950），不一定是 UTF-8
    kernel32 = ctypes.windll.kernel32
    cp = kernel32.GetConsoleOutputCP() or kernel32.GetOEMCP()  # 沒有主控台時 PowerShell 會開一個新的，用 OEM 字碼頁
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                          capture_output=True, text=True, encoding=f"cp{cp}", errors="replace")


def _expected_after(root, plan_id):
    assert (root / "已整理" / "it's $(calc) `x`.txt").read_text() == "quote"
    assert (root / "inbox" / "2020_photo.jpg").exists() and not (root / "inbox" / "photo.jpg").exists()
    assert not (root / "inbox" / "junk.tmp").exists()
    assert (root / ".fileatlasdelete" / str(plan_id) / "inbox" / "junk.tmp").read_text() == "junk"


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell 腳本在 Windows 上實際執行")
def test_powershell_script_applies_plan_and_index_follows(messy, tmp_path):
    atlas, root, plan_id = messy
    ids_before = {p: atlas.entry(p).id for p in ("inbox/photo.jpg", "inbox/it's $(calc) `x`.txt")}
    script = _export(atlas, plan_id, "ps1", tmp_path / "plan.ps1")
    r = _run_ps1(script)
    assert r.returncode == 0, r.stderr
    _expected_after(root, plan_id)
    run = atlas.scan()
    # 使用者執行腳本後重新掃描：搬移被認出，沿用原本的 entry id；隔離區不進索引
    assert atlas.entry("inbox/2020_photo.jpg").id == ids_before["inbox/photo.jpg"]
    assert atlas.entry("已整理/it's $(calc) `x`.txt").id == ids_before["inbox/it's $(calc) `x`.txt"]
    assert run.deleted == 1 and not any(p.startswith(".fileatlas") for p in atlas.paths())


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell 腳本在 Windows 上實際執行")
def test_powershell_script_stops_when_source_changed(messy, tmp_path):
    atlas, root, plan_id = messy
    script = _export(atlas, plan_id, "ps1", tmp_path / "plan.ps1")
    write_file(root / "inbox" / "it's $(calc) `x`.txt", "changed by user", mtime_ns=OLD_NS + 5 * 10**9)
    r = _run_ps1(script)
    assert r.returncode != 0 and "已變更" in r.stderr + r.stdout
    # 第 1 步（mkdir）已完成，第 2 步偵測到變更後停止；後面的改名與移除都沒有發生
    assert (root / "inbox" / "photo.jpg").exists() and (root / "inbox" / "junk.tmp").exists()


@pytest.mark.skipif(shutil.which("sh") is None, reason="需要 POSIX sh")
def test_sh_script_applies_plan(messy, tmp_path):
    atlas, root, plan_id = messy
    script = _export(atlas, plan_id, "sh", tmp_path / "plan.sh")
    r = subprocess.run(["sh", str(script)], capture_output=True)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    _expected_after(root, plan_id)


@pytest.mark.skipif(shutil.which("sh") is None, reason="需要 POSIX sh")
def test_sh_script_with_replaced_root_runs_elsewhere(messy, tmp_path):
    # 模擬在容器內匯出、到主機上執行：腳本只碰 --root 指向的資料夾
    atlas, root, plan_id = messy
    elsewhere = tmp_path / "host view"
    shutil.copytree(root, elsewhere, copy_function=shutil.copy2)
    target = elsewhere.as_posix()
    if sys.platform == "win32":  # Git for Windows 的 sh 以 /c/... 表示 C:/...；--root 對 sh 必須是 POSIX 絕對路徑
        target = "/" + target[0].lower() + target[2:]
    with atlas.sf() as s:
        text = export_script(s, plan_id, "sh", target + "/")
    assert str(root) + "/" not in text.decode("utf-8")
    script = tmp_path / "plan.sh"
    script.write_bytes(text)
    r = subprocess.run(["sh", str(script)], capture_output=True)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    _expected_after(elsewhere, plan_id)
    assert (root / "inbox" / "photo.jpg").exists()  # 原本的資料夾沒被動到


def test_ps1_with_replaced_root_uses_windows_paths(messy):
    atlas, _, plan_id = messy
    with atlas.sf() as s:
        ps1 = export_script(s, plan_id, "ps1", "D:/nas/photos/").decode("utf-8-sig")
    assert "$FaRoot = '\\\\?\\D:\\nas\\photos'" in ps1 and "$src = 'inbox\\photo.jpg'" in ps1
    assert f"$dst = '.fileatlasdelete\\{plan_id}\\inbox\\junk.tmp'" in ps1
    assert "根目錄已以 D:\\nas\\photos 取代" in ps1


@pytest.mark.parametrize(("fmt", "root"), [
    ("sh", "relative/dir"), ("sh", "C:\\photos"), ("ps1", "/srv/photos"), ("ps1", "photos"),
    ("sh", "/srv/pho\ntos"),
])
def test_replaced_root_must_be_absolute_for_script_format(messy, fmt, root):
    atlas, _, plan_id = messy
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="--root"):
        export_script(s, plan_id, fmt, root)


def test_only_observe_plans_can_be_exported(env):
    atlas, svc, key = env
    atlas.reconfigure(max_mode="organize")
    r = propose(svc, key("o", mode="organize"), [{"op": "mkdir", "name": "x"}])
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="observe"):
        export_script(s, r["plan_id"], "ps1")


def test_script_quotes_agent_text_safely(messy):
    atlas, root, plan_id = messy
    with atlas.sf() as s:
        plan = s.get(Plan, plan_id)
        plan.title = "整理\nRemove-Item -Recurse C:\\ ; rm -rf /"
        s.commit()
        ps1 = export_script(s, plan_id, "ps1", "D:\\photos").decode("utf-8-sig")
        sh = export_script(s, plan_id, "sh").decode("utf-8")
    # agent 提供的標題只能出現在單行註解中，換行被移除
    for text in (ps1, sh):
        line = next(ln for ln in text.splitlines() if "Remove-Item -Recurse" in ln)
        assert line.startswith("#")
