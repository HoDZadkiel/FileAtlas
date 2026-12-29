"""不覆寫的 rename：即使「檢查目的地」與 rename 之間有人建立了目的地，也不能覆寫。"""

from __future__ import annotations

import ctypes
import errno
import sys
from pathlib import Path

import pytest

from fileatlas.executor import fsops

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows 的 os.rename 本身就不覆寫")


@pytest.fixture
def race(monkeypatch):
    """模擬競態：跳過事前檢查，直接讓 rename 面對已存在的目的地。"""
    monkeypatch.setattr(fsops, "_ensure_absent", lambda path: None)


def _files(tmp_path):
    src, dst = tmp_path / "a.txt", tmp_path / "b.txt"
    src.write_text("new", encoding="utf-8")
    dst.write_text("keep", encoding="utf-8")
    return src, dst


def _dirs(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    (src / "x.txt").write_text("x", encoding="utf-8")
    dst.mkdir()  # 空資料夾：一般的 os.rename 在 POSIX 上會直接蓋掉它
    return src, dst


def test_move_refuses_existing_file(tmp_path):
    src, dst = _files(tmp_path)
    with pytest.raises(fsops.FsOpError, match="已存在"):
        fsops.move(str(src), str(dst), str(tmp_path))
    assert src.read_text(encoding="utf-8") == "new" and dst.read_text(encoding="utf-8") == "keep"


def test_race_on_file_does_not_overwrite(tmp_path, race):
    src, dst = _files(tmp_path)
    with pytest.raises(fsops.FsOpError, match="已存在"):
        fsops.move(str(src), str(dst), str(tmp_path))
    assert src.read_text(encoding="utf-8") == "new" and dst.read_text(encoding="utf-8") == "keep"


def test_race_on_empty_dir_does_not_replace_it(tmp_path, race):
    src, dst = _dirs(tmp_path)
    with pytest.raises(fsops.FsOpError, match="已存在"):
        fsops.move(str(src), str(dst), str(tmp_path))
    assert (src / "x.txt").exists() and list(dst.iterdir()) == []


def test_move_still_works(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("a", encoding="utf-8")
    fsops.move(str(src), str(tmp_path / "sub-less.txt"), str(tmp_path))
    assert not src.exists() and (tmp_path / "sub-less.txt").read_text(encoding="utf-8") == "a"
    d = tmp_path / "d"
    d.mkdir()
    fsops.move(str(d), str(tmp_path / "e"), str(tmp_path))
    assert (tmp_path / "e").is_dir() and not d.exists()


@posix_only
def test_native_call_is_available_on_this_platform():
    # CI 的 Linux（glibc ≥ 2.28）與 macOS 都應該有原生的不覆寫 rename
    assert fsops._native_noreplace() is not None


def _unsupported_native(*_):
    ctypes.set_errno(errno.EINVAL)  # 例如 SMB / NFS 不支援 RENAME_NOREPLACE
    return -1


@posix_only
@pytest.mark.parametrize("native", [None, lambda: _unsupported_native], ids=["no-native", "fs-unsupported"])
def test_fallback_for_files_uses_link_and_never_overwrites(tmp_path, monkeypatch, race, native):
    monkeypatch.setattr(fsops, "_native_noreplace", native or (lambda: None))
    src, dst = _files(tmp_path)
    with pytest.raises(fsops.FsOpError, match="已存在"):
        fsops.move(str(src), str(dst), str(tmp_path))
    assert dst.read_text(encoding="utf-8") == "keep" and src.exists()
    ok = tmp_path / "c.txt"
    fsops.move(str(src), str(ok), str(tmp_path))
    assert ok.read_text(encoding="utf-8") == "new" and not src.exists()
    assert ok.stat().st_nlink == 1  # link + unlink 後沒有多餘的硬連結


@posix_only
def test_fallback_for_dirs_checks_before_rename(tmp_path, monkeypatch):
    monkeypatch.setattr(fsops, "_native_noreplace", lambda: None)
    src, dst = _dirs(tmp_path)
    with pytest.raises(fsops.FsOpError, match="已存在"):
        fsops.move(str(src), str(dst), str(tmp_path))
    fsops.move(str(src), str(tmp_path / "other"), str(tmp_path))
    assert (tmp_path / "other" / "x.txt").exists()


@posix_only
def test_fallback_without_hardlink_support(tmp_path, monkeypatch, race):
    monkeypatch.setattr(fsops, "_native_noreplace", lambda: None)

    def no_link(*a, **kw):
        raise OSError(errno.EPERM, "不支援硬連結")

    monkeypatch.setattr(fsops.os, "link", no_link)
    src, dst = _files(tmp_path)
    with pytest.raises(fsops.FsOpError, match="已存在"):
        fsops.move(str(src), str(dst), str(tmp_path))
    fsops.move(str(src), str(tmp_path / "c.txt"), str(tmp_path))
    assert (tmp_path / "c.txt").read_text(encoding="utf-8") == "new"


@posix_only
def test_fallback_never_unlinks_a_file_saved_under_the_name_in_between(tmp_path, monkeypatch):
    """link 之後、unlink 之前有人用同一個名稱存了新檔：unlink 是真的刪除，不能刪掉它。"""
    monkeypatch.setattr(fsops, "_native_noreplace", lambda: None)
    src, dst = tmp_path / "a.txt", tmp_path / "b.txt"
    src.write_text("old", encoding="utf-8")
    real = fsops.os.link

    def then_replace(*a, **kw):
        real(*a, **kw)
        (tmp_path / "new").write_text("new", encoding="utf-8")
        (tmp_path / "new").rename(src)

    monkeypatch.setattr(fsops.os, "link", then_replace)
    with pytest.raises(fsops.FsOpError, match="換成別的檔案"):
        fsops.move(str(src), str(dst), str(tmp_path))
    assert src.read_text(encoding="utf-8") == "new" and dst.read_text(encoding="utf-8") == "old"


@pytest.mark.parametrize("restorable", [True, False])
def test_failed_case_change_puts_the_original_name_back(tmp_path, monkeypatch, restorable):
    """兩段式改名的第二步被防毒或同步程式擋下：檔案不能留在暫存名稱；改不回來時要說出檔案現在叫什麼。"""
    src, dst = str(tmp_path / "Report.txt"), str(tmp_path / "report.txt")
    Path(src).write_text("a", encoding="utf-8")
    monkeypatch.setattr(fsops, "is_case_variant", lambda *_: True)  # 區分大小寫的檔案系統上也能測
    real = fsops.rename_noreplace

    def locked(a, b):
        if b.path == dst or (b.path == src and not restorable):
            raise PermissionError(13, "locked", b.path)
        real(a, b)

    monkeypatch.setattr(fsops, "rename_noreplace", locked)
    if restorable:
        with pytest.raises(PermissionError):
            fsops.move(src, dst, str(tmp_path))
        assert [p.name for p in tmp_path.iterdir()] == ["Report.txt"]
    else:
        with pytest.raises(fsops.FsOpError, match=r"report\.txt\.fa-tmp"):
            fsops.move(src, dst, str(tmp_path))
