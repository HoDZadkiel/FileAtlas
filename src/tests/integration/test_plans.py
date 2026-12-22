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


# ---- masked ----------------------------------------------------------------


@pytest.mark.parametrize("template", ["{name}?", "{parent}:", "{name}.", "{name:300}", "{seq:{name}}", "{mtime:{parent}}"])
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
    assert "'D:\\nas\\photos\\inbox\\photo.jpg'" in ps1
    assert f"CreateDirectory('D:\\nas\\photos\\.fileatlasdelete\\{plan_id}\\inbox')" in ps1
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
        ps1 = export_script(s, plan_id, "ps1").decode("utf-8-sig")
        sh = export_script(s, plan_id, "sh").decode("utf-8")
    # agent 提供的標題只能出現在單行註解中，換行被移除
    for text in (ps1, sh):
        line = next(ln for ln in text.splitlines() if "Remove-Item -Recurse" in ln)
        assert line.startswith("#")
