"""操作期間路徑上的資料夾或項目被換掉時，Executor 只能動到確認過的那一個，否則就停下來。

共享資料夾裡的其他人隨時可以改名、把空資料夾變成連結；FileAtlas 自己的檔案也可能有好幾種寫法。
"""

from __future__ import annotations

import os
import stat
import struct
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from fileatlas.executor import fsops, paths
from fileatlas.executor.paths import own_files, own_path_conflict, walk
from fileatlas.platform.fs import probe_case_sensitive, to_os_path
from tests.conftest import link_dir, write_file
from tests.integration.test_executor import ws  # noqa: F401 — ws 是 fixture
from tests.integration.test_security_exec import error_of

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows 專有")
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 的擁有者與權限")


def become_junction(folder: Path, target: Path) -> None:
    """把既有的空資料夾原地變成 junction：不必改名或刪除，所以有人開著它也擋不住。"""
    import ctypes
    from ctypes import wintypes

    from fileatlas.platform.fs import _kernel32

    sub, shown = f"\\??\\{target}".encode("utf-16-le"), str(target).encode("utf-16-le")
    data = struct.pack("<4H", 0, len(sub), len(sub) + 2, len(shown)) + sub + b"\0\0" + shown + b"\0\0"
    data = struct.pack("<IHH", 0xA0000003, len(data), 0) + data
    k32 = _kernel32()
    handle = k32.CreateFileW(str(folder), 0x100, 0x7, None, 3, 0x02200000, None)
    try:
        assert k32.DeviceIoControl(wintypes.HANDLE(handle), 0x900A4, data, len(data), None, 0,
                                   ctypes.byref(wintypes.DWORD()), None)
    finally:
        k32.CloseHandle(handle)
    assert os.path.isjunction(folder)


def after_parent_is_checked(monkeypatch, path: Path, action) -> None:
    """path 的上層資料夾確認完、還開著的時候執行 action。"""
    real = fsops._open_parent

    @contextmanager
    def fake(p, *args, **kwargs):
        with real(p, *args, **kwargs) as at:
            if p == str(path):
                action()
            yield at

    monkeypatch.setattr(fsops, "_open_parent", fake)


@pytest.fixture
def outside(tmp_path):
    """不在被管理的目錄底下；測試結束時內容必須完全沒變。"""
    d = tmp_path / "outside"
    write_file(d / "f.txt", "keep")
    write_file(d / "sub" / "g.txt", "keep")
    yield d
    assert sorted(p.relative_to(d).as_posix() for p in d.rglob("*")) == ["f.txt", "sub", "sub/g.txt"]


@pytest.fixture
def root(tmp_path):
    d = tmp_path / "root"
    d.mkdir()
    return d


# ---- 上層資料夾在操作期間變成連結（Windows）----------------------------------------


@windows_only
@pytest.mark.parametrize("op", ["move", "make_dir"])
def test_nothing_is_created_through_a_destination_that_became_a_junction(root, outside, monkeypatch, op):
    src = write_file(root / "a.txt", "a")
    (root / "dst").mkdir()
    dst = root / "dst" / "new"
    after_parent_is_checked(monkeypatch, dst, lambda: become_junction(root / "dst", outside))
    with pytest.raises(fsops.FsOpError, match="連結"):
        if op == "move":
            fsops.move(str(src), str(dst), str(root))
        else:
            fsops.make_dir(str(dst), str(root))
    assert src.read_text() == "a"


@windows_only
def test_quarantine_levels_are_not_created_through_a_junction(root, outside, monkeypatch):
    """每一層都是剛建立的空資料夾，下一層要建在它裡面，不是它之後指向的地方。"""
    real = fsops._hold

    def then_swap(at, *args):
        fd = real(at, *args)
        if at.path == str(root / "q"):
            monkeypatch.setattr(fsops, "_refuse_link_fd", lambda *a: monkeypatch.setattr(fsops, "_refuse_link_fd", check))
            become_junction(root / "q", outside)
        return fd

    check = fsops._refuse_link_fd
    monkeypatch.setattr(fsops, "_hold", then_swap)
    with pytest.raises(fsops.FsOpError, match="連結"):
        fsops.make_parents(str(root / "q" / "1" / "x"), str(root))


