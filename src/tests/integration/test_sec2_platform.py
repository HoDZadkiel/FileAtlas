"""檔案系統存取：確認過的與實際開啟、列舉的必須是同一個項目；大小寫與掛載點的判斷不受其他人放的名稱影響。"""

from __future__ import annotations

import os
import stat
import struct
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import Engine, event, select

from fileatlas.extractors.pipeline import run_job
from fileatlas.platform import fs
from fileatlas.platform.acl import replaceable_by_others
from fileatlas.store.db import upgrade
from fileatlas.store.models import ScanTarget
from fileatlas.surveyor import runner as runner_mod
from tests.conftest import link_dir, write_file

windows_only = pytest.mark.skipif(os.name != "nt", reason="只有 Windows 以這種方式開檔")
posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX 的檔案權限")

if os.name == "nt":
    from fileatlas.platform import winfs


@pytest.fixture
def box(tmp_path):
    """root/t 是一般資料夾，out 在範圍外；兩邊的檔名相同。"""
    write_file(tmp_path / "root" / "t" / "a.txt", "mine")
    write_file(tmp_path / "out" / "a.txt", "PRIVATE")
    write_file(tmp_path / "out" / "private.txt", "PRIVATE")
    return tmp_path


def swap_in_link(box: Path) -> None:
    os.rename(box / "root" / "t", box / "away")
    link_dir(box / "root" / "t", box / "out")


def swap_back(box: Path) -> None:
    (os.rmdir if os.name == "nt" else os.unlink)(box / "root" / "t")
    os.rename(box / "away", box / "root" / "t")


@pytest.fixture(params=["local", pytest.param("share", marks=windows_only)])
def disk(request, monkeypatch):
    """share：網路共享的用戶端是把整條路徑交給伺服器，要改用持有每一層的方式。"""
    if request.param == "share":
        monkeypatch.setattr(winfs, "_anchored", lambda _fd: False)
    return request.param


# ---- 開啟與列舉的是確認過的那一個 ------------------------------------------------


def test_folder_that_changes_back_and_forth_is_not_read_through(box, monkeypatch, disk):
    """資料夾在開啟之後換回來、檢查途中又換成連結：讀到的仍然不能是範圍外的檔案。"""
    root = fs.to_os_path(str(box / "root"))
    swap_in_link(box)
    real, seen = os.lstat, []

    def toggle(path, **kw):
        if str(path).startswith(root):
            seen.append(path)
            (swap_back if len(seen) == 1 else swap_in_link)(box)
        return real(path, **kw)

    monkeypatch.setattr(fs.os, "lstat", toggle)
    with pytest.raises(OSError):
        fs.open_readonly(os.path.join(root, "t", "a.txt"), root)


def _reparse(folder: Path, target: Path | None) -> None:
    """把空資料夾原地變成通往 target 的 junction；target=None 時變回一般資料夾。不用改名，所以持有它也擋不住。"""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_char_p, wintypes.DWORD,
                                    ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    name = f"\\??\\{target}".encode("utf-16-le") if target else b""
    names = struct.pack("<4H", 0, len(name), len(name) + 2, 0) + name + bytes(4) if target else b""
    data = struct.pack("<LHH", winfs.MOUNT_POINT, len(names), 0) + names
    h = k32.CreateFileW(str(folder), 0x40000000, 0x7, None, 3, 0x02200000, None)  # GENERIC_WRITE
    set_reparse_point, delete_reparse_point = 0x000900A4, 0x000900AC
    ok = k32.DeviceIoControl(h, set_reparse_point if target else delete_reparse_point, data, len(data),
                             None, 0, ctypes.byref(wintypes.DWORD()), None)
    k32.CloseHandle(h)
    assert ok, ctypes.get_last_error()


@windows_only
def test_listing_stays_with_the_folder_that_was_checked(box, monkeypatch, disk):
    """確認之後、列舉之前空資料夾變成連結，列舉完又變回來：不能列出連結那一頭的名稱。"""
    folder, root = box / "root" / "t", fs.to_os_path(str(box / "root"))
    (folder / "a.txt").unlink()
    real = winfs._scan

    def listing(*args):
        _reparse(folder, box / "out")
        assert "private.txt" in os.listdir(folder)
        items = list(real(*args))
        _reparse(folder, None)
        return iter(items)

    monkeypatch.setattr(winfs, "_scan", listing)
    assert fs.list_dir(os.path.join(root, "t"), root=root) == ([], [])


