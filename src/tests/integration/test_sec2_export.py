"""匯出的腳本：和 Executor 用同樣的規則決定能不能匯出；執行時只動根目錄裡的東西，失敗時檔案都還在。"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from fileatlas.executor import export
from fileatlas.executor.export import export_script
from fileatlas.services import plan_admin
from fileatlas.surveyor.rules import Rules
from tests.conftest import OLD_NS, link_dir, write_file
from tests.integration.test_security_export import RUNNABLE, SHELLS, WINDOWS, _run, _script, suggest  # noqa: F401

posix_only = pytest.mark.skipif(WINDOWS, reason="POSIX 的權限與擁有者")
windows_ps = pytest.mark.skipif(not WINDOWS or "powershell" not in RUNNABLE, reason="需要 Windows PowerShell")
REPLACE = {"op": "move", "source": "inbox/a.txt", "dest_dir": "out", "replace": True}


def _refused(atlas, pid, match, fmt="sh"):
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match=match):
        export_script(s, pid, fmt, "/srv/x" if fmt == "sh" else "D:\\x")


def _err(r) -> str:
    raw = r.stderr + r.stdout
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp950", "replace")


# ---- 匯出前的檢查：與 Executor 相同 ------------------------------------------------


RENAME, MOVE = {"op": "rename", "source": "box", "name": "crate"}, {"op": "move", "source": "box", "dest_dir": "out"}


@pytest.mark.parametrize(("pattern", "op"), [
    ("**/box/private", RENAME), ("bo*/private", RENAME), ("bo*/private", MOVE), ("*/private/*.txt", MOVE)])
def test_export_refuses_a_folder_whose_excluded_content_would_become_visible(suggest, pattern, op):  # noqa: F811
    """使用者用位置排除的內容不在索引中，只有看磁碟才知道；搬走之後規則不再符合，下次掃描 agent 就看得到。"""
    atlas, root, plan = suggest
    write_file(root / "box" / "private" / "x.txt", "secret")
    pid = plan([op])  # 提出時就有的規則在提出時拒絕
    atlas.reconfigure(exclude=[pattern])
    _refused(atlas, pid, "原本被排除")


@pytest.mark.parametrize(("pattern", "op"), [("**/box/private", MOVE), ("*/private/*.txt", RENAME)])
def test_export_allows_a_folder_whose_content_stays_excluded(suggest, pattern, op):  # noqa: F811
    atlas, root, plan = suggest
    atlas.reconfigure(exclude=[pattern])
    write_file(root / "box" / "private" / "x.txt", "secret")
    pid = plan([op])
    with atlas.sf() as s:
        assert export_script(s, pid, "sh", "/srv/x")


def test_export_uses_the_rules_in_the_config_file(suggest):  # noqa: F811
    atlas, root, plan = suggest
    write_file(root / "box" / "private" / "x.txt", "secret")
    pid = plan([{"op": "rename", "source": "box", "name": "crate"}])
    cfg = atlas.settings.targets[0].model_copy(update={"exclude": ["*/private"]})
    assert Rules(cfg, True).hides("box/private", "dir")
    cfg = cfg.model_copy(update={"exclude": ["bo*/private"]})
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="原本被排除"):
        export_script(s, pid, "sh", "/srv/x", cfg)


@pytest.mark.parametrize("op", [{"op": "rename", "source": "_admin", "name": "archive"},
                                {"op": "move", "source": "_admin", "dest_dir": "out"},
                                {"op": "remove", "source": "_admin"}], ids=["rename", "move", "remove"])
def test_export_refuses_the_parent_of_the_quarantine(suggest, op):  # noqa: F811
    """隔離目錄跟著上層一起搬走後，已移除的檔案會重新進入索引，也無法再還原。"""
    atlas, root, plan = suggest
    atlas.reconfigure(quarantine_dir="_admin/trash")
    write_file(root / "_admin" / "note.txt", "x")
    write_file(root / "_admin" / "trash" / "1" / "old.txt", "removed")
    _refused(atlas, plan([op]), "安全移除目錄")


def test_ordinary_folder_operations_can_still_be_exported(suggest):  # noqa: F811
    atlas, root, plan = suggest
    atlas.reconfigure(exclude=["**/node_modules", "clients/*/contracts"])
    write_file(root / "box" / "node_modules" / "x.js", "x")
    pid = plan([{"op": "rename", "source": "box", "name": "crate"}])
    with atlas.sf() as s:
        assert export_script(s, pid, "sh", "/srv/x")


def test_sh_on_windows_refuses_names_that_utf8_cannot_express(suggest, monkeypatch):  # noqa: F811
    """Windows 的名稱可以有落單的 surrogate；當成位元組輸出會變成另一個合法的名稱，腳本就動到別的資料夾。"""
    from sqlalchemy import select

    from fileatlas.store.models import Entry

    atlas, _, plan = suggest
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    name = "\udce4\udcbd\udca0"  # 以 surrogateescape 編碼剛好是「你」
    with atlas.sf() as s:
        e = s.scalar(select(Entry).where(Entry.rel_path == "inbox/a.txt"))
        e.name_raw = name.encode("utf-8", "surrogatepass")
        s.flush()
        monkeypatch.setattr(export, "_check_problems", lambda *a: [])  # 這個名稱不在磁碟上
        monkeypatch.setattr(export, "IS_WINDOWS", False)
        assert "你".encode() not in export_script(s, pid, "sh", "/srv/x").split(b"\nfa_root=")[0]
        monkeypatch.setattr(export, "IS_WINDOWS", True)
        with pytest.raises(plan_admin.PlanStateError, match="--format ps1"):
            export_script(s, pid, "sh", "/srv/x")
        s.rollback()


# ---- plan export 指令 ------------------------------------------------------------


@pytest.fixture
def cli(suggest, tmp_path, monkeypatch):  # noqa: F811
    import yaml

    from fileatlas.cli import app

    atlas, root, plan = suggest
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "out"}])
    cfg = tmp_path / "atlas.yaml"
    cfg.write_text(yaml.safe_dump({"targets": [{"name": "t", "root": str(root)}]}), encoding="utf-8")
    monkeypatch.setenv("FILEATLAS_CONFIG", str(cfg))
    monkeypatch.setenv("FILEATLAS_DATABASE_URL", atlas.db_url)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return pid, work, lambda *a: CliRunner().invoke(app, ["plan", "export", str(pid), "--format", "sh", *a])


def test_export_command_creates_a_private_new_file(cli):
    pid, work, run = cli
    r = run()
    assert r.exit_code == 0, r.output
    out = work / f"plan-{pid}.sh"
    assert out.read_bytes().startswith(b"#!/bin/sh\n")
    if not WINDOWS:
        assert stat.S_IMODE(out.stat().st_mode) == 0o600
    before = out.read_bytes()
    r = run()
    assert r.exit_code == 1 and "已存在" in r.output and out.read_bytes() == before


def test_export_command_does_not_write_through_a_link(cli, tmp_path):
    """腳本是使用者接著要執行的東西：不能寫到別人用連結指定的位置。"""
    pid, work, run = cli
    elsewhere = tmp_path / "elsewhere.sh"
    try:
        (work / f"plan-{pid}.sh").symlink_to(elsewhere)
    except OSError:
        pytest.skip("這台電腦不允許建立 symlink")
    r = run()
    assert r.exit_code == 1 and "已存在" in r.output
    assert not elsewhere.exists()


# ---- 取代：先確認新檔，失敗時放回舊檔 -------------------------------------------------


@pytest.fixture
def replace(suggest):  # noqa: F811
    atlas, root, plan = suggest
    write_file(root / "out" / "a.txt", "old!")
    atlas.reconfigure(replaceable=[{"ext": ["txt"]}])
    return atlas, root, plan([REPLACE])


@pytest.mark.parametrize("shell", RUNNABLE)
def test_replace_keeps_the_old_file_in_quarantine(replace, tmp_path, shell):
    atlas, root, pid = replace
    r = _run(shell, _script(atlas, pid, shell, tmp_path))
    assert r.returncode == 0, _err(r)
    assert (root / "out" / "a.txt").read_text() == "aaa" and not (root / "inbox" / "a.txt").exists()
    assert (root / ".fileatlasdelete" / str(pid) / "out" / "a.txt").read_text() == "old!"


@pytest.mark.parametrize("shell", RUNNABLE)
@pytest.mark.parametrize("change", ["missing", "modified"])
def test_replace_leaves_the_old_file_alone_when_the_new_one_changed(replace, tmp_path, shell, change):
    """能改新檔的人不一定能改目的地：新檔有問題時，舊檔要留在原位。"""
    atlas, root, pid = replace
    script = _script(atlas, pid, shell, tmp_path)
    new = root / "inbox" / "a.txt"
    new.unlink() if change == "missing" else write_file(new, "changed", OLD_NS + 5 * 10**9)
    assert _run(shell, script).returncode != 0
    assert (root / "out" / "a.txt").read_text() == "old!"
    assert not (root / ".fileatlasdelete").exists()


def _inject(script, before: str, line: str):
    """在腳本的函式中插入一行，重現「檢查之後、下一個動作之前」被別人改動的情況。"""
    text = script.read_bytes().decode("utf-8")
    assert text.count(before) == 1, (before, text.count(before))
    script.write_bytes(text.replace(before, line + before).encode("utf-8"))
    return script


@pytest.mark.parametrize("shell", RUNNABLE)
def test_replace_puts_the_old_file_back_when_the_second_move_fails(replace, tmp_path, shell):
    atlas, root, pid = replace
    script = _script(atlas, pid, shell, tmp_path)
    new = root / "inbox" / "a.txt"
    if shell == "powershell":
        _inject(script, "    Move-FaItem $src $dst 'file' $size $ticks $false\r\n", f"    [IO.File]::Delete('{new}')\r\n")
    else:
        _inject(script, '  (fa_move "$1" "$2" file "$5" \'\')', f"  rm -- '{new.as_posix()}'\n")
    r = _run(shell, script)
    assert r.returncode != 0 and "放回原位" in _err(r)
    assert (root / "out" / "a.txt").read_text() == "old!"
    assert not (root / ".fileatlasdelete" / str(pid) / "out" / "a.txt").exists()


# ---- 安全移除目錄 ------------------------------------------------------------------


@pytest.mark.parametrize("shell", RUNNABLE)
def test_second_plan_reuses_the_quarantine(suggest, tmp_path, shell):  # noqa: F811
    atlas, root, plan = suggest
    for src in ("inbox/a.txt", "box/sub"):
        pid = plan([{"op": "remove", "source": src}])
        r = _run(shell, _script(atlas, pid, shell, tmp_path))
        assert r.returncode == 0, _err(r)
        assert (root / ".fileatlasdelete" / str(pid) / src).exists() and not (root / src).exists()


@pytest.mark.parametrize("shell", RUNNABLE)
def test_folder_above_the_quarantine_may_be_shared(suggest, tmp_path, shell):  # noqa: F811
    """只有隔離目錄本身和底下要是私人的；上層是使用者平常的資料夾。"""
    atlas, root, plan = suggest
    atlas.reconfigure(quarantine_dir="_admin/trash")
    write_file(root / "_admin" / "note.txt", "x")
    if not WINDOWS:
        (root / "_admin").chmod(0o755)
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    r = _run(shell, _script(atlas, pid, shell, tmp_path))
    assert r.returncode == 0, _err(r)
    assert (root / "_admin" / "trash" / str(pid) / "inbox" / "a.txt").read_text() == "aaa"


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("level", ["", "1", "1/inbox"])
def test_sh_refuses_a_quarantine_that_others_can_enter(suggest, tmp_path, shell, level):  # noqa: F811
    """原本靠上層資料夾權限保護的檔案，搬進別人進得去的資料夾就變成誰都讀得到。"""
    atlas, root, plan = suggest
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    assert pid == 1
    d = root / ".fileatlasdelete"
    for p in (d, d / "1", d / "1" / "inbox"):
        p.mkdir(mode=0o700)
    (d / level).chmod(0o755)
    script = _script(atlas, pid, shell, tmp_path)
    r = _run(shell, script)
    assert r.returncode != 0 and "chmod 700" in _err(r)
    assert (root / "inbox" / "a.txt").exists()
    assert [p.name for p in d.rglob("*") if p.is_file()] == []  # 檢查用的檔案不留下
    (d / level).chmod(0o700)
    assert _run(shell, script).returncode == 0


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
def test_sh_refuses_a_quarantine_owned_by_someone_else(suggest, tmp_path, shell):  # noqa: F811
    atlas, root, plan = suggest
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    (root / ".fileatlasdelete").mkdir(mode=0o700)
    script = _script(atlas, pid, shell, tmp_path)
    if os.getuid() == 0:
        os.chown(root / ".fileatlasdelete", 12345, 12345)
    else:  # 不能改擁有者：改成讓腳本以為資料夾屬於別人
        _inject(script, "fa_me=$(id -u)", "fa_owner() { echo 12345:700; }\n")
    r = _run(shell, script)
    assert r.returncode != 0 and "別的帳號" in _err(r)
    assert (root / "inbox" / "a.txt").exists()


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
def test_sh_works_where_permissions_cannot_be_set(suggest, tmp_path, shell):  # noqa: F811
    """掛載時指定擁有者與權限的網路磁碟：每個項目都顯示同樣的擁有者與 755，仍要能使用。"""
    atlas, root, plan = suggest
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    (root / ".fileatlasdelete").mkdir(mode=0o755)
    script = _inject(_script(atlas, pid, shell, tmp_path), "fa_me=$(id -u)",
                     "fa_owner() { echo 12345:755; }\nfa_owner_in() { echo 12345:755; }\n")
    r = _run(shell, script)
    assert r.returncode == 0, _err(r)


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
def test_sh_only_changes_the_mode_of_the_folder_it_created(suggest, tmp_path, shell):  # noqa: F811
    """建立之後、設定權限之前被換成連結：不能改到連結另一端的資料夾。"""
    atlas, root, plan = suggest
    other = tmp_path / "public"
    other.mkdir()
    other.chmod(0o755)
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    q = root / ".fileatlasdelete"
    script = _inject(_script(atlas, pid, shell, tmp_path), '    cd -P -- "./$fa_n"',
                     f"    if [ \"$fa_n\" = .fileatlasdelete ]; then rmdir '{q}'; ln -s '{other}' '{q}'; fi\n")
    r = _run(shell, script)
    assert r.returncode != 0
    assert stat.S_IMODE(other.stat().st_mode) == 0o755 and list(other.iterdir()) == []
    assert (root / "inbox" / "a.txt").exists()


def _sddl(path) -> str:
    r = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-Acl -LiteralPath '{path}').Sddl"],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


@windows_ps
def test_ps1_quarantine_is_limited_to_the_user_and_administrators(suggest, tmp_path):  # noqa: F811
    """移除只是搬走：其他能寫入共用資料夾的帳號不能把留存的檔案真的刪掉。"""
    atlas, root, plan = suggest
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    script = _script(atlas, pid, "powershell", tmp_path)
    r = _run("powershell", script)
    assert r.returncode == 0, _err(r)
    for p in (root / ".fileatlasdelete", root / ".fileatlasdelete" / str(pid), root / ".fileatlasdelete" / str(pid) / "inbox"):
        dacl = _sddl(p).split("D:", 1)[1]
        assert dacl.startswith("P") and len(re.findall(r"\(A;OICI;FA;;;", dacl)) == 3 == dacl.count("("), dacl


@windows_ps
def test_ps1_refuses_a_plan_folder_that_others_can_write(suggest, tmp_path):  # noqa: F811
    """這份計畫的資料夾只會由腳本建立；已經有一個權限不同的，就是別人放的。"""
    atlas, root, plan = suggest
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    (root / ".fileatlasdelete" / str(pid)).mkdir(parents=True)
    r = _run("powershell", _script(atlas, pid, "powershell", tmp_path))
    assert r.returncode != 0 and "安全移除目錄" in _err(r)
    assert (root / "inbox" / "a.txt").exists()


@windows_ps
def test_ps1_recognises_folders_owned_by_another_account(suggest, tmp_path):  # noqa: F811
    atlas, root, plan = suggest
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    (root / ".fileatlasdelete").mkdir()
    script = _script(atlas, pid, "powershell", tmp_path)
    text = script.read_bytes().decode("utf-8-sig")
    # 換成另一個帳號的 SID：等於由別人來執行，資料夾就不是他的
    text, n = re.subn(r"\[System\.Security\.Principal\.WindowsIdentity\]::GetCurrent\(\)\.User\.Value", "'S-1-5-21-1-2-3-1001'", text)
    assert n == 1
    script.write_bytes(text.encode("utf-8-sig"))
    r = _run("powershell", script)
    owner = _sddl(root / ".fileatlasdelete").split("G:")[0]
    if owner == "O:BA":
        pytest.skip("以系統管理員執行：資料夾屬於 Administrators")
    assert r.returncode != 0 and "別的帳號" in _err(r)
    assert (root / "inbox" / "a.txt").exists()


# ---- 上層資料夾在檢查之後被換掉 --------------------------------------------------------


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("swapped", ["out", "box"])
def test_sh_move_stays_in_the_folders_it_checked(suggest, tmp_path, shell, swapped):  # noqa: F811
    """搬移前的最後一刻，上層資料夾被改名、原處換成連結：檔案不能跑到外面，外面的也不能搬進來。"""
    if not os.path.isdir("/proc/self/fd"):
        pytest.skip("沒有 /proc 時只能固定目的地")
    atlas, root, plan = suggest
    outside = tmp_path / "outside"
    write_file(outside / "sub" / "private.txt", "private")
    pid = plan([{"op": "move", "source": "box/sub", "dest_dir": "out"}])
    script = _inject(_script(atlas, pid, shell, tmp_path), '  fa_run mv "$fa_mv" -- "$fa_from"',
                     f"  mv '{root}/{swapped}' '{root}/moved'; ln -s '{outside}' '{root}/{swapped}'\n")
    r = _run(shell, script)
    assert r.returncode == 0, _err(r)
    assert sorted(p.name for p in outside.rglob("*")) == ["private.txt", "sub"]
    out = root / ("moved" if swapped == "out" else "out")
    assert (out / "sub" / "b.txt").read_text() == "bbb"


@windows_ps
@pytest.mark.parametrize("held", ["out", "box"])
def test_ps1_holds_the_parent_folders_until_the_move_is_done(suggest, tmp_path, held):  # noqa: F811
    atlas, root, plan = suggest
    write_file(root / "out" / "x.txt", "x")
    pid = plan([{"op": "move", "source": "box/sub", "dest_dir": "out"}])
    script = _script(atlas, pid, "powershell", tmp_path)
    log = tmp_path / "swap.log"
    _inject(script, "      Rename(item, dst[dst.Count - 1], Last(to));",
            f'      try {{ System.IO.Directory.Move(@"{root}\\{held}", @"{root}\\moved"); }}'
            f' catch (System.IO.IOException) {{ System.IO.File.WriteAllText(@"{log}", "held"); }}\r\n')
    r = _run("powershell", script)
    assert r.returncode == 0, _err(r)
    assert log.read_text() == "held"
    assert (root / "out" / "sub" / "b.txt").read_text() == "bbb"


@pytest.mark.skipif(not WINDOWS, reason="junction")
@pytest.mark.parametrize("shell", RUNNABLE)
@pytest.mark.parametrize("via_share", [False, True], ids=["local", "share"])
@pytest.mark.parametrize("by_volume", [False, True], ids=["path", "volume"])
def test_scripts_recognise_every_kind_of_junction(suggest, tmp_path, shell, via_share, by_volume):  # noqa: F811
    """Git Bash 把網路磁碟上的 junction，以及用磁碟區名稱指定目標的 junction 都當成普通資料夾。"""
    atlas, root, plan = suggest
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "out"}])
    kw = {}
    if via_share:
        unc = f"\\\\localhost\\{str(root)[0]}${str(root)[2:]}"
        if not os.path.isdir(unc):
            pytest.skip("不能以網路路徑存取自己的磁碟")
        kw["root"] = unc if shell == "powershell" else unc.replace("\\", "/")
    script = _script(atlas, pid, shell, tmp_path, **kw)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = str(outside)
    if by_volume:
        import ctypes

        buf = ctypes.create_unicode_buffer(64)
        assert ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(target[:3], buf, 64)
        target = buf.value + target[3:]
    (root / "out").rmdir()
    link_dir(root / "out", target)
    r = _run(shell, script)
    assert r.returncode != 0 and "連結" in _err(r), _err(r)
    assert list(outside.iterdir()) == [] and (root / "inbox" / "a.txt").exists()
    os.rmdir(root / "out")
    (root / "out").mkdir()
    r = _run(shell, script)
    assert r.returncode == 0, _err(r)
    assert (root / "out" / "a.txt").read_text() == "aaa"


@pytest.mark.skipif(not WINDOWS, reason="Windows 的網路路徑")
@pytest.mark.parametrize("shell", RUNNABLE)
def test_scripts_remove_and_replace_on_a_share(replace, tmp_path, shell):
    atlas, root, pid = replace
    unc = f"\\\\localhost\\{str(root)[0]}${str(root)[2:]}"
    if not os.path.isdir(unc):
        pytest.skip("不能以網路路徑存取自己的磁碟")
    script = _script(atlas, pid, shell, tmp_path, root=unc if shell == "powershell" else unc.replace("\\", "/"))
    r = _run(shell, script)
    assert r.returncode == 0, _err(r)
    assert (root / "out" / "a.txt").read_text() == "aaa"
    assert (root / ".fileatlasdelete" / str(pid) / "out" / "a.txt").read_text() == "old!"


# ---- 特殊名稱 --------------------------------------------------------------------


@pytest.mark.parametrize("shell", RUNNABLE)
def test_scripts_handle_unusual_folder_names(suggest, tmp_path, shell):  # noqa: F811
    """上層資料夾逐層進入，每一層的名稱都要照原樣使用。"""
    atlas, root, plan = suggest
    folders = ["中文 資料夾", "-n", "it's $(x) `y`", "[a]*" if not WINDOWS else "[a]", "~", "深" * 60]
    for f in folders:
        write_file(root / "box" / f / "內 層" / "檔 案.txt", f)
    atlas.reconfigure(replaceable=[{"ext": ["txt"]}])
    pid = plan([*({"op": "remove", "source": f"box/{f}/內 層/檔 案.txt"} for f in folders[:3]),
                *({"op": "move", "source": f"box/{f}/內 層", "dest_dir": f"box/{folders[0]}" if i else "out"}
                  for i, f in enumerate(folders[3:4])),
                {"op": "rename", "source": f"box/{folders[4]}/內 層/檔 案.txt", "name": "新 名.TXT"},
                {"op": "mkdir", "dest_dir": f"box/{folders[5]}", "name": "新 資料夾"}])
    r = _run(shell, _script(atlas, pid, shell, tmp_path))
    assert r.returncode == 0, _err(r)
    q = root / ".fileatlasdelete" / str(pid) / "box"
    for f in folders[:3]:
        assert (q / f / "內 層" / "檔 案.txt").read_text(encoding="utf-8") == f
    assert (root / "out" / "內 層" / "檔 案.txt").read_text(encoding="utf-8") == folders[3]
    assert (root / "box" / folders[4] / "內 層" / "新 名.TXT").exists()
    assert (root / "box" / folders[5] / "新 資料夾").is_dir()


@pytest.mark.parametrize("shell", RUNNABLE)
def test_case_only_rename_is_undone_when_it_cannot_finish(suggest, tmp_path, shell):  # noqa: F811
    """只改大小寫要經過暫存名稱；第二段失敗時不能留在暫存名稱。"""
    atlas, root, plan = suggest
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "A.txt"}])
    script = _script(atlas, pid, shell, tmp_path)
    blocker = root / "inbox" / "A.txt"
    if shell == "powershell":
        _inject(script, "    Move-FaItem $tmp $dst $kind $size $ticks $false\r\n",
                f"    [void][IO.Directory]::CreateDirectory('{blocker}')\r\n")
    else:
        _inject(script, '  (fa_move "$3" "$2" "$4" "$5" \'\')', f"  mkdir -- '{blocker.as_posix()}'\n")
    r = _run(shell, script)
    assert r.returncode != 0
    names = {p.name: p for p in (root / "inbox").iterdir() if p.is_file()}
    assert len(names) == 1 and next(iter(names.values())).read_text() == "aaa"
    if WINDOWS or sys.platform == "darwin":  # 不分大小寫：原名也被佔用，要說明檔案在哪裡
        assert next(iter(names)) in _err(r)
    else:
        assert "a.txt" in names


def test_scripts_do_not_need_fileatlas(suggest):  # noqa: F811
    atlas, _, plan = suggest
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    with atlas.sf() as s:
        for fmt, root in (("sh", "/srv/x"), ("ps1", "D:\\x")):
            code = [ln for ln in export_script(s, pid, fmt, root).decode("utf-8-sig").splitlines() if not ln.startswith("#")]
            assert not any(re.search(r"\b(python|uv|fileatlas(\.exe)?) ", ln) for ln in code)


if shutil.which("shellcheck"):
    @pytest.mark.parametrize("dialect", ["sh", "dash"])
    def test_sh_script_is_portable(suggest, tmp_path, dialect):  # noqa: F811
        atlas, root, plan = suggest
        pid = plan([{"op": "remove", "source": "inbox/a.txt"}, {"op": "rename", "source": "box/sub", "name": "SUB"}])
        script = _script(atlas, pid, "sh", tmp_path)
        r = subprocess.run(["shellcheck", "-s", dialect, "-S", "warning", str(script)], capture_output=True, check=False)
        assert r.returncode == 0, r.stdout.decode("utf-8", "replace")