@windows_only
def test_purge_does_not_delete_a_file_of_the_same_name_elsewhere(root, outside, monkeypatch):
    f = write_file(root / "q" / "1" / "f.txt", "removed")

    def swap():
        f.rename(root / "taken.txt")
        become_junction(f.parent, outside)

    after_parent_is_checked(monkeypatch, f, swap)
    with pytest.raises(fsops.FsOpError, match="連結"):
        fsops.purge_path(str(f), str(root / "q"), str(root))


@windows_only
@pytest.mark.parametrize("how", ["replaced", "in place"])
def test_purging_a_folder_never_enters_a_subfolder_that_became_a_junction(root, outside, monkeypatch, how):
    folder = root / "q" / "1" / "d"
    write_file(folder / "a" / "1.txt")
    write_file(folder / "z" / "f.txt")
    real, done = fsops._nt_dispose, []

    def swap_first(fd, path):
        if not done:  # 正在刪除 a 底下的檔案時，換掉還沒輪到的 z
            done.append(True)
            (folder / "z").rename(root / "away")
            if how == "replaced":
                link_dir(folder / "z", outside)
            else:
                (folder / "z").mkdir()
                become_junction(folder / "z", outside)
        real(fd, path)

    monkeypatch.setattr(fsops, "_nt_dispose", swap_first)
    fsops.purge_path(str(folder), str(root / "q"), str(root))
    assert done and not folder.exists() and (root / "away" / "f.txt").exists()  # 連結本身可以刪


@windows_only
def test_purge_of_folders_keeps_working_for_awkward_content(root):
    """自己走訪之後，長路徑、唯讀、結尾有空白的名稱、空資料夾與大量檔案都要和以前一樣刪得掉。"""
    folder = root / "q" / "1" / "d"
    deep = to_os_path(str(folder / ("x" * 120) / ("y" * 120)))
    os.makedirs(deep)
    assert len(deep) > 260
    for name in ("trailing. ", "中文 🎉.txt", *(f"{'n' * 80}{i}" for i in range(700))):
        with open(os.path.join(deep, name), "w") as f:
            f.write("x")
    os.chmod(os.path.join(deep, "中文 🎉.txt"), stat.S_IREAD)
    (folder / "empty").mkdir()
    os.chmod(folder / "empty", stat.S_IREAD)
    fsops.purge_path(to_os_path(str(folder)), to_os_path(str(root / "q")), to_os_path(str(root)))
    assert os.listdir(root / "q" / "1") == []


@windows_only
def test_names_that_mean_something_else_to_windows_are_refused(root):
    src = write_file(root / "a.txt", "a")
    with pytest.raises((fsops.FsOpError, OSError)):
        fsops.move(str(src), str(root / "b.txt:stream"), str(root))
    assert src.read_text() == "a" and os.listdir(root) == ["a.txt"]


@windows_only
def test_rename_falls_back_to_the_full_path_when_the_driver_cannot_use_a_handle(root, monkeypatch):
    src = write_file(root / "a.txt", "a")
    (root / "d").mkdir()
    real = fsops._nt_set_name
    monkeypatch.setattr(fsops, "_nt_set_name",
                        lambda fd, dir_fd, name: 0xC00000BB if dir_fd is not None else real(fd, dir_fd, name))
    fsops.move(str(src), str(root / "d" / "b.txt"), str(root), os.lstat(src))
    assert (root / "d" / "b.txt").read_text() == "a" and not src.exists()


@windows_only
def test_a_server_that_follows_the_junction_is_noticed(root, outside, monkeypatch):
    """網路共享由伺服器解析路徑，相對於 handle 的改名仍可能跟隨連結：事後發現就搬回來。"""
    src = write_file(root / "a.txt", "a")
    (root / "d").mkdir()
    dst = root / "d" / "b.txt"
    real = fsops._nt_set_name
    followed = []

    def server(fd, dir_fd, name):
        if not followed and name.endswith("b.txt".encode("utf-16-le")):
            followed.append(True)
            become_junction(root / "d", outside)
            return real(fd, None, fsops._nt_full_name(fsops._At(str(outside / "b.txt"), None)))
        return real(fd, dir_fd, name)

    monkeypatch.setattr(fsops, "_nt_set_name", server)
    with pytest.raises(fsops.FsOpError, match="連結"):
        fsops.move(str(src), str(dst), str(root))
    assert followed and src.read_text() == "a"


# ---- 搬移後再確認目的地 --------------------------------------------------------------