@windows_only
def test_lookalike_name_does_not_hide_a_link(tmp_path):
    """'ﬁnance'（連字）和 'finance' 是兩個資料夾：前者是通往後者的連結時，不能因為名稱相近就當成同一個。"""
    write_file(tmp_path / "finance" / "pay.txt", "secret")
    link_dir(tmp_path / "ﬁnance", tmp_path / "finance")
    root = fs.to_os_path(str(tmp_path))
    with pytest.raises(OSError):
        fs.open_readonly(os.path.join(root, "ﬁnance", "pay.txt"), root)
    with pytest.raises(OSError):
        fs.list_dir(os.path.join(root, "ﬁnance"), root=root)


def test_followed_link_pointed_elsewhere_after_the_listing_is_not_read(tmp_path, make_atlas, monkeypatch):
    """跟隨連結時，敏感檔規則看的是真正讀到的檔案，不是列舉當時連結指向的那一個。"""
    root = tmp_path / "root"
    write_file(root / "top.txt", "t")
    write_file(tmp_path / "decoy" / "config.json", "{}")
    write_file(tmp_path / "home" / ".secret" / "config.json", "{}")
    link_dir(root / "d", tmp_path / "decoy")
    atlas = make_atlas(root, follow_symlinks=True, sensitive=["**/.secret"], inode_stable=False)

    def repoint_then_read(job, *args):
        if job.meta.rel_path == "d/config.json":
            (os.rmdir if os.name == "nt" else os.unlink)(root / "d")
            link_dir(root / "d", tmp_path / "home" / ".secret")
        return run_job(job, *args)

    monkeypatch.setattr(runner_mod, "run_job", repoint_then_read)
    assert atlas.scan().errors == 1
    assert not atlas.entry("d/config.json").is_sensitive and atlas.entry("d/config.json").hash_xx is None
    assert atlas.entry("top.txt").hash_xx
    (os.rmdir if os.name == "nt" else os.unlink)(root / "d")
    link_dir(root / "d", tmp_path / "decoy")
    monkeypatch.setattr(runner_mod, "run_job", run_job)
    assert atlas.scan().errors == 0 and atlas.entry("d/config.json").hash_xx  # 一般的連結照常讀取


# ---- Windows：列舉結果、共享、別人占用的檔案 --------------------------------------


@windows_only
@pytest.mark.parametrize("need_inode", [True, False])
def test_listing_reports_the_same_metadata_as_the_system(tmp_path, disk, need_inode):
    """metadata 與先前記錄的不同，每個檔案都會被當成有修改。"""
    folder = tmp_path / "d"
    for name in ("a.txt", "run.EXE", "x.cmd", "空白 .txt", "😀.txt", "ro.txt"):
        write_file(folder / name, name)
    (folder / "sub").mkdir()
    os.chmod(folder / "ro.txt", stat.S_IREAD)
    os.link(folder / "a.txt", folder / "hard.txt")
    link_dir(folder / "junction", tmp_path)
    path = fs.to_os_path(str(folder))
    entries, errors = fs.list_dir(path, need_inode=need_inode, root=fs.to_os_path(str(tmp_path)))
    assert errors == [] and {e.name for e in entries} == set(os.listdir(path))
    with os.scandir(path) as it:
        listed = {de.name: de for de in it}
    for e in entries:
        st = os.lstat(os.path.join(path, e.name)) if need_inode else listed[e.name].stat(follow_symlinks=False)
        assert (e.inode, e.device) == ((str(st.st_ino), str(st.st_dev)) if need_inode else (None, None))
        assert (e.mode, e.win_attrs, e.mtime_ns, e.birthtime_ns) == (
            st.st_mode, st.st_file_attributes, st.st_mtime_ns, st.st_birthtime_ns), e.name
        assert e.kind == {"junction": "symlink", "sub": "dir"}.get(e.name, "file")
        assert e.size == (st.st_size if e.kind == "file" else 0) and not e.is_placeholder
    os.chmod(folder / "ro.txt", stat.S_IWRITE)


@windows_only
def test_names_written_differently_still_open_the_same_file(box, disk):
    """Windows 不分大小寫：設定或索引裡的寫法與磁碟上不同，仍然是同一個檔案。"""
    root = fs.to_os_path(str(box / "root"))
    with fs.open_readonly(os.path.join(root, "T", "A.TXT"), root) as f:
        assert f.read() == b"mine"
    assert [e.name for e in fs.list_dir(os.path.join(root, "T"), root=root)[0]] == ["a.txt"]
    with fs.open_readonly(os.path.join(root.upper(), "t", "a.txt"), root.upper()) as f:
        assert f.read() == b"mine"


