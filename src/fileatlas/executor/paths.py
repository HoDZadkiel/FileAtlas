"""rel_path → 磁碟上的真實路徑（還原 NFD 等原始名稱），以及「不得逃出根目錄」的檢查。"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import site
import stat
import sys
import unicodedata
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

from fileatlas.config import Settings, config_dir, data_dir
from fileatlas.executor.fsops import is_link
from fileatlas.platform.fs import IS_WINDOWS, open_readonly, to_os_path
from fileatlas.platform.names import restore_name
from fileatlas.store.models import Entry
from fileatlas.surveyor.rules import Rules


def components(s: Session, target_id: int, rel: str) -> list[str]:
    """rel_path 的每一段換成磁碟上的真實名稱；不在索引中的段落（本 Plan 新建）照字面使用。"""
    parts = rel.split("/") if rel else []
    prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
    real = {
        r.rel_path: restore_name(r.name, r.name_raw)
        for r in s.execute(select(Entry.rel_path, Entry.name, Entry.name_raw)
                           .where(Entry.target_id == target_id, Entry.rel_path.in_(prefixes)))
    }
    return [real.get(p, parts[i]) for i, p in enumerate(prefixes)]


def absolute(root: str, parts: list[str], long_prefix: bool = False) -> str:
    """組出絕對路徑。Windows 上 long_prefix=True（或超過 240 字元）時加 \\\\?\\ 前綴。"""
    path = os.path.join(root, *parts)
    return to_os_path(path) if IS_WINDOWS and (long_prefix or len(path) > 240) else path


def real_path(s: Session, target_id: int, root: str, rel: str) -> str:
    return absolute(root, components(s, target_id, rel), long_prefix=True)


def _plain(path: str) -> str:
    """去掉 Windows 長路徑前綴，讓 \\\\?\\C:\\x 與 C:\\x 能互相比較。"""
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


def _top_level(root: str) -> dict[str, tuple]:
    out = {}
    with os.scandir(to_os_path(root)) as it:
        for de in it:
            st = de.stat(follow_symlinks=False)
            out[de.name] = ("dir",) if de.is_dir(follow_symlinks=False) else ("other", st.st_size, st.st_mtime_ns)
    return out


def mount_mismatch(root: str, exec_root: str) -> str | None:
    """確認 root（唯讀掛載）與 exec_root（可寫掛載）指向同一份資料（D33）：比對根目錄的子項名稱、
    類型，檔案再比對大小與修改時間。一致時回傳 None，否則回傳原因。只讀不寫。"""
    try:
        a, b = _top_level(root), _top_level(exec_root)
    except OSError as exc:
        return f"無法列舉根目錄：{exc}"
    if not a and not b:
        return "根目錄為空，無法確認 root 與 exec_root 指向同一份資料"
    if a != b:
        diff = sorted(set(a) ^ set(b)) or sorted(k for k in a if a[k] != b[k])
        return f"root 與 exec_root 的內容不一致（例如：{', '.join(diff[:3])}），請確認兩個掛載指向同一個共享資料夾"
    return None


def item_mismatch(a: str, b: str, compare_inode: bool) -> str | None:
    """同一個項目在 root（a）與 exec_root（b）的狀態是否一致（D33、M12）：存在與否、類型；
    檔案再比大小與修改時間；兩邊都取得到 inode 且 compare_inode 時再比 inode。只讀不寫。"""
    try:
        sa = os.stat(a, follow_symlinks=False)
    except FileNotFoundError:
        sa = None
    try:
        sb = os.stat(b, follow_symlinks=False)
    except FileNotFoundError:
        sb = None
    if sa is None or sb is None:
        return None if sa is sb else "只在其中一個掛載中存在"
    if stat.S_IFMT(sa.st_mode) != stat.S_IFMT(sb.st_mode):
        return "類型不同"
    if stat.S_ISREG(sa.st_mode) and (sa.st_size, sa.st_mtime_ns) != (sb.st_size, sb.st_mtime_ns):
        return "大小或修改時間不同"
    if compare_inode and sa.st_ino and sb.st_ino and sa.st_ino != sb.st_ino:
        return "inode 不同"
    return None


# 作業系統或 NAS 在使用者只是打開資料夾時就會自己產生的項目：比對內容時略過
_OS_JUNK = ("thumbs.db", "desktop.ini", ".ds_store", "._*", "@eadir")


def is_os_junk(name: str) -> bool:
    return any(fnmatch.fnmatchcase(name.lower(), p) for p in _OS_JUNK)


def walk(top: str, onerror: Callable[[OSError], None] | None = None) -> Iterator[tuple[str, list[str], list[str]]]:
    """同 os.walk，但不走進 junction（os.walk 只略過 symlink）：否則會走到資料夾以外，指回上層時還會走不完。
    junction 與指向資料夾的 symlink 仍列在 dirnames 中；呼叫端可以再從 dirnames 移除不想走進的資料夾。
    Windows 上只看項目自己的屬性來分類：os.walk 會打開 symlink 指向的位置，指向網路共享時就會對那台主機登入。"""
    pending = [top]
    while pending:
        dirpath = pending.pop()
        dirnames: list[str] = []
        filenames: list[str] = []
        try:
            if dirpath != top and is_link(dirpath):
                continue
            with os.scandir(dirpath) as it:
                for de in it:
                    (dirnames if _is_dir(de) else filenames).append(de.name)
        except OSError as exc:
            if onerror is not None:
                onerror(exc)
            continue
        yield dirpath, dirnames, filenames
        pending += [os.path.join(dirpath, n) for n in reversed(dirnames)]


def _is_dir(de: os.DirEntry[str]) -> bool:
    if sys.platform == "win32":
        return bool(de.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_DIRECTORY)
    try:
        return de.is_dir()
    except OSError:
        return False  # 同 os.walk：連結的目標讀不到時當成檔案


def sensitive_on_disk(rules: Rules, rel: str, path: str) -> str | None:
    """資料夾底下第一個敏感檔（只看名稱）：上次掃描之後才出現的也要擋下。排除規則內的項目與掃描時一樣略過。
    有讀不到的資料夾時引發 OSError：無法確認裡面沒有敏感檔，呼叫端要拒絕操作。"""
    def fail(exc: OSError) -> None:
        raise exc

    for dirpath, dirnames, filenames in walk(path, onerror=fail):
        base = rel + dirpath[len(path):].replace(os.sep, "/")  # 不用 relpath：Windows 上會去掉名稱結尾的空白與句點
        for name in filenames:
            child = unicodedata.normalize("NFC", f"{base}/{name}")
            if rules.evaluate(child, "file").sensitive:
                return child
        below = []
        for name in dirnames:  # 名稱符合敏感規則的資料夾與連結，掃描時同樣會標為敏感
            child = unicodedata.normalize("NFC", f"{base}/{name}")
            verdict = rules.evaluate(child, "dir")
            if verdict.sensitive:
                return child
            if not verdict.excluded:
                below.append(name)
        dirnames[:] = below
    return None


class FolderItem(NamedTuple):
    """資料夾底下的一個項目。"""

    rel: str  # 相對於資料夾，以 / 分隔，磁碟上的原始名稱
    full: str
    st: os.stat_result
    junk: bool  # 系統自動產生的項目（_OS_JUNK），或在這種資料夾底下

    def row(self) -> list:
        detail = () if stat.S_ISDIR(self.st.st_mode) else (self.st.st_size, self.st.st_mtime_ns)
        return [self.rel, stat.S_IFMT(self.st.st_mode), *detail]


def folder_items(path: str) -> list[FolderItem]:
    """資料夾底下的所有項目，上層排在前面。有讀不到的部分時引發 OSError：不完整的清單不能當成內容。只讀不寫。"""
    def fail(exc: OSError) -> None:
        raise exc

    items, junk_dirs = [], set()
    for dirpath, dirnames, filenames in walk(path, onerror=fail):
        for i, name in enumerate(dirnames + filenames):
            full = os.path.join(dirpath, name)
            junk = dirpath in junk_dirs or is_os_junk(name)
            if junk and i < len(dirnames):
                junk_dirs.add(full)
            items.append(FolderItem(full[len(path):].strip(os.sep).replace(os.sep, "/"), full,
                                    os.stat(full, follow_symlinks=False), junk))
    return items


def items_digest(items: list[FolderItem]) -> str:
    """項目清單的指紋：路徑、類型，檔案與連結再加大小、修改時間（不讀內容）；不含系統自動產生的項目。"""
    return hashlib.sha256(json.dumps(sorted(i.row() for i in items if not i.junk)).encode()).hexdigest()


def folder_digest(path: str) -> str:
    """磁碟上資料夾內容的指紋（items_digest）。只讀不寫。"""
    return items_digest(folder_items(path))


def same_content(a: str, b: str, root: str, follow_symlinks: bool) -> bool:
    """逐位元組比對兩個檔案。索引的 xxh3 不是密碼學雜湊，可以刻意做出內容不同但 hash 相同的檔案。"""
    with open_readonly(a, root, follow_symlinks) as fa, open_readonly(b, root, follow_symlinks) as fb:
        while (x := fa.read(1024**2)) == fb.read(1024**2):
            if not x:
                return True
    return False


def _resolved(path: str) -> str:
    # 解析時要用和實際操作相同的長路徑形式：沒有前綴時，超過 260 字元的部分在 Windows 上不會被解析，連結就看不出來
    return os.path.normcase(_plain(os.path.realpath(to_os_path(path))))


def contains(folder: str, path: str) -> bool:
    """path 是否就是 folder 或在它底下（兩者都已經過 _resolved）。"""
    try:
        return os.path.commonpath([folder, path]) == folder
    except ValueError:  # 不同磁碟機
        return False


def is_within(root: str, path: str) -> bool:
    """path 解析 symlink / junction 後是否仍在 root 底下，防止經由連結把檔案搬出被管理的目錄。"""
    return contains(_resolved(root), _resolved(path))


def own_paths(settings: Settings) -> list[str]:
    """FileAtlas 自己的設定檔、資料庫與所在資料夾（已解析）。掃描範圍很大時（家目錄、整顆磁碟）它們也在
    target 裡，但搬動它們等於改變 FileAtlas 自己的設定，不能由 Plan 操作。"""
    return own_files(settings.database_url, settings.model_config.get("yaml_file"))


def own_files(database_url: str | URL, yaml_file: str | Path | None = None) -> list[str]:
    """同 own_paths，只有資料庫位置（與設定檔）時使用。"""
    out = [data_dir(), config_dir(), *_program_dirs()]
    files = [yaml_file]
    url = make_url(database_url)
    if url.drivername.startswith("sqlite"):
        files.append(url.database)
    for f in files:
        if f and str(f) != ":memory:":
            # -journal：SQLite 開啟資料庫時會把它套用到資料庫，等於改寫資料庫的內容
            out += [Path(f"{f}{suffix}") for suffix in ("", ".bak", "-wal", "-shm", "-journal")]
    return list(dict.fromkeys(x for p in out for x in (_resolved(str(p)), *_links_on_the_way(p))))


def _program_dirs() -> list[Path]:
    """FileAtlas 的程式與它啟動時會載入的 Python 套件：放進去的檔案會在下次啟動時執行。"""
    if getattr(sys, "frozen", False):
        return [Path(sys.executable).parent]
    out = [Path(sys.executable).parent, Path(os.__file__).parent, Path(__file__).parents[1]]
    out += [Path(p) for p in site.getsitepackages()]
    if site.ENABLE_USER_SITE:
        out.append(Path(site.getusersitepackages()))
    if sys.prefix != sys.base_prefix:  # 虛擬環境（uv tool、pipx）；否則 prefix 可能是 /usr 這種共用的位置
        out.append(Path(sys.prefix))
    return out


def _links_on_the_way(path: Path) -> list[str]:
    """path 途中的連結本身所在的位置：連結被搬走，原本的路徑就找不到這些檔案了。"""
    return [_position(str(p)) for p in (path, *path.parents) if p.name and is_link(to_os_path(str(p)))]


def _position(path: str) -> str:
    """同 _resolved，但最後一段是連結時不跟隨：要操作的是連結本身，也不必打開它指向的位置（可能在別的主機上）。"""
    parent, name = os.path.split(to_os_path(path))
    return os.path.normcase(os.path.join(_resolved(parent), name)) if name else _resolved(path)


def own_path_conflict(path: str, own: list[str]) -> bool:
    """path 是否就是 own 之一、在其底下，或是其上層資料夾。除了比較文字，也比較是不是磁碟上的同一個資料夾：
    同一個位置可以有不同的寫法（macOS 不分大小寫、bind mount、同一台電腦的網路共享）。"""
    p = _position(path)
    named = [p]
    if is_link(to_os_path(path)):  # 連結指向的位置只比較文字，不打開它
        target = os.path.join(os.path.dirname(p), _plain(os.readlink(to_os_path(path))))
        named.append(os.path.normcase(os.path.normpath(target)))
    if any(contains(o, x) or contains(x, o) for o in own for x in named):
        return True
    seen: dict[str, tuple] = {}
    here = _chain(p, seen)
    return any(there[-1] in here or here[-1] in there for there in (_chain(o, seen) for o in own))


def _chain(path: str, seen: dict[str, tuple]) -> list[tuple]:
    """path 的每一層（由上而下）在磁碟上的身分；還不存在的部分用「最近的既有上層＋其餘名稱」表示。
    seen：同一次檢查中已經查過的位置。"""
    levels = [path]
    while (parent := os.path.dirname(levels[-1])) != levels[-1]:
        levels.append(parent)
    out: list[tuple] = []
    for level in reversed(levels):
        if level not in seen:
            try:
                st = os.stat(to_os_path(level), follow_symlinks=False)
            except OSError:
                st = None
            name = unicodedata.normalize("NFC", os.path.basename(level) or level).casefold()
            seen[level] = (st.st_dev, st.st_ino) if st and st.st_ino else (*(out[-1] if out else ()), name)
        out.append(seen[level])
    return out