@pytest.mark.parametrize("kind", ["file", "dir"])
def test_item_that_took_the_name_before_the_rename_is_put_back(root, monkeypatch, kind):
    """確認來源之後、改名之前，同一個名稱可能已經屬於別的項目：不能把它留在核准的目的地。"""
    src, other = root / "in" / "report", root / "in" / "other"
    for p, text in ((src, "good"), (other, "evil")):
        write_file(p, text) if kind == "file" else write_file(p / "x.txt", text)
    if kind == "file":
        os.utime(other, ns=(src.stat().st_atime_ns, src.stat().st_mtime_ns))  # 大小與修改時間都看不出差別
    (root / "out").mkdir()
    expect = os.lstat(src)
    real, done = fsops.rename_noreplace, []

    def swap(s, d):
        if not done:
            done.append(True)
            src.rename(root / "in" / "good")
            other.rename(src)
        real(s, d)

    monkeypatch.setattr(fsops, "rename_noreplace", swap)
    with pytest.raises(fsops.FsOpError, match="更換"):
        fsops.move(str(src), str(root / "out" / "report"), str(root), expect)
    assert os.listdir(root / "out") == []
    assert (src if kind == "file" else src / "x.txt").read_text() == "evil"


def test_it_says_where_the_wrong_item_is_when_it_cannot_be_put_back(root, monkeypatch):
    src, other = write_file(root / "in" / "a.txt", "good"), write_file(root / "in" / "b.txt", "evil")
    (root / "out").mkdir()
    dst, expect = root / "out" / "a.txt", os.lstat(src)
    real, done = fsops.rename_noreplace, []

    def swap(s, d):
        if done:
            return real(s, d)
        done.append(True)
        src.rename(root / "in" / "good")
        other.rename(src)
        real(s, d)
        (root / "in" / "good").rename(src)  # 原本的名稱又有人用了

    monkeypatch.setattr(fsops, "rename_noreplace", swap)
    with pytest.raises(fsops.FsOpError, match="無法搬回原位") as e:
        fsops.move(str(src), str(dst), str(root), expect)
    assert str(dst) in str(e.value) and src.read_text() == "good" and dst.read_text() == "evil"


@pytest.mark.parametrize("name", ["b.txt", "A.txt"])
def test_checked_moves_still_work(root, name):
    src = write_file(root / "a.txt", "a")
    fsops.move(str(src), str(root / name), str(root), os.lstat(src))
    assert os.listdir(root) == [name]


def test_links_are_moved_as_links(root, outside):
    link_dir(root / "j", outside)
    (root / "d").mkdir()
    fsops.move(str(root / "j"), str(root / "d" / "j"), str(root), os.lstat(root / "j"))
    assert fsops.is_link(str(root / "d" / "j")) and (root / "d" / "j" / "f.txt").exists()


@windows_only
def test_empty_folder_that_became_a_junction_is_not_the_same_item(root, outside):
    """原地變成 junction 之後，類型與檔案編號都沒有變。"""
    e = root / "q" / "e"
    e.mkdir(parents=True)
    expect = os.lstat(e)
    become_junction(e, outside)
    with pytest.raises(fsops.FsOpError, match="更換"):
        fsops.move(str(e), str(root / "e2"), str(root), expect)
    with pytest.raises(fsops.FsOpError, match="更換"):
        fsops.purge_path(str(e), str(root / "q"), str(root), expect)
    assert os.path.isjunction(e)


def test_purge_refuses_an_item_other_than_the_one_that_was_checked(root):
    f = write_file(root / "q" / "1" / "f.txt", "checked")
    expect = os.lstat(f)
    f.rename(root / "taken")
    write_file(f, "another")
    with pytest.raises(fsops.FsOpError, match="更換"):
        fsops.purge_path(str(f), str(root / "q"), str(root), expect)
    assert f.exists()
    fsops.purge_path(str(f), str(root / "q"), str(root), os.lstat(f))
    assert not f.exists()


# ---- 隔離區的擁有者與權限（POSIX）---------------------------------------------------


