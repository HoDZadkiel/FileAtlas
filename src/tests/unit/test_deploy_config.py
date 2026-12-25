"""M10 部署共通基礎（D33、D34、D35）：profile、攜帶模式、內建排除、大小寫實測、網路檔案系統判斷。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from fileatlas import config as config_mod
from fileatlas.config import Settings, TargetConfig
from fileatlas.platform.fs import fstype_from_mountinfo, is_network_path, probe_case_sensitive
from fileatlas.store.db import UnsafeDatabaseLocation, create_db_engine
from fileatlas.surveyor.rules import Rules


def rules(case_sensitive: bool = True, **kw) -> Rules:
    return Rules(TargetConfig(name="t", root=Path("."), **kw), case_sensitive)


# ---- profile ------------------------------------------------------------


def test_nas_profile_lowers_extract_workers_unless_set_explicitly():
    assert Settings(profile="nas").extract_workers == 2
    assert Settings(profile="nas", extract_workers=6).extract_workers == 6
    assert Settings(profile="linux-docker").extract_workers == 4


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError):
        Settings(profile="synology")


def test_default_profile_follows_platform(monkeypatch):
    monkeypatch.setattr(config_mod, "portable_dir", lambda: None)
    expect = "macos" if sys.platform == "darwin" else None
    assert Settings().effective_profile == expect
    assert Settings(profile="nas").effective_profile == "nas"


def test_write_root_defaults_to_root():
    assert TargetConfig(name="t", root=Path("/a")).write_root == str(Path("/a"))
    assert TargetConfig(name="t", root=Path("/a"), exec_root=Path("/b")).write_root == str(Path("/b"))


# ---- 攜帶模式 -------------------------------------------------------------


def test_portable_mode_keeps_config_and_data_next_to_the_executable(tmp_path, monkeypatch):
    exe = tmp_path / "fileatlas.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert config_mod.portable_dir() is None  # 沒有標記檔：照 platformdirs

    (tmp_path / "portable").write_text("")
    assert config_mod.portable_dir() == tmp_path.resolve()
    assert config_mod.default_config_path() == tmp_path.resolve() / "fileatlas.yaml"
    assert config_mod.default_database_url().endswith((tmp_path.resolve() / "data" / "fileatlas.db").as_posix())
    assert Settings().effective_profile == "windows-portable"


def test_not_frozen_never_uses_portable_mode(tmp_path, monkeypatch):
    (tmp_path / "portable").write_text("")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python"))
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert config_mod.portable_dir() is None


# ---- 內建排除 -------------------------------------------------------------


@pytest.mark.parametrize("rel", [
    "#recycle", "share/#recycle", "@Recycle", ".recycle", "$RECYCLE.BIN",
    "#snapshot", "@Recently-Snapshot", ".snapshot", ".zfs",
    "photos/@eaDir", ".@__thumb", "docs/._report.docx", ".DS_Store", "a/Thumbs.db", "desktop.ini",
    "docs/~$report.docx",
])
def test_builtin_excludes_nas_and_os_artifacts(rel):
    # 資料夾被排除後不會展開，所以只需比對資料夾本身
    assert rules().evaluate(rel, "file").excluded


@pytest.mark.parametrize("rel", ["node_modules", "web/node_modules", ".git", "app/.venv", "app/venv", "a/__pycache__"])
def test_builtin_excludes_generated_development_folders(rel):
    # 一個專案就可能有上萬個，會淹沒使用者自己的檔案，也拖慢每次掃描
    assert rules().evaluate(rel, "dir").excluded
    assert not rules(builtin_exclude=False).evaluate(rel, "dir").excluded


def test_builtin_excludes_keep_ordinary_names():
    r = rules()
    for rel in ("recycle/a.txt", "snapshots/2024.png", "docs/report.docx", "thumbs/a.jpg",
                "build/plan.pdf", "dist/a.zip", ".gitignore", "venv-notes.txt", "git/readme.md"):
        assert not r.evaluate(rel, "file").excluded


def test_builtin_excludes_can_be_turned_off_and_user_excludes_still_apply():
    r = rules(builtin_exclude=False, exclude=["**/tmp"])
    assert not r.evaluate("#recycle", "dir").excluded
    assert r.evaluate("a/tmp", "dir").excluded


def test_case_flag_from_db_overrides_platform_guess():
    assert rules(case_sensitive=False).evaluate("A/THUMBS.DB", "file").excluded
    assert not rules(case_sensitive=True, builtin_exclude=False, exclude=["x.TXT"]).evaluate("x.txt", "file").excluded


# ---- 大小寫實測 -----------------------------------------------------------


def test_probe_case_matches_the_filesystem(tmp_path):
    (tmp_path / "Readme.txt").write_text("x")
    try:
        (tmp_path / "README.TXT").stat()
        expect = False
    except FileNotFoundError:
        expect = True
    assert probe_case_sensitive(str(tmp_path)) is expect


def test_probe_case_is_inconclusive_without_letters(tmp_path):
    (tmp_path / "123").write_text("x")
    (tmp_path / "_-").mkdir()
    assert probe_case_sensitive(str(tmp_path)) is None


# ---- 網路檔案系統 ---------------------------------------------------------

MOUNTINFO = """\
22 1 8:1 / / rw,relatime - ext4 /dev/sda1 rw
30 22 0:40 / /mnt/nas rw,relatime - cifs //nas/share rw,vers=3.1.1
31 30 0:41 / /mnt/nas/local rw - ext4 /dev/sdb1 rw
32 22 0:42 / /mnt/my\\040photos rw - nfs4 nas:/photos rw
"""


@pytest.mark.parametrize(("path", "fstype"), [
    ("/home/me/a.db", "ext4"),
    ("/mnt/nas", "cifs"),
    ("/mnt/nas/x/y.db", "cifs"),
    ("/mnt/nas/local/a.db", "ext4"),  # 取最長的掛載點
    ("/mnt/nasty/a.db", "ext4"),  # 前綴相同但不是同一個掛載點
    ("/mnt/my photos/a.db", "nfs4"),  # \040 = 空白
])
def test_fstype_from_mountinfo(path, fstype):
    assert fstype_from_mountinfo(path, MOUNTINFO) == fstype


def test_local_temp_dir_is_not_a_network_path(tmp_path):
    assert is_network_path(str(tmp_path / "not-yet" / "atlas.db")) is False


def test_sqlite_on_a_network_filesystem_is_refused(tmp_path, monkeypatch):
    import fileatlas.store.db as db_mod

    monkeypatch.setattr(db_mod, "is_network_path", lambda p: True)
    with pytest.raises(UnsafeDatabaseLocation):
        create_db_engine(f"sqlite:///{(tmp_path / 'atlas.db').as_posix()}")
    create_db_engine("sqlite:///:memory:").dispose()  # 記憶體 DB 不受影響


# ---- 只改大小寫的改名（macOS 的 normcase 不轉小寫，改以檔案系統實況判斷）------------------


def test_case_variant_follows_the_filesystem_not_the_platform(tmp_path):
    from fileatlas.executor.fsops import is_case_variant

    src = tmp_path / "keep.txt"
    src.write_text("x")
    insensitive = probe_case_sensitive(str(tmp_path)) is False
    assert is_case_variant(str(src), str(src))
    assert is_case_variant(str(src), str(tmp_path / "KEEP.txt")) is insensitive
    assert not is_case_variant(str(src), str(tmp_path / "other.txt"))


def test_case_variant_rejects_a_hard_link_on_a_case_sensitive_filesystem(tmp_path):
    import os

    from fileatlas.executor.fsops import is_case_variant

    src = tmp_path / "keep.txt"
    src.write_text("x")
    if probe_case_sensitive(str(tmp_path)) is not True:
        pytest.skip("只在區分大小寫的檔案系統上能建立只差大小寫的硬連結")
    os.link(src, tmp_path / "KEEP.txt")
    assert not is_case_variant(str(src), str(tmp_path / "KEEP.txt"))
