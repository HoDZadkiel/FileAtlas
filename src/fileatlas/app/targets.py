"""設定 App 修改掃描資料夾（M17，D45）：直接改使用者的 YAML，只動改到的欄位，註解與其他設定保留。

- YAML 仍是唯一來源（D4）；App 不另外存一份設定
- 以 PyYAML 找出每個值在檔案中的位置，直接替換那幾個字：整份重新輸出（含會保留註解的套件）會讓註解跑位
- 寫入前比對畫面載入時的雜湊，避免蓋掉使用者同時做的修改；先寫暫存檔並完整驗證，備份 `.bak` 後才換上
- 不能改名稱與位置、不能刪除（索引以它們辨識檔案），也不能開啟永久移除（只能改設定檔）
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml
from yaml import YAMLError

from fileatlas.app.control import ControlError
from fileatlas.config import Settings, TargetConfig, config_dir, config_digest, data_dir, load_checked
from fileatlas.perms import PRESETS
from fileatlas.platform.fs import is_network_path

# App 畫面上能看到或修改的欄位；其他的算「進階設定」，原樣保留
SHOWN = {"name", "root", "enabled", "cron", "full_cron", "min_display", "max_mode", "max_rename", "max_remove",
         "auto_approve_organize"}
POSIX_SYSTEM = ("/proc", "/sys", "/dev", "/etc", "/usr", "/bin", "/sbin", "/boot", "/System", "/Library")


class ConfigChanged(ControlError):
    http_status = 409


class NeedsConfirm(ControlError):
    """可以做，但要使用者再確認一次。"""

    http_status = 428


@dataclass(frozen=True)
class Snapshot:
    digest: str
    settings: Settings | None  # None＝設定檔有錯誤
    reason: str | None  # 不能修改的原因；None＝可以修改
    advanced: dict[str, list[str]]  # target 名稱 → 沒有顯示在 App 的設定


BOM = b"\xef\xbb\xbf"


def _text(raw: bytes) -> str:
    return raw.removeprefix(BOM).decode("utf-8").replace("\r\n", "\n")


# ---- YAML -----------------------------------------------------------------


def _scalar(v: object) -> str:
    return json.dumps(v, ensure_ascii=False)  # 字串一律加引號：不加的 on、123 會被讀成別的型別


def _get(node: yaml.MappingNode, key: str) -> yaml.Node | None:
    return next((v for k, v in reversed(node.value) if k.value == key), None)


def _end(node: yaml.Node) -> int:
    """節點內容結束的位置。區塊格式的節點，end_mark 會含到後面的註解與空行，所以往下找最後一個值。"""
    if isinstance(node, yaml.CollectionNode) and not node.flow_style and node.value:
        last = node.value[-1]
        return _end(last[1] if isinstance(last, tuple) else last)
    return node.end_mark.index


def _insert_line(text: str, after: int, lines: str) -> str:
    """在 after 所在那一行（含行尾註解）之後插入幾行。"""
    if after and text[after - 1] == "\n":  # 多行文字（|）的結尾已經是下一行開頭
        return text[:after] + lines + "\n" + text[after:]
    eol = text.find("\n", after)
    return f"{text}\n{lines}\n" if eol < 0 else f"{text[:eol]}\n{lines}{text[eol:]}"


def _targets(text: str) -> yaml.Node | None:
    root = yaml.compose(text, yaml.SafeLoader)
    if root is not None and not isinstance(root, yaml.MappingNode):
        raise ControlError("設定檔的最外層不是「名稱: 值」的格式")
    return None if root is None else _get(root, "targets")


def add_target(text: str, cfg: dict[str, object]) -> str:
    node = _targets(text)
    rows = [f"{k}: {_scalar(v)}" for k, v in cfg.items()]

    def block(indent: int) -> str:
        pad = " " * indent
        return f"{pad}- " + f"\n{pad}  ".join(rows)

    if node is None:
        return (text.rstrip("\n") + "\n\n" if text.strip() else "") + f"targets:\n{block(2)}\n"
    if not node.value:  # targets: [] 或 targets: 後面沒有內容；同一行的註解留在原處
        start, end = node.start_mark.index, node.end_mark.index
        return _insert_line(text[:start].rstrip(" ") + text[end:], len(text[:start].rstrip(" ")), block(2))
    if not isinstance(node, yaml.SequenceNode) or node.flow_style:
        raise ControlError("設定檔的 targets 寫成一整行，App 無法加入；請直接編輯設定檔")
    return _insert_line(text, _end(node), block(node.start_mark.column))


def edit_target(text: str, name: str, changes: dict[str, object]) -> str:
    for key, value in changes.items():  # 每改一處，後面的位置就變了，所以逐項重新解析
        node = _targets(text)
        item = next((t for t in (node.value if node is not None else [])
                     if isinstance(t, yaml.MappingNode) and getattr(_get(t, "name"), "value", None) == name), None)
        if item is None:
            raise ControlError(f"設定檔裡沒有「{name}」")
        old = _get(item, key)
        if old is not None:
            start, end = old.start_mark.index, old.end_mark.index
            gap = " " if start and text[start - 1] == ":" else ""  # 「key:」後面沒有值
            text = text[:start] + gap + _scalar(value) + text[end:]
            continue
        named = _get(item, "name")
        if item.flow_style:
            text = f"{text[:named.end_mark.index]}, {key}: {_scalar(value)}{text[named.end_mark.index:]}"
        else:
            text = _insert_line(text, named.end_mark.index, f"{' ' * item.start_mark.column}{key}: {_scalar(value)}")
    return text


def set_value(text: str, key: str, value: object) -> str:
    """改最外層的一個設定；沒有這一項時加在檔尾。"""
    root = yaml.compose(text, yaml.SafeLoader)
    if root is not None and (not isinstance(root, yaml.MappingNode) or root.flow_style):
        raise ControlError("設定檔的最外層不是逐行的「名稱: 值」格式，請直接編輯設定檔")
    old = None if root is None else _get(root, key)
    if old is None:
        return (text.rstrip("\n") + "\n\n" if text.strip() else "") + f"{key}: {_scalar(value)}\n"
    start, end = old.start_mark.index, old.end_mark.index
    gap = " " if start and text[start - 1] == ":" else ""
    return text[:start] + gap + _scalar(value) + text[end:]


# ---- 位置檢查（15.3）---------------------------------------------------------


def _key(path: str | Path) -> str:
    p = os.path.normcase(os.path.realpath(path))
    return p.casefold() if sys.platform == "darwin" else p


def _inside(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:  # 不同磁碟
        return False


def _system_dirs() -> list[str]:
    if sys.platform != "win32":
        return list(POSIX_SYSTEM)
    names = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")
    return [os.environ[n] for n in names if os.environ.get(n)]


def check_overlap(root: str | Path, others: list[TargetConfig]) -> None:
    here = _key(root)
    for t in others:
        there = _key(t.root)
        if t.enabled and (_inside(here, there) or _inside(there, here)):
            raise ControlError(f"這個位置和「{t.name}」（{t.root}）重疊，同一批檔案會被索引兩次")


def check_root(text: str, others: list[TargetConfig], own_files: list[Path]) -> tuple[Path, list[str]]:
    """回傳 (位置, 需要使用者再確認的理由)；不能使用的位置直接引發 ControlError。"""
    text = text.strip().strip('"')
    path = Path(text)
    if not text or not path.is_absolute():
        raise ControlError("請輸入完整路徑，例如 D:\\資料夾" if sys.platform == "win32" else "請輸入完整路徑")
    if not path.is_dir():
        raise ControlError("找不到這個資料夾，或沒有權限開啟")
    here = _key(path)
    own = [data_dir(), config_dir()] + ([Path(sys.executable).parent] if getattr(sys, "frozen", False) else [])
    if any(_inside(here, _key(d)) for d in own):
        raise ControlError("這是 FileAtlas 自己的資料夾，不能掃描")
    if any(_inside(here, _key(d)) for d in _system_dirs()):
        raise ControlError("這是系統資料夾，不能掃描")
    check_overlap(path, others)
    warnings = []
    if os.path.ismount(here) or os.path.dirname(here) == here:
        warnings.append("這是整顆磁碟或整個共享")
    elif _inside(_key(Path.home()), here):
        warnings.append("這是使用者資料夾，裡面有應用程式的設定與個人資料")
    elif any(_inside(_key(d), here) for d in [*own, *own_files]):
        warnings.append("裡面有 FileAtlas 自己的檔案")
    if is_network_path(str(path)):
        warnings.append("這是網路位置，掃描會比較久，斷線時會中止")
    return path, warnings


# ---- 讀寫 -------------------------------------------------------------------


def permission_changes(cfg: TargetConfig, rename: bool | None, remove: str | None) -> dict[str, object]:
    """把「改名搬移」與「移除」換成 max_mode／max_rename／max_remove。符合預設組合時只寫 max_mode，
    但設定檔已有的個別欄位要一起改，否則會蓋過 max_mode。"""
    now = cfg.max_perms
    new_rename = now.rename if rename is None else rename
    new_remove = now.remove if remove is None else remove
    if (new_rename, new_remove) == (now.rename, now.remove):
        return {}
    if new_remove == "permanent":  # 只有設定檔原本就開啟時才會走到：保留它，只改 rename
        return {"max_rename": new_rename}
    preset = next((n for n, p in PRESETS.items() if (p.rename, p.remove) == (new_rename, new_remove)), None)
    out: dict[str, object] = {"max_mode": preset or "observe"}
    if preset is None or cfg.max_rename is not None:
        out["max_rename"] = new_rename
    if preset is None or cfg.max_remove is not None:
        out["max_remove"] = new_remove
    return out


class TargetsFile:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _raw(self) -> bytes:
        try:
            return self.path.read_bytes()
        except FileNotFoundError:  # 例如免安裝版第一次使用：儲存時才建立
            return b""
        except OSError as exc:
            raise ControlError(f"讀不到設定檔：{exc.strerror or exc}") from exc

    def snapshot(self) -> Snapshot:
        try:
            raw, digest = self._raw(), config_digest(self.path) or ""
            settings = load_checked(self.path)
        except (ControlError, OSError) as exc:
            return Snapshot("", None, str(exc), {})
        except ValueError as exc:
            return Snapshot(digest, None, f"設定檔有錯誤：{exc}", {})
        advanced: dict[str, list[str]] = {}
        reason = None
        if any(k.upper().startswith("FILEATLAS_TARGETS") for k in os.environ):
            reason = "掃描資料夾由環境變數 FILEATLAS_TARGETS 設定，不能在這裡修改"
        elif self.path.exists() and not os.access(self.path, os.W_OK):
            reason = "設定檔是唯讀的，不能在這裡修改"
        try:
            node = _targets(_text(raw))
            for item in node.value if node is not None else []:
                advanced[_get(item, "name").value] = sorted({k.value for k, _ in item.value} - SHOWN)
        except (YAMLError, ControlError, AttributeError, TypeError):
            reason = reason or "設定檔的寫法無法由 App 修改，請直接編輯設定檔"
        return Snapshot(digest, settings, reason, advanced)

    def add(self, digest: str, cfg: dict[str, object]) -> Settings:
        name = str(cfg["name"])
        return self._write(digest, lambda t: add_target(t, cfg), lambda b, a: self._verify(b, a, name, cfg))

    def edit(self, digest: str, name: str, changes: dict[str, object]) -> Settings:
        return self._write(digest, lambda t: edit_target(t, name, changes),
                           lambda b, a: self._verify(b, a, name, changes))

    def set_port(self, digest: str, port: int) -> Settings:
        return self._set(digest, "port", port)

    def set_lan(self, digest: str, enabled: bool) -> Settings:
        return self._set(digest, "lan_access", enabled)

    def _set(self, digest: str, key: str, value: object) -> Settings:
        def verify(before: Settings, after: Settings) -> None:
            if getattr(after, key) != value or before.model_dump(exclude={key}) != after.model_dump(exclude={key}):
                raise ControlError(f"沒有儲存：環境變數 FILEATLAS_{key.upper()} 蓋過設定檔，或這份設定檔的寫法會連帶改到其他設定")

        return self._write(digest, lambda t: set_value(t, key, value), verify)

    def _write(self, digest: str, change: Callable[[str], str],
               verify: Callable[[Settings, Settings], None]) -> Settings:
        with self._lock:
            snap = self.snapshot()
            if digest != snap.digest:
                raise ConfigChanged("設定檔在這段期間被改過，請重新整理後再修改")
            if snap.reason is not None or snap.settings is None:
                raise ControlError(snap.reason or "設定檔無法修改")
            raw = self._raw()
            text = change(_text(raw))
            if b"\r\n" in raw:
                text = text.replace("\n", "\r\n")
            data = (BOM if raw.startswith(BOM) else b"") + text.encode("utf-8")
            before = snap.settings
            return self._replace(raw, data, lambda after: verify(before, after))

    def _replace(self, old: bytes, new: bytes, verify: Callable[[Settings], None]) -> Settings:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".fileatlas-", suffix=".tmp", dir=self.path.parent)
        except OSError as exc:
            raise ControlError(f"無法寫入設定檔所在的資料夾：{exc.strerror or exc}") from exc
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(new)
                f.flush()
                os.fsync(f.fileno())
            try:
                after = load_checked(Path(tmp))
            except ValueError as exc:
                raise ControlError(f"設定不正確，沒有儲存：{exc}") from exc
            verify(after)
            if self.path.exists():
                shutil.copymode(self.path, tmp)
                shutil.copy2(self.path, f"{self.path}.bak")
            if self._raw() != old:
                raise ConfigChanged("設定檔在這段期間被改過，請重新整理後再修改")
            os.replace(tmp, self.path)
        except OSError as exc:
            raise ControlError(f"無法寫入設定檔：{exc.strerror or exc}") from exc
        finally:
            Path(tmp).unlink(missing_ok=True)
        return after

    @staticmethod
    def _verify(before: Settings, after: Settings, name: str, expect: dict[str, object]) -> None:
        """重新讀出來的結果必須剛好是要改的那些；例如 YAML 錨點共用的設定會連帶改到別的資料夾。"""
        def others(s: Settings) -> tuple[dict, list[dict]]:
            return s.model_dump(exclude={"targets"}), [t.model_dump() for t in s.targets if t.name != name]

        def untouched(s: Settings) -> dict:
            return next((t.model_dump(exclude=set(expect)) for t in s.targets if t.name == name), {})

        mine = after.target(name).model_dump(mode="json")
        wrong = [k for k, v in expect.items() if k != "root" and mine[k] != v]
        existed = any(t.name == name for t in before.targets)
        if wrong or others(before) != others(after) or (existed and untouched(before) != untouched(after)):
            raise ControlError("這份設定檔的寫法會連帶改到其他設定，沒有儲存；請直接編輯設定檔")