@windows_only
@pytest.mark.parametrize("listed, now, placeholder", [
    (0x20, 0x40020, False),  # 0x40000 在個別查詢中是「有延伸屬性」，不是雲端檔案
    (0x40020, 0x40020, True),  # 在列舉結果中才是「開啟時要從雲端取回」
    (0x20, 0x400020, True),
    (0x400020, 0x20, True),
])
def test_cloud_files_are_told_apart_from_files_with_extended_attributes(monkeypatch, listed, now, placeholder):
    def info(attrs):
        return winfs.WinStat(0o100666, 1, 0, 0, attrs, 0, 5, 6)

    monkeypatch.setattr(winfs, "_stat_by_name", lambda *_: info(now))
    st = winfs._stat_child(winfs._Folder(0, "x", True), "a", info(listed))
    assert fs._to_entry("a", st, "file").is_placeholder is placeholder


@windows_only
def test_large_and_empty_folders_are_listed_completely(tmp_path):
    (tmp_path / "empty").mkdir()
    names = {f"{i:04d}-{'n' * 80}.txt" for i in range(1500)}  # 一次的緩衝區放不下
    (tmp_path / "many").mkdir()
    for n in names:
        (tmp_path / "many" / n).touch()
    assert fs.list_dir(str(tmp_path / "empty")) == ([], [])
    assert {e.name for e in fs.list_dir(str(tmp_path / "many"), need_inode=False)[0]} == names


@windows_only
def test_folders_on_a_share_are_held_only_while_they_are_needed(box, monkeypatch):
    monkeypatch.setattr(winfs, "_anchored", lambda _fd: False)
    root = fs.to_os_path(str(box / "root"))
    write_file(box / "root" / "t" / "b.txt", "b")
    opened, real = [], winfs.open_fd
    monkeypatch.setattr(winfs, "open_fd", lambda name, *a: opened.append(name) or real(name, *a))
    with fs.keep_folders():
        for name in ("a.txt", "b.txt"):
            with fs.open_readonly(os.path.join(root, "t", name), root):
                pass
        assert sum(n.endswith("\\t") for n in opened) == 1  # 同一個資料夾的檔案共用，不逐檔再問伺服器一次
        with pytest.raises(PermissionError):  # 沿用期間不能被換成別的資料夾
            os.rename(box / "root" / "t", box / "away")
    os.rename(box / "root" / "t", box / "away")  # 用完就放開，不妨礙使用者
    os.rename(box / "away", box / "root" / "t")
    with fs.open_readonly(os.path.join(root, "t", "a.txt"), root):
        os.rename(box / "root" / "t" / "a.txt", box / "root" / "t" / "c.txt")  # 讀取中的檔案可以改名
    os.rename(box / "root" / "t", box / "away")
    assert not winfs.folders.kept


@windows_only
def test_failed_connection_is_not_reused(box, monkeypatch):
    """共享斷線後舊的 handle 都失效；繼續沿用的話，恢復連線之後同一個資料夾仍然讀不到。"""
    monkeypatch.setattr(winfs, "_anchored", lambda _fd: False)
    root = fs.to_os_path(str(box / "root"))
    path, real = os.path.join(root, "t", "a.txt"), winfs.open_fd

    def broken(name, *args):
        if name.endswith("a.txt"):
            raise OSError(0, "gone", path, 64)
        return real(name, *args)

    with fs.keep_folders():
        monkeypatch.setattr(winfs, "open_fd", broken)
        with pytest.raises(OSError):
            fs.open_readonly(path, root)
        assert not winfs.folders.kept
        monkeypatch.setattr(winfs, "open_fd", real)
        with fs.open_readonly(path, root) as f:
            assert f.read() == b"mine"


@windows_only
def test_link_followed_by_the_file_server_is_noticed(box):
    """途中的 junction 由伺服器跟隨，用戶端問到的路徑看不出來。以這台電腦自己的共享確認。"""
    share = f"\\\\localhost\\{box.drive[0]}$"
    try:
        os.listdir(share + str(box)[2:])
    except OSError:
        pytest.skip("這台電腦不能經由共享存取自己的磁碟")
    write_file(box / "out" / "sub" / "a.txt", "PRIVATE")
    write_file(box / "root" / "t" / "sub" / "a.txt", "mine")
    root = fs.to_os_path(share + str(box / "root")[2:])
    with fs.open_readonly(os.path.join(root, "t", "sub", "a.txt"), root) as f:
        assert f.read() == b"mine"
    swap_in_link(box)
    with pytest.raises(OSError):
        fs.open_readonly(os.path.join(root, "t", "sub", "a.txt"), root)
    with pytest.raises(OSError):
        fs.list_dir(os.path.join(root, "t", "sub"), root=root)


