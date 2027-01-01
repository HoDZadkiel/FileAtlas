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
from fileatlas.config import FileMatch, Settings, TagRule, TargetConfig, clean_pattern, config_dir, config_digest, data_dir, load_checked, unknown_keys
from fileatlas.i18n import Message
from fileatlas.perms import PRESETS
from fileatlas.platform.fs import is_network_path

# App 畫面上能看到或修改的欄位；其他的算「進階設定」，原樣保留
SHOWN = {"name", "root", "enabled", "cron", "full_cron", "min_display", "max_mode", "max_rename", "max_remove",
         "auto_approve_organize", "full_policy", "include", "exclude", "builtin_exclude", "sensitive", "max_depth",
         "content_index", "text_snippet", "text_snippet_chars", "hash_sha256", "quarantine_days", "history_days",
         "tag_rules", "replaceable", "replace_identical", "delete_threshold", "max_remove_per_plan",
         "remove_confirm_files", "remove_confirm_bytes", "min_idle_minutes", "network_error_limit",
         "list_timeout_seconds", "clock_skew_seconds", "read_limit_mib_s", "follow_symlinks", "case_sensitive",
         "inode_stable", "partial_hash_threshold_mib", "partial_hash_chunk_mib"}
POSIX_SYSTEM = ("/proc", "/sys", "/dev", "/etc", "/usr", "/bin", "/sbin", "/boot", "/System", "/Library")


class ConfigChanged(ControlError):
    http_status = 409


class NeedsConfirm(ControlError):
    """可以做，但要使用者再確認一次。what 告訴畫面是哪一種確認。"""

    http_status = 428

    def __init__(self, message: Message, what: str = "") -> None:
        super().__init__(message)
        self.what = what


@dataclass(frozen=True)
class Snapshot:
    digest: str
    settings: Settings | None  # None＝設定檔有錯誤
    reason: str | None  # 不能修改的原因；None＝可以修改
    advanced: dict[str, list[str]]  # target 名稱 → 沒有顯示在 App 的設定
    unknown: Message | None = None  # 有不認得的欄位時的提示；不影響能不能修改


BOM = b"\xef\xbb\xbf"


def _text(raw: bytes) -> str:
    return raw.removeprefix(BOM).decode("utf-8").replace("\r\n", "\n")


# ---- YAML -----------------------------------------------------------------


def _scalar(v: object) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, list):
        v = [_plain(x) for x in v]
    return json.dumps(v, ensure_ascii=False)  # 字串一律加引號：不加的 on、123 會被讀成別的型別


def _plain(item: object) -> object:
    """清單的一項。規則（tag_rules、replaceable）只留有填的欄位，也讓不同寫法（.PDF、pdf）可以互相比對。"""
    if not isinstance(item, dict):
        return item
    model = TagRule if "tag" in item else FileMatch
    return model.model_validate(item).model_dump(exclude_defaults=True)


def _same(item: object, key: str) -> object:
    """比對清單項目用：設定檔中的樣式照使用者的寫法保留（例如 private/），載入後是整理過的寫法。"""
    return clean_pattern(item, everywhere=key != "include") if isinstance(item, str) else item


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
        raise ControlError(Message("server.config_not_mapping"))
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
        raise ControlError(Message("server.targets_one_line"))
    return _insert_line(text, _end(node), block(node.start_mark.column))


def edit_target(text: str, name: str, changes: dict[str, object]) -> str:
    for key, value in changes.items():  # 每改一處，後面的位置就變了，所以逐項重新解析
        node = _targets(text)
        item = next((t for t in (node.value if node is not None else [])
                     if isinstance(t, yaml.MappingNode) and getattr(_get(t, "name"), "value", None) == name), None)
        if item is None:
            raise ControlError(Message("server.target_not_in_config", name=name))
        text = _put(text, item, key.split("."), value, _get(item, "name"))
    return text


def set_value(text: str, key: str, value: object) -> str:
    """改最外層的一個設定（`web.idle_minutes` 這類寫法是下一層）；沒有這一項時加在檔尾。"""
    root = yaml.compose(text, yaml.SafeLoader)
    if root is not None and (not isinstance(root, yaml.MappingNode) or root.flow_style):
        raise ControlError(Message("server.config_not_block_mapping"))
    path = key.split(".")
    if root is None or _get(root, path[0]) is None:
        return (text.rstrip("\n") + "\n\n" if text.strip() else "") + _rows(path, value, 0) + "\n"
    return _put(text, root, path, value)


def _rows(path: list[str], value: object, indent: int) -> str:
    pad = " " * indent
    return f"{pad}{path[0]}: {_scalar(value)}" if len(path) == 1 else (
        f"{pad}{path[0]}:\n{_rows(path[1:], value, indent + 2)}")


