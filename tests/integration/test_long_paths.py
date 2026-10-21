"""POSIX 路徑超過 PATH_MAX（Linux 4096 位元組）時，仍能掃描並擷取特徵（逐層以目錄 fd 開啟）。"""

from __future__ import annotations

import os
import sys

import pytest

from fileatlas.platform import fs

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Windows 以 \\\\?\\ 前綴處理長路徑")

SEGMENT = "資料夾" * 20  # 180 位元組（UTF-8），低於單一名稱 255 位元組的上限


def _make_deep(root) -> tuple[str, int]:
    """以 mkdir(dir_fd=) 逐層建立，直到完整路徑超過 PATH_MAX；回傳最深資料夾的路徑與層數。"""
    limit = os.pathconf(root, "PC_PATH_MAX") if hasattr(os, "pathconf") else 4096
    fd = os.open(root, os.O_RDONLY)
    path, depth = str(root), 0
    try:
        while len(os.fsencode(path)) <= limit + 200:
            os.mkdir(SEGMENT, dir_fd=fd)
            child = os.open(SEGMENT, os.O_RDONLY, dir_fd=fd)
            os.close(fd)
            fd, path, depth = child, os.path.join(path, SEGMENT), depth + 1
        file_fd = os.open("深處.txt", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=fd)
        os.write(file_fd, "很深的內容".encode())
        os.close(file_fd)
    finally:
        os.close(fd)
    return path, depth


def test_list_and_open_beyond_path_max(tmp_path):
    deep, _ = _make_deep(tmp_path)
    with pytest.raises(OSError):
        os.scandir(deep)  # 一般呼叫確實失敗
    entries, errors = fs.list_dir(deep)
    assert [e.name for e in entries] == ["深處.txt"] and errors == []
    with fs.open_readonly(os.path.join(deep, "深處.txt")) as f:
        assert f.read().decode() == "很深的內容"


def test_scan_indexes_and_hashes_files_beyond_path_max(tmp_path, make_atlas):
    root = tmp_path / "root"
    root.mkdir()
    (root / "top.txt").write_text("top", encoding="utf-8")
    _, depth = _make_deep(root)
    atlas = make_atlas(root)
    run = atlas.scan()
    assert run.status == "succeeded" and run.errors == 0
    rel = "/".join([SEGMENT] * depth + ["深處.txt"])
    e = atlas.entry(rel)
    assert e is not None and e.hash_xx and e.size == len("很深的內容".encode())