@pytest.fixture
def oplock(tmp_path):
    """另一個程式獨占 busy.txt，收到交還的要求也不回應。"""
    import ctypes
    from ctypes import wintypes

    path = write_file(tmp_path / "busy.txt", "busy")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                    ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    overlapped, request_batch_oplock, io_pending = ctypes.create_string_buffer(32), 0x00090008, 997
    h = k32.CreateFileW(str(path), 0x80000000, 0x7, None, 3, 0x40000000, None)  # GENERIC_READ、OVERLAPPED
    assert not k32.DeviceIoControl(h, request_batch_oplock, None, 0, None, 0, None, overlapped)
    assert ctypes.get_last_error() == io_pending
    released = []

    def release():
        if not released:
            released.append(k32.CloseHandle(h))

    yield path, release
    release()


@windows_only
def test_file_that_is_never_handed_back_is_an_error_not_a_hang(tmp_path, oplock, make_atlas, monkeypatch):
    path, release = oplock
    monkeypatch.setattr(winfs, "OPLOCK_WAIT", 0.3)
    monkeypatch.setattr(winfs, "_last_oplock_timeout", float("-inf"))
    write_file(tmp_path / "ok.txt", "ok")
    atlas = make_atlas(tmp_path, include=["*.txt"])
    guard = threading.Timer(20, release)  # 沒有期限的話，掃描會一直卡到這裡
    guard.start()
    t0 = time.monotonic()
    run = atlas.scan()
    guard.cancel()
    assert time.monotonic() - t0 < 15
    assert run.status == "succeeded" and run.errors == 1
    assert atlas.entry("ok.txt").hash_xx and atlas.entry("busy.txt").hash_xx is None


@windows_only
def test_file_handed_back_in_time_is_read(oplock, monkeypatch):
    path, release = oplock
    monkeypatch.setattr(winfs, "_last_oplock_timeout", float("-inf"))
    threading.Timer(0.3, release).start()
    with fs.open_readonly(str(path)) as f:
        assert f.read() == b"busy"


# ---- 掛載點 ---------------------------------------------------------------------


@pytest.mark.parametrize("newline", ["\r", "\v", "\x1c", "\x85", "\u2028"])
@pytest.mark.parametrize("space", ["\x1f", "\u2003"])
def test_mount_point_name_cannot_pose_as_another_mount(newline, space):
    """核心只跳脫空白、tab、換行與反斜線；其他字元都是名稱的一部分，不能拿來分行或分欄。"""
    name = f"/tmp/x{newline}{space.join(['1', '1', '0:1', '/', '/home/me/data'])}"
    info = f"22 1 8:1 / / rw - ext4 /dev/sda1 rw\n40 22 0:50 / {name} rw - fuse.sshfs evil rw\n"
    assert fs.fstype_from_mountinfo("/home/me/data/atlas.db", info) == "ext4"
    assert fs.fstype_from_mountinfo(f"{name}/a", info) == "fuse.sshfs"


# ---- 大小寫實測 -------------------------------------------------------------------


class FakeDisk:
    """以假的 lstat 模擬檔案系統：names 是 名稱 -> (inode, 硬連結數)。"""

    def __init__(self, monkeypatch, path: Path, names: dict[str, tuple[int, int]], insensitive: bool) -> None:
        self.names, self.insensitive, self.calls, self.gone = names, insensitive, 0, set()
        monkeypatch.setattr(fs.os, "stat", self.stat)
        monkeypatch.setattr(fs.os, "scandir", self.scandir)
        self.path = str(path)

    def scandir(self, _path):
        class It(list):
            __enter__, __exit__ = (lambda s: iter(s)), (lambda *_: None)
        return It(SimpleNamespace(name=n) for n in self.names)

    def stat(self, path, **_kw):
        self.calls += 1
        name = os.path.basename(path)
        found = name if name in self.names else None
        if found is None and self.insensitive:
            found = next((n for n in self.names if n.lower() == name.lower()), None)
        if found is None or self.calls in self.gone:
            raise FileNotFoundError(path)
        ino, links = self.names[found]
        return os.stat_result((stat.S_IFREG | 0o644, ino, 1, links, 0, 0, 0, 0, 0, 0))

    def probe(self) -> bool | None:
        return fs.probe_case_sensitive(self.path)


