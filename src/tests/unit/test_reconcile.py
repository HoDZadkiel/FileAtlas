from dataclasses import replace

from fileatlas.platform.fs import FsEntry
from fileatlas.surveyor.reconcile import Known, Observed, diff_dir


def fs(name: str, kind: str = "file", size: int = 10, mtime: int = 100, **kw) -> FsEntry:
    base = dict(
        os_name=name, name=name, name_raw=None, name_encoding_ok=True, kind=kind, size=size, mtime_ns=mtime,
        ctime_ns=None, birthtime_ns=None, inode="1", device="1", uid=None, gid=None, owner=None,
        mode=0o100644, win_attrs=None, is_placeholder=False,
    )
    base.update(kw)
    return FsEntry(**base)


def known_of(f: FsEntry, id_: int = 1, sensitive: bool = False, recheck: bool = False) -> Known:
    return Known(
        id=id_, name=f.name, kind=f.kind, size=f.size, mtime_ns=f.mtime_ns, mode=f.mode, uid=f.uid, gid=f.gid,
        win_attrs=f.win_attrs, is_sensitive=sensitive, is_placeholder=f.is_placeholder, needs_recheck=recheck,
    )


def obs(f: FsEntry, sensitive: bool = False) -> Observed:
    return Observed(f, f.name, sensitive)


def only(diff, field):
    """斷言只有指定類別有東西，並回傳該類別。"""
    for name in ("added", "replaced", "modified", "meta_changed", "touched", "unchanged", "missing", "collisions"):
        if name != field:
            assert getattr(diff, name) == [], f"{name} 應為空"
    return getattr(diff, field)


def test_identical_file_is_unchanged():
    f = fs("a.txt")
    only(diff_dir([obs(f)], {"a.txt": known_of(f)}), "unchanged")


def test_size_or_mtime_change_is_modified():
    old = fs("a.txt")
    only(diff_dir([obs(replace(old, size=11))], {"a.txt": known_of(old)}), "modified")
    only(diff_dir([obs(replace(old, mtime_ns=200))], {"a.txt": known_of(old)}), "modified")


def test_previous_racy_file_is_rechecked_even_if_stat_is_same():
    f = fs("a.txt")
    only(diff_dir([obs(f)], {"a.txt": known_of(f, recheck=True)}), "modified")


def test_permission_change_is_metadata_only_no_rehash_needed():
    old = fs("a.txt")
    only(diff_dir([obs(replace(old, mode=0o100600))], {"a.txt": known_of(old)}), "meta_changed")


def test_sensitivity_rule_change_is_metadata_change():
    f = fs(".env")
    only(diff_dir([obs(f, sensitive=True)], {".env": known_of(f, sensitive=False)}), "meta_changed")


def test_windows_archive_bit_toggle_is_ignored():
    # 備份軟體會反覆切換 ARCHIVE 位元，不該每次都變成 metadata 變更
    old = fs("a.txt", win_attrs=0x20)
    only(diff_dir([obs(replace(old, win_attrs=0x0))], {"a.txt": known_of(old)}), "unchanged")


def test_directory_mtime_change_is_touched_not_modified():
    d = fs("sub", kind="dir", size=0)
    only(diff_dir([obs(replace(d, mtime_ns=999))], {"sub": known_of(d)}), "touched")


def test_kind_change_replaces_entry():
    old = fs("x", kind="file")
    only(diff_dir([obs(fs("x", kind="dir", size=0))], {"x": known_of(old)}), "replaced")


def test_new_and_missing():
    gone = fs("gone.txt")
    diff = diff_dir([obs(fs("new.txt"))], {"gone.txt": known_of(gone, id_=7)})
    assert [o.fs.name for o in diff.added] == ["new.txt"]
    assert [k.id for k in diff.missing] == [7]


def test_names_colliding_after_normalization_keep_first_and_report_rest():
    a = fs("café", os_name="café")
    b = fs("café", os_name="café")
    diff = diff_dir([obs(a), obs(b)], {})
    assert [o.fs.os_name for o in diff.added] == ["café"]
    assert [o.fs.os_name for o in diff.collisions] == ["café"]