def _put(text: str, node: yaml.MappingNode, path: list[str], value: object, after: yaml.Node | None = None) -> str:
    """改 node 底下的一個設定；沒有這一項時加在 after（預設為最後一項）後面。"""
    key, *rest = path
    old = _get(node, key)
    if rest and isinstance(old, yaml.MappingNode):
        return _put(text, old, rest, value)
    if old is None:
        after = after or (node.value[-1][1] if node.value else None)
        if not node.flow_style:
            return _insert_line(text, _end(after), _rows(path, value, node.start_mark.column))
        item = f"{key}: {_scalar(nest({'.'.join(rest): value}) if rest else value)}"
        at = node.start_mark.index + 1 if after is None else after.end_mark.index
        return f"{text[:at]}{'' if after is None else ', '}{item}{text[at:]}"
    if isinstance(old, yaml.SequenceNode) and not old.flow_style and isinstance(value, list):
        name = next(k for k, _ in reversed(node.value) if k.value == key)
        return _edit_list(text, name, old, value)
    start, end = old.start_mark.index, old.end_mark.index
    gap = " " if start and text[start - 1] == ":" else ""  # 「key:」後面沒有值
    return text[:start] + gap + _scalar(value) + text[end:]


def _edit_list(text: str, key: yaml.Node, node: yaml.SequenceNode, value: list) -> str:
    """逐行的清單只增刪有變的那幾行，其他項目的註解才會留著。"""
    loader = yaml.SafeLoader("")
    value = [_plain(v) for v in value]
    old = [_same(_plain(loader.construct_object(n, deep=True)), key.value) for n in node.value]
    keep = [_same(v, key.value) for v in value]
    added = "\n".join(f"{' ' * node.start_mark.column}- {_scalar(v)}" for v, now in zip(value, keep, strict=True)
                      if now not in old)
    if added:
        text = _insert_line(text, _end(node), added)
    for item, now in reversed(list(zip(node.value, old, strict=True))):  # 由後往前刪，前面的位置不會變
        if now not in keep:
            start = text.rindex("\n", 0, item.start_mark.index) + 1
            end = text.find("\n", _end(item))
            text = text[:start] + ("" if end < 0 else text[end + 1:])
    if not value:
        colon = text.index(":", key.end_mark.index) + 1
        text = f"{text[:colon]} []{text[colon:]}"
    return text


# ---- 以「外層.內層」表示的設定名稱 ------------------------------------------------


def nest(flat: dict[str, object]) -> dict[str, object]:
    out: dict = {}
    for name, value in flat.items():
        *outer, last = name.split(".")
        at = out
        for k in outer:
            at = at.setdefault(k, {})
        at[last] = value
    return out


def flatten(nested: dict[str, object], prefix: str = "") -> dict[str, object]:
    out: dict[str, object] = {}
    for k, v in nested.items():
        out |= flatten(v, f"{prefix}{k}.") if isinstance(v, dict) else {prefix + k: v}
    return out


def pick(dump: dict, name: str) -> object:
    for k in name.split("."):
        dump = dump[k]
    return dump


def _without(dump: dict, names: set[str]) -> dict:
    return {k: v for k, v in flatten(dump).items() if k not in names}


def merge_list(old: list, new: list) -> list:
    """保留原本的順序，新的加在後面：順序沒有意義，重排只會讓設定檔多出不必要的變動。"""
    out = [x for x in old if x in new]
    for x in new:
        if x not in out:
            out.append(x)
    return out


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
            raise ControlError(
                Message("server.location_overlap", name=t.name, root=t.root))