@posix_only
def test_existing_quarantine_folders_are_made_private(ws):  # noqa: F811
    """別人看得到的隔離區會洩漏原本靠上層資料夾權限保護的檔案；是自己的資料夾就收回權限。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    q = root / ".fileatlasdelete"
    (q / str(pid) / "inbox").mkdir(parents=True)
    for d in (q, q / str(pid), q / str(pid) / "inbox"):
        d.chmod(0o777)
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
    for d in (q, q / str(pid), q / str(pid) / "inbox"):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700


@posix_only
@pytest.mark.parametrize("mapped", [False, True])
def test_quarantine_that_belongs_to_someone_else(ws, monkeypatch, mapped):  # noqa: F811
    """別人先建好的資料夾不能用。但 NAS 掛載把所有檔案都回報成同一個擁有者時，那不代表是別人的。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    (root / ".fileatlasdelete").mkdir(mode=0o755)
    me = os.geteuid()
    monkeypatch.setattr(fsops.os, "geteuid", lambda: me + 1)
    if not mapped:
        monkeypatch.setattr(fsops, "_new_file_owner", lambda fd: me + 1)
    if mapped:
        assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
        assert not (root / "inbox" / "a.txt").exists()
    else:
        assert ex.execute(pid) == "failed" and "擁有者" in error_of(atlas, pid)
        assert (root / "inbox" / "a.txt").exists()
    assert not [p for p in root.rglob(".fa-*")]


@posix_only
def test_quarantine_owned_by_another_account_is_refused_for_real(ws):  # noqa: F811
    if os.geteuid() != 0:
        pytest.skip("只有 root 能建立屬於別人的資料夾")
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    (root / ".fileatlasdelete").mkdir()
    os.chown(root / ".fileatlasdelete", 12345, 12345)
    assert ex.execute(pid) == "failed" and "擁有者" in error_of(atlas, pid)
    assert (root / "inbox" / "a.txt").exists()