def test_two_files_that_differ_only_in_case_do_not_mean_case_is_ignored(tmp_path, monkeypatch):
    """認定成不分大小寫的話，只能看 docs 的 API key 也會看到 Docs。"""
    names = {f"n{i}": (i + 1, 1) for i in range(200)} | {f"N{i}": (i + 1000, 1) for i in range(200)}
    assert FakeDisk(monkeypatch, tmp_path, names, insensitive=False).probe() is True


@pytest.mark.parametrize("inode, links", [(0, 1), (7, 2)])
def test_disks_without_inodes_and_hard_links_are_still_recognised(tmp_path, monkeypatch, inode, links):
    assert FakeDisk(monkeypatch, tmp_path, {"abc": (inode, links)}, insensitive=True).probe() is False
    assert FakeDisk(monkeypatch, tmp_path, {"abc": (inode, links)}, insensitive=False).probe() is True
    twins = {"abc": (inode, links), "ABC": (inode, links)}  # 同一個檔案的兩個硬連結：真的有兩個名稱
    assert FakeDisk(monkeypatch, tmp_path, twins, insensitive=False).probe() is not False


@pytest.mark.parametrize("insensitive", [True, False])
def test_one_odd_result_does_not_outvote_the_others(tmp_path, monkeypatch, insensitive):
    """項目在實測當中被改名再改回來，只影響那一次的結果。"""
    names = {f"n{i}": (i + 1, 1) for i in range(20)}
    for call in range(1, 9):
        disk = FakeDisk(monkeypatch, tmp_path, names, insensitive)
        disk.gone = {call}
        assert disk.probe() is not insensitive


@pytest.mark.parametrize("answers, expected", [
    ({"1": True, "2": None}, None),  # 只有一個資料夾能判斷，不足以代表整個 target
    ({"1": True, "2": False, "3": False}, False),
    ({"1": True, "2": True}, True),
    ({"1": True, "2": False}, None),
])
def test_one_subfolder_does_not_decide_for_the_whole_target(tmp_path, make_atlas, monkeypatch, answers, expected):
    for name in answers:
        write_file(tmp_path / "root" / name / "1")
    monkeypatch.setattr(runner_mod, "probe_case_sensitive", lambda d: answers.get(os.path.basename(d)))
    atlas = make_atlas(tmp_path / "root")
    atlas.scan()
    with atlas.sf() as s:
        t = s.scalar(select(ScanTarget))
    assert (t.case_source == "detected") is (expected is not None)
    if expected is not None:
        assert t.case_sensitive is expected


# ---- 權限 -----------------------------------------------------------------------


@windows_only
def test_folder_whose_permissions_cannot_be_read_is_reported(tmp_path):
    """連權限都不讓人看的上層資料夾是別人控制的，不能當成沒有問題。"""
    from fileatlas.platform import service

    def icacls(path: Path, *args: str) -> None:
        subprocess.run([service.system_tool("icacls"), str(path), *args], check=True, capture_output=True)

    me = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    parent, app = tmp_path / "Tools", tmp_path / "Tools" / "app"
    app.mkdir(parents=True)
    icacls(app, "/inheritance:r", "/grant:r", f"{me}:(OI)(CI)F")
    icacls(parent, "/inheritance:r", "/grant:r", f"{me}:F")
    before = replaceable_by_others([app])
    assert before not in (app, parent)
    # OWNER RIGHTS（S-1-3-4）取代擁有者原本一定有的「讀取權限」
    icacls(parent, "/grant:r", f"{me}:(DE,S,RD,X,RA)", "*S-1-3-4:(DE,S,RD,X,RA)")
    try:
        assert replaceable_by_others([app]) == parent
        assert replaceable_by_others([tmp_path / "missing"]) == before  # 不存在的位置不算
    finally:  # pytest 之後清不掉讀不到權限的資料夾
        app.rmdir()
        parent.rmdir()


@posix_only
def test_new_database_is_private_from_the_moment_it_is_created(tmp_path):
    """migration 跑完才收緊的話，在那之前開啟檔案的帳號可以一直讀下去。"""
    path, modes = tmp_path / "atlas.db", []

    def look(*_args) -> None:
        modes.append([stat.S_IMODE(p.stat().st_mode) & 0o077 for p in tmp_path.glob("atlas.db*")])

    event.listen(Engine, "connect", look, insert=True)
    old = os.umask(0o022)
    try:
        upgrade(f"sqlite:///{path}", "0001")
        for p in tmp_path.glob("atlas.db*"):  # 舊版建立的檔案也要在連線之前收緊
            p.chmod(0o644)
        upgrade(f"sqlite:///{path}")
    finally:
        os.umask(old)
        event.remove(Engine, "connect", look)
    assert len(modes) >= 4 and all(m and not any(m) for m in modes)