def check_root(text: str, others: list[TargetConfig], own_files: list[Path]) -> tuple[Path, list[str]]:
    """回傳 (位置, 需要使用者再確認的理由)；不能使用的位置直接引發 ControlError。"""
    text = text.strip().strip('"')
    path = Path(text)
    if not text or not path.is_absolute():
        raise ControlError(Message("server.need_full_path_windows") if sys.platform == "win32"
                           else Message("server.need_full_path"))
    if not path.is_dir():
        raise ControlError(Message("server.folder_not_found"))
    here = _key(path)
    own = [data_dir(), config_dir()] + ([Path(sys.executable).parent] if getattr(sys, "frozen", False) else [])
    if any(_inside(here, _key(d)) for d in own):
        raise ControlError(Message("server.own_folder"))
    if any(_inside(here, _key(d)) for d in _system_dirs()):
        raise ControlError(Message("server.system_folder"))
    check_overlap(path, others)
    warnings = []
    if os.path.ismount(here) or os.path.dirname(here) == here:
        warnings.append(Message("server.warn_whole_drive"))
    elif _inside(_key(Path.home()), here):
        warnings.append(Message("server.warn_home_folder"))
    elif any(_inside(_key(d), here) for d in [*own, *own_files]):
        warnings.append(Message("server.warn_own_files"))
    if is_network_path(str(path)):
        warnings.append(Message("server.warn_network"))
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
            raise ControlError(Message("server.config_read_failed", error=exc.strerror or str(exc))) from exc

    def snapshot(self) -> Snapshot:
        try:
            raw, digest = self._raw(), config_digest(self.path) or ""
            settings = load_checked(self.path)
        except ControlError as exc:
            return Snapshot("", None, exc.args[0], {})  # 保留 Message，網頁端點才能換語言
        except OSError as exc:
            return Snapshot("", None, str(exc), {})
        except ValueError as exc:
            return Snapshot(digest, None, Message("server.config_invalid", error=str(exc)), {})
        advanced: dict[str, list[str]] = {}
        reason = None
        if any(k.upper().startswith("FILEATLAS_TARGETS") for k in os.environ):
            reason = Message("server.targets_from_env")
        elif self.path.exists() and not os.access(self.path, os.W_OK):
            reason = Message("server.config_read_only")
        try:
            node = _targets(_text(raw))
            for item in node.value if node is not None else []:
                advanced[_get(item, "name").value] = sorted({k.value for k, _ in item.value} - SHOWN)
        except (YAMLError, ControlError, AttributeError, TypeError):
            reason = reason or Message("server.config_unsupported")
        unknown = unknown_keys(self.path)
        return Snapshot(digest, settings, reason, advanced,
                        Message("server.config_unknown", keys=", ".join(unknown)) if unknown else None)

    def add(self, digest: str, cfg: dict[str, object]) -> Settings:
        name = str(cfg["name"])
        return self._write(digest, lambda t: add_target(t, nest(cfg)), lambda b, a: self._verify(b, a, name, cfg))

    def edit(self, digest: str, name: str, changes: dict[str, object]) -> Settings:
        return self._write(digest, lambda t: edit_target(t, name, changes),
                           lambda b, a: self._verify(b, a, name, changes))

    def set_port(self, digest: str, port: int) -> Settings:
        return self.set(digest, {"port": port})

    def set_lan(self, digest: str, enabled: bool) -> Settings:
        return self.set(digest, {"lan_access": enabled})

    def set_ask(self, digest: str, ask: bool) -> Settings:
        return self.set(digest, {"ask_before_run": ask})

    def set(self, digest: str, changes: dict[str, object]) -> Settings:
        """改 targets 以外的設定，全部成功才寫入。"""
        def change(text: str) -> str:
            for key, value in changes.items():
                text = set_value(text, key, value)
            return text

        def verify(before: Settings, after: Settings) -> None:
            old, new = before.model_dump(), after.model_dump()
            wrong = [k for k, v in changes.items() if pick(new, k) != v]
            if wrong or _without(old, set(changes)) != _without(new, set(changes)):
                key = (wrong or list(changes))[0]
                raise ControlError(Message("server.not_saved_env_override",
                                           variable=f"FILEATLAS_{key.upper().replace('.', '__')}"))

        return self._write(digest, change, verify)

    def _write(self, digest: str, change: Callable[[str], str],
               verify: Callable[[Settings, Settings], None]) -> Settings:
        with self._lock:
            snap = self.snapshot()
            if digest != snap.digest:
                raise ConfigChanged(Message("server.config_changed_meanwhile"))
            if snap.reason is not None or snap.settings is None:
                raise ControlError(snap.reason or Message("server.config_uneditable"))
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
            raise ControlError(Message("server.config_dir_write_failed", error=exc.strerror or str(exc))) from exc
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(new)
                f.flush()
                os.fsync(f.fileno())
            try:
                after = load_checked(Path(tmp))
            except ValueError as exc:
                raise ControlError(Message("server.invalid_not_saved", error=str(exc))) from exc
            verify(after)
            if self.path.exists():
                shutil.copymode(self.path, tmp)
                shutil.copy2(self.path, f"{self.path}.bak")
            if self._raw() != old:
                raise ConfigChanged(Message("server.config_changed_meanwhile"))
            os.replace(tmp, self.path)
        except OSError as exc:
            raise ControlError(Message("server.config_write_failed", error=exc.strerror or str(exc))) from exc
        finally:
            Path(tmp).unlink(missing_ok=True)
        return after

    @staticmethod
    def _verify(before: Settings, after: Settings, name: str, expect: dict[str, object]) -> None:
        """重新讀出來的結果必須剛好是要改的那些；例如 YAML 錨點共用的設定會連帶改到別的資料夾。"""
        def others(s: Settings) -> tuple[dict, list[dict]]:
            return s.model_dump(exclude={"targets"}), [t.model_dump() for t in s.targets if t.name != name]

        def untouched(s: Settings) -> dict:
            return next((_without(t.model_dump(), set(expect)) for t in s.targets if t.name == name), {})

        mine = after.target(name).model_dump(mode="json")
        wrong = [k for k, v in expect.items() if k != "root" and pick(mine, k) != v]
        existed = any(t.name == name for t in before.targets)
        if wrong or others(before) != others(after) or (existed and untouched(before) != untouched(after)):
            raise ControlError(Message("server.would_change_others"))