@posix_only
def test_file_systems_without_permissions_can_still_remove(ws, monkeypatch):  # noqa: F811
    """多數 NAS 掛載回報固定的權限，也改不了：不能因此無法移除檔案。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    (root / ".fileatlasdelete").mkdir()
    (root / ".fileatlasdelete").chmod(0o755)

    def unsupported(*a, **kw):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(fsops.os, "chmod", unsupported)
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)


@posix_only
def test_folders_above_the_quarantine_are_left_alone(root):
    """quarantine_dir 可以放在使用者自己的資料夾底下，那些資料夾的權限不歸 FileAtlas 管。"""
    (root / "shared").mkdir()
    (root / "shared").chmod(0o775)
    q = root / "shared" / ".trash"
    fsops.make_quarantine_root(str(q), str(root))
    fsops.make_parents(str(q / "1" / "x"), str(root), str(q))
    assert stat.S_IMODE((root / "shared").stat().st_mode) == 0o775
    assert stat.S_IMODE((q / "1").stat().st_mode) == 0o700


# ---- 走訪資料夾 ----------------------------------------------------------------------


@windows_only
def test_walk_classifies_links_without_opening_what_they_point_to(tmp_path):
    """symlink 可以指向別台主機的網路共享，打開它就等於向那台主機登入。"""
    write_file(tmp_path / "top" / "f.txt")
    (tmp_path / "gone").mkdir()
    link_dir(tmp_path / "top" / "link", tmp_path / "gone")  # junction 不需要特殊權限，分類的方式和 symlink 相同
    (tmp_path / "gone").rmdir()  # 若打開目標來判斷，會因為不存在而當成檔案
    assert list(walk(str(tmp_path / "top"))) == [(str(tmp_path / "top"), ["link"], ["f.txt"])]


def test_walk_keeps_the_order_and_pruning_of_os_walk(tmp_path):
    for rel in ("a/1/x.txt", "a/2/y.txt", "b/z.txt", "skip/n.txt", "t.txt"):
        write_file(tmp_path / "top" / rel)
    link_dir(tmp_path / "top" / "loop", tmp_path / "top")
    top = str(tmp_path / "top")
    assert [d for d, _, _ in walk(top)] == [d for d, _, _ in os.walk(top) if "loop" not in d]
    seen = []
    for d, dirs, _files in walk(top):
        seen.append(os.path.relpath(d, top).replace(os.sep, "/"))
        dirs[:] = sorted(n for n in dirs if n != "skip")
    assert seen == [".", "a", "a/1", "a/2", "b"]
    errors = []
    assert list(walk(str(tmp_path / "gone"), onerror=errors.append)) == [] and len(errors) == 1


# ---- FileAtlas 自己的檔案 ------------------------------------------------------------


@pytest.fixture
def own(tmp_path, monkeypatch):
    for name in ("data", "conf"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(paths, "data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(paths, "config_dir", lambda: tmp_path / "conf")
    return lambda yaml=None: own_files(f"sqlite:///{(tmp_path / 'db' / 'atlas.db').as_posix()}", yaml)


def test_every_file_sqlite_reads_next_to_the_database_is_protected(tmp_path, own):
    write_file(tmp_path / "db" / "atlas.db")
    for suffix in ("", "-wal", "-shm", "-journal"):
        assert own_path_conflict(str(tmp_path / "db" / f"atlas.db{suffix}"), own())
    assert not own_path_conflict(str(tmp_path / "db" / "notes.txt"), own())


def test_another_name_of_the_same_file_is_recognised(tmp_path, own):
    """比較的是磁碟上的同一個檔案，不是文字：同一個位置可以有好幾種寫法。"""
    yaml = write_file(tmp_path / "cfg" / "fileatlas.yaml")
    os.link(yaml, tmp_path / "alias.yaml")
    assert own_path_conflict(str(tmp_path / "alias.yaml"), own(yaml))
    write_file(tmp_path / "copy.yaml")
    assert not own_path_conflict(str(tmp_path / "copy.yaml"), own(yaml))


def test_case_does_not_matter_where_the_file_system_ignores_it(tmp_path, own, monkeypatch):
    """macOS 的 normcase 不轉小寫，但磁碟預設不分大小寫；還不存在的檔案沒有 inode 可以比。"""
    if probe_case_sensitive(str(tmp_path)) is not False:
        pytest.skip("只在不分大小寫的檔案系統上")
    write_file(tmp_path / "db" / "atlas.db")
    protected = own()
    monkeypatch.setattr(paths, "_position", lambda p: p)
    for rel in ("CONF", "Conf/fileatlas.yaml", "DB/Atlas.DB", "DB", "DB/ATLAS.db-journal"):
        assert own_path_conflict(str(tmp_path / rel), protected), rel
    assert not own_path_conflict(str(tmp_path / "DB" / "other"), protected)


def test_program_files_are_protected_for_every_kind_of_installation(tmp_path, own, monkeypatch):
    """以 uv tool、pipx 安裝時，放進套件資料夾的檔案會在下次啟動時執行。"""
    venv = tmp_path / "tools" / "fileatlas"
    site_packages = venv / "Lib" / "site-packages"
    site_packages.mkdir(parents=True)
    monkeypatch.setattr(paths.sys, "prefix", str(venv))
    monkeypatch.setattr(paths.site, "getsitepackages", lambda: [str(site_packages)])
    protected = own()
    for p in (site_packages / "x.pth", venv / "pyvenv.cfg", venv, tmp_path / "tools",
              Path(paths.__file__), Path(os.__file__).parent / "sitecustomize.py"):
        assert own_path_conflict(str(p), protected), p
    assert not own_path_conflict(str(tmp_path / "tools" / "other"), protected)


def test_link_on_the_way_to_own_files_cannot_be_moved(tmp_path, own, monkeypatch):
    """設定資料夾常是連結（例如用 dotfiles 管理）：搬走連結，FileAtlas 就找不到設定了。"""
    link_dir(tmp_path / "dotconf", tmp_path / "conf")
    monkeypatch.setattr(paths, "config_dir", lambda: tmp_path / "dotconf" / "fileatlas")
    protected = own()
    link_dir(tmp_path / "shortcut", tmp_path / "conf")  # 不在路徑途中，但指向自己的資料夾
    for rel in ("dotconf", "dotconf/fileatlas", "conf/fileatlas", "shortcut"):
        assert own_path_conflict(str(tmp_path / rel), protected), rel
    assert not own_path_conflict(str(tmp_path / "elsewhere"), protected)


@windows_only
def test_own_file_check_does_not_open_what_a_link_points_to(tmp_path, own, monkeypatch):
    (tmp_path / "elsewhere").mkdir()
    link_dir(tmp_path / "j", tmp_path / "elsewhere")
    protected, real, asked = own(), os.path.realpath, []
    monkeypatch.setattr(paths.os.path, "realpath", lambda p, **kw: asked.append(p) or real(p, **kw))
    own_path_conflict(str(tmp_path / "j"), protected)
    assert asked and not [p for p in asked if str(p).endswith("j")]
