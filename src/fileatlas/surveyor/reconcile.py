"""單一目錄的增量比對（純邏輯，不碰檔案系統與 DB）。

以「名稱」比對磁碟上的子項與 DB 中同一目錄的子項：
- 只在磁碟上            → added
- kind 改變             → replaced（舊的整棵刪除、新的新增）
- 檔案 size / mtime 不同，或上次被標 needs_recheck → modified
- 只有權限 / 擁有者 / 屬性 / 敏感 / 佔位旗標改變 → meta_changed
- 資料夾只有 mtime 改變 → touched（子項增減造成，不記歷史）
- 完全相同               → unchanged
- 只在 DB               → missing（刪除候選，交給安全閥判斷）
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from fileatlas.platform.fs import FsEntry

# 比對 Windows 屬性時忽略的位元：ARCHIVE、PINNED、UNPINNED 與佔位相關（佔位另以 is_placeholder 比對）
IGNORED_WIN_ATTRS = 0x20 | 0x80000 | 0x100000 | 0x00400000 | 0x00040000 | 0x00001000


@dataclass(frozen=True, slots=True)
class Known:
    """DB 中某子項的快照。"""

    id: int
    name: str
    kind: str
    size: int
    mtime_ns: int
    mode: int | None
    uid: int | None
    gid: int | None
    win_attrs: int | None
    is_sensitive: bool
    is_placeholder: bool
    needs_recheck: bool
    name_raw: bytes | None = None  # 磁碟上的原始名稱（與 name 不同時才有值）


@dataclass(frozen=True, slots=True)
class Observed:
    """磁碟上的子項，已套用規則。"""

    fs: FsEntry
    rel_path: str
    sensitive: bool


@dataclass(slots=True)
class DirDiff:
    added: list[Observed] = field(default_factory=list)
    replaced: list[tuple[Known, Observed]] = field(default_factory=list)
    modified: list[tuple[Known, Observed]] = field(default_factory=list)
    meta_changed: list[tuple[Known, Observed]] = field(default_factory=list)
    touched: list[tuple[Known, Observed]] = field(default_factory=list)
    unchanged: list[tuple[Known, Observed]] = field(default_factory=list)
    missing: list[Known] = field(default_factory=list)
    collisions: list[Observed] = field(default_factory=list)


def _win_attrs(v: int | None) -> int | None:
    return None if v is None else v & ~IGNORED_WIN_ATTRS


def _meta_differs(k: Known, o: Observed) -> bool:
    f = o.fs
    return (
        k.mode != f.mode
        or k.uid != f.uid
        or k.gid != f.gid
        or _win_attrs(k.win_attrs) != _win_attrs(f.win_attrs)
        or k.is_sensitive != o.sensitive
        or k.is_placeholder != f.is_placeholder
    )


def _pick(same_name: list[Observed], known: Known | None) -> Observed:
    """多個原始名稱正規化成同一個 NFC 名稱時選哪一個：索引中原本的那個優先，否則後來建立的項目會頂替它的紀錄；
    新的則選本來就是 NFC 的，再依原始名稱排序。不看列舉順序，每次掃描的結果才會一樣。"""
    if known is not None:
        for o in same_name:
            if o.fs.name_raw == known.name_raw:
                return o
    return min(same_name, key=lambda o: (o.fs.name_raw is not None, o.fs.name_raw or b""))


def diff_dir(observed: Iterable[Observed], known: Mapping[str, Known]) -> DirDiff:
    diff = DirDiff()
    seen: dict[str, list[Observed]] = {}
    for o in observed:
        seen.setdefault(o.fs.name, []).append(o)
    for name, same_name in seen.items():
        k = known.get(name)
        o = same_name[0]
        if len(same_name) > 1:
            o = _pick(same_name, k)
            diff.collisions += [x for x in same_name if x is not o]
        if k is None:
            diff.added.append(o)
        elif k.kind != o.fs.kind:
            diff.replaced.append((k, o))
        elif o.fs.kind != "dir" and (k.size != o.fs.size or k.mtime_ns != o.fs.mtime_ns or k.needs_recheck):
            diff.modified.append((k, o))
        elif _meta_differs(k, o):
            diff.meta_changed.append((k, o))
        elif k.mtime_ns != o.fs.mtime_ns:
            diff.touched.append((k, o))
        else:
            diff.unchanged.append((k, o))
    diff.missing = [k for name, k in known.items() if name not in seen]
    return diff
