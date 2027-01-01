"""變更計畫（Plan）的驗證與建立。只寫 DB；檔案系統只在一種情況下讀取名稱：要直接執行的資料夾移除（見 propose）。

語意（agent 與人看到的規則相同）：
- Plan 中的路徑一律指「Plan 執行前」的狀態；只有 dest_dir 可以指向同一份 Plan 裡 mkdir 新建的資料夾
- 同一個項目只能出現在一個操作中；項目的上層資料夾也在同一份 Plan 被搬移 / 改名 / 移除時拒絕
- 目的地已存在（或會被同一份 Plan 的其他操作佔用）就拒絕，不覆寫；例外是明確帶 replace、且既有檔案
  符合 target 的 replaceable 規則（或內容相同且 replace_identical）時，舊檔先移入隔離區再放入新檔（D25）
- 移除與取代合計的項目數不得超過 target 的 max_remove_per_plan（D27）
- 敏感檔、根目錄不能成為操作對象
- 有任何一個操作不合法，整份 Plan 拒絕
- 目的地不能是掃描會略過的位置（排除規則、隔離區名稱）：項目會從索引消失，等於沒有移除權限也能移除；
  資料夾底下以路徑排除的項目也不能因為搬移或改名變成可見
- 資料夾操作記下提出時的內容指紋，核准與執行前內容不同就拒絕
- masked 的 key：結果取決於真名的檢查（撞名、名稱沒有改變、代入後不合法、路徑過長、排除規則）都不在提出時回報，
  否則 agent 可以用自訂的名稱逐一猜出真名；改在核准前由 plan_admin.check_preconditions 告訴使用者。
  新增、搬移與改名也一律等使用者核准：狀態與執行成敗同樣會透露結果
- 提出計畫的成本有上限：先做不必讀資料夾內容的檢查，來源互不重疊才往下做，所以一份 Plan 最多讀一次索引；
  另外限制目的地的長度、同一把 key 同時處理與等待核准的份數，以及一段時間內的總數
"""

from __future__ import annotations

import os
import re
import string
import sys
import threading
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from fileatlas.config import TargetConfig
from fileatlas.i18n import Message
from fileatlas.services.auth import AuthContext, TargetAccess
from fileatlas.services.errors import BadRequest, Forbidden, NotFound, TooManyRequests
from fileatlas.services.masking import Masker, visible_ext
from fileatlas.platform.names import split_ext
from fileatlas.services.shaping import dt_to_iso, is_db_id, ns_to_dt
from fileatlas.services.plan_admin import (
    permanent_summary, replace_allowed, required_phrase, rule_problem, unindexed_files,
)
from fileatlas.store.models import ApiKey, Entry, Feature, Plan, PlanOp, ScanTarget
from fileatlas.store.notify import notify_work
from fileatlas.store.paths import under
from fileatlas.store.targets import asks_before_run, target_config
from fileatlas.store.tree import NameLookup, sensitive_inside, tree_files, tree_fingerprint
from fileatlas.surveyor.rules import Rules
from fileatlas.surveyor.runner import DEFAULT_MAX_DEPTH

MAX_OPS = 1000
MAX_PATH_CHARS = 32767  # Windows 長路徑的上限
# 一份 Plan 能要求的工作量。目的地可以是同一份 Plan 剛新增的資料夾，不受磁碟上實際路徑的限制；
# 更深的位置掃描不到（DEFAULT_MAX_DEPTH）
MAX_DEST_CHARS = 4096
MAX_TOTAL_DEST_CHARS = 1_000_000
# 每把 key 的份數上限。等待核准的份數以 target 分開計算；其他是所有 target 合計
MAX_RUNNING = 4  # 同時處理中的提案（同一個行程內）
MAX_PENDING = 50
PLAN_LIMITS = ((timedelta(minutes=10), 60), (timedelta(days=1), 500))
MAX_DAILY_OPS = 100_000
UNINDEXED_SECONDS = 2.0  # 直接執行的資料夾移除：最多花多久確認有沒有索引以外的檔案
SCOPE_DENIED = "來源或目的地不在這把 key 的目錄白名單內"
TEMPLATE_FIELDS = {"name", "ext", "seq", "mtime", "exif_date", "parent"}
# 寬度與精確度最多三位數：格式由 agent 填寫，不限制的話一個欄位就能產生數 GB 的字串
# 填補字元不能是路徑分隔字元：補幾個由真名的長度決定，masked 提出時看不出來
TEXT_SPEC = re.compile(r"(?:[^{}/\\]?[<>^=])?0?\d{0,3}(?:\.\d{1,3})?s?")
SEQ_SPEC = re.compile(r"(?:[^{}/\\]?[<>^=])?[-+ ]?#?0?\d{0,3}[,_]?(?:\.\d{1,3})?[a-zA-Z%]?")
DATE_SPEC = re.compile(r"(?:[^%]|%[-#]?[a-zA-Z%])*")  # % 之後不能有數字：glibc 會當成寬度
HIDDEN_NAME = "\x7f"  # masked 檢查樣板時代替真名的字元；和一個英文字母一樣長，不會出現在正常的樣板中
WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
BAD_CHARS = set('<>:"/\\|?*')
# POSIX 完整路徑的上限（位元組，含結尾 NUL）：Executor 以完整路徑操作，超過就失敗，所以提出時就拒絕。
# 掃描端逐層以資料夾 fd 開啟，仍能索引這些項目。Windows 以 \\?\ 前綴處理長路徑，不限制
PATH_MAX = 0 if sys.platform == "win32" else 1024 if sys.platform == "darwin" else 4096
ROOT_RESERVE = 4  # 提出時替根目錄預留 PATH_MAX 的幾分之一，見 PlanBuilder._check_length
PLAN_ID_RESERVE = 10  # 隔離區路徑 <quarantine_dir>/<plan id>/<rel> 中 plan id 預留的位數（提出時還沒有 id）


class PlanOpIn(BaseModel):
    """agent 提交的單一操作。來源以 source（路徑）或 source_id（entry id）擇一指定。
    不認得的欄位（例如把 dest_dir 寫成 dest）要拒絕：略過的話會變成另一個操作。"""

    model_config = ConfigDict(extra="forbid")

    op: Literal["mkdir", "move", "rename", "remove"]
    source: str | None = Field(default=None, max_length=MAX_PATH_CHARS, description="來源路徑（move / rename / remove）")
    source_id: int | None = Field(default=None, description="來源 entry id，可取代 source")
    dest_dir: str | None = Field(default=None, max_length=MAX_PATH_CHARS,
                                 description="move 的目的資料夾（必填；根目錄為空字串）；mkdir 的上層資料夾（省略為根目錄）")
    name: str | None = Field(default=None, max_length=255,
                             description="mkdir 的新資料夾名稱；rename 的新名稱（masked 模式不可用）")
    template: str | None = Field(
        default=None,
        max_length=255,
        description="rename 樣板，例如 {exif_date:%Y-%m-%d}_{seq:03d}{ext}；可用 name / ext / seq / mtime / exif_date / parent",
    )
    replace: bool = Field(
        default=False,
        description=("move / rename 的目的地已有檔案時取代它（舊檔移入隔離區，可還原）。需要可移除的模式（full），"
                     "且舊檔必須符合 target 的可取代規則，否則整份 Plan 被拒絕"),
    )
    permanent: bool = Field(
        default=False,
        description=("只用於 remove：真正刪除，不移入隔離區、無法復原。需要 remove 權限為 permanent；"
                     "每份含永久移除的 Plan 都要使用者在 CLI 輸入確認字串才會執行"),
    )


def validate_name(name: str | None, masked: bool = False) -> str:
    """新名稱必須在 Windows、macOS、Linux 都合法，避免跨平台同步時出問題。
    masked=True：名稱由樣板代入真名而來，錯誤訊息不能帶出名稱。"""
    if not name or not name.strip():
        raise BadRequest("名稱不可為空")
    name = unicodedata.normalize("NFC", name)
    if len(name.encode("utf-8")) > 255:
        raise BadRequest("名稱過長" if masked else f"名稱過長：{name[:40]}…")
    if name in (".", "..") or any(c in BAD_CHARS or ord(c) < 32 for c in name):
        raise BadRequest("名稱含不允許的字元" if masked else f"名稱含不允許的字元：{name!r}")
    if name.endswith((".", " ")) or name.split(".")[0].upper() in WIN_RESERVED:
        raise BadRequest("名稱在 Windows 上不合法" if masked else f"名稱在 Windows 上不合法：{name!r}")
    return name


def render_template(template: str, values: dict) -> str:
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as exc:
        raise BadRequest(f"樣板格式錯誤：{exc}") from exc
    for _, field, spec, conversion in parsed:
        if field is None:
            continue
        if field not in TEMPLATE_FIELDS or conversion:
            raise BadRequest(f"樣板不支援 {{{field}}}；可用：{', '.join(sorted(TEMPLATE_FIELDS))}")
        if "{" in (spec or ""):  # 巢狀欄位會把真名當成格式，再由格式錯誤的訊息帶出來
            raise BadRequest(f"樣板的格式中不能再使用欄位：{{{field}:{spec}}}")
        if values.get(field) is None:
            raise BadRequest(f"此檔案沒有 {field} 可用")
        allowed = SEQ_SPEC if field == "seq" else DATE_SPEC if field in ("mtime", "exif_date") else TEXT_SPEC
        if not allowed.fullmatch(spec or ""):
            raise BadRequest(f"樣板不支援這個格式：{{{field}:{spec}}}")
    try:
        return template.format_map(values)
    except (ValueError, TypeError) as exc:
        raise BadRequest(f"樣板格式錯誤：{exc}") from exc


def template_values(s: Session, e: Entry, seq: int) -> dict:
    stem, dot, ext = e.name.rpartition(".")
    if not dot or not stem:
        stem, ext = e.name, ""
    exif = None
    if e.kind == "file":
        data = s.scalar(select(Feature.data).where(Feature.entry_id == e.id, Feature.extractor == "image"))
        try:
            exif = datetime.fromisoformat((data or {}).get("exif_datetime"))
        except (TypeError, ValueError):  # 沒有，或索引中的值不是日期（EXIF 由檔案決定，可以是任意文字）
            exif = None
    return {
        "name": stem if e.kind == "file" else e.name,
        "ext": f".{ext}" if e.kind == "file" and ext else "",
        "seq": seq,
        "mtime": ns_to_dt(e.mtime_ns),
        "exif_date": exif,
        "parent": _parent(e.rel_path).rpartition("/")[2] or None,
    }


def render_hidden(template: str, values: dict, e: Entry) -> str:
    """以 HIDDEN_NAME 代替所有真名代入樣板：只取決於 masked 本來就看得到的資料，檢查結果可以告訴 agent。
    看不到的副檔名也是真名的一部分。"""
    ext = visible_ext(e.ext or "")
    hidden = {**values, "name": HIDDEN_NAME, "parent": values["parent"] and HIDDEN_NAME}
    if e.kind == "file":
        hidden["ext"] = f".{ext}" if ext else HIDDEN_NAME
    return render_template(template, hidden)


def leaks_into_ext(s: Session, e: Entry, template: str, new_name: str) -> bool:
    """masked 的改名代入真名後，真名中的點會不會讓名稱的一部分變成副檔名（副檔名在 masked 下看得到）。"""
    if e.kind != "file" or "." in render_hidden(template, template_values(s, e, 1), e).rpartition(HIDDEN_NAME)[2]:
        return False
    return visible_ext(split_ext(new_name)) not in ("", visible_ext(e.ext or ""))


def rename_problems(s: Session, op: PlanOp, e: Entry | None, masked: bool) -> list[str]:
    """改名的結果有什麼問題；masked 提出時沒有檢查，核准前要列給使用者看。結果含真名，只能給人看。"""
    parent, _, new = op.dst_rel_path.rpartition("/")
    problems = []
    try:
        validate_name(new)
    except BadRequest as exc:
        problems.append(str(exc))
    if parent != _parent(op.src_rel_path):
        problems.append(f"改名後會移到別的資料夾：{op.dst_rel_path}")
    if op.dst_rel_path == op.src_rel_path:
        problems.append(f"名稱沒有改變：{op.src_rel_path}")
    if masked and op.rename_template and e is not None:
        try:
            if leaks_into_ext(s, e, op.rename_template, new):
                problems.append(f"原本名稱的一部分會變成副檔名，讓 AI 看到：{op.dst_rel_path}")
        except BadRequest as exc:  # 樣板用到的資料（例如拍攝日期）在提出之後消失
            problems.append(f"無法再套用樣板：{exc}")
    return problems


def _root_bytes(cfg: TargetConfig) -> int:
    # root 與 exec_root 都會被 Executor 用到（D33 逐項比對時兩邊都 stat），以較長的為準
    return max(len(os.fsencode(str(r))) for r in (cfg.root, cfg.write_root))


def _operated_bytes(cfg: TargetConfig, rel: str, quarantine: bool) -> int:
    """Executor 要操作的路徑在根目錄以下的長度；quarantine=True 是移入隔離區後的路徑。"""
    return len(os.fsencode(f"{cfg.quarantine_dir}/{'9' * PLAN_ID_RESERVE}/{rel}" if quarantine else rel))


def path_too_long(cfg: TargetConfig, rel: str, quarantine: bool = False) -> bool:
    """Executor 要操作的完整路徑是否超過 PATH_MAX（POSIX）。quarantine=True 時檢查移入隔離區後的路徑。"""
    if not PATH_MAX:
        return False
    return _root_bytes(cfg) + 1 + _operated_bytes(cfg, rel, quarantine) >= PATH_MAX


def deepest(s: Session, e: Entry) -> str:
    rels = s.scalars(select(Entry.rel_path).where(Entry.target_id == e.target_id, under(Entry.rel_path, e.rel_path))
                     .execution_options(yield_per=1000))
    return max(rels, key=lambda r: len(os.fsencode(r)), default=e.rel_path)


def _join(parent: str, name: str) -> str:
    return f"{parent}/{name}" if parent else name


def _parent(rel: str) -> str:
    return rel.rpartition("/")[0]


@dataclass(slots=True)
class _Built:
    op: PlanOp
    display: dict


class PlanBuilder:
    def __init__(self, s: Session, acc: TargetAccess, masker: Masker, case_sensitive: bool,
                 resolve: Callable[[str | None, int | None], Entry], cfg: TargetConfig) -> None:
        self.s, self.acc, self.masker = s, acc, masker
        self.case_sensitive = case_sensitive
        self.cfg, self.rules = cfg, Rules(cfg, case_sensitive)
        self.removal = 0  # 會移入隔離區的檔案數（移除 + 取代；資料夾以底下的檔案數計）
        self.resolve = resolve  # (path, entry_id) → 既有 Entry（masked 時 path 為假名）
        self.created: set[str] = set()  # 這份 Plan 會佔用的路徑（正規化後）
        self.vacated: set[str] = set()  # 這份 Plan 會騰出的路徑
        self.planned_dirs: set[tuple[str, str]] = set()  # (既有的上層資料夾, 完整路徑)
        self.touched: set[int] = set()
        self.picked: dict[int, Entry] = {}  # seq → 來源（見 pick）
        self.sources: list[tuple[int, str]] = []  # (seq, 被搬移 / 改名 / 移除的來源路徑)
        self.dest_dirs: list[tuple[int, str]] = []
        self.template_seq = 0
        self.hold = False  # 有不能告訴 agent 的問題（masked：取決於真名；其他：取決於根目錄的長度）；由使用者核准時看
        self.lookup = NameLookup(s, acc.target_id, case_sensitive)
        self.masked_dirs: dict[int, dict[str, Entry]] = {}  # 資料夾 id → {假名: 子資料夾}

    def key(self, rel: str) -> str:
        return rel if self.case_sensitive else rel.lower()

    # ---- 命名空間 -----------------------------------------------------

    def occupied(self, rel: str, ignore: str | None = None) -> bool:
        k = self.key(rel)
        if ignore is not None and k == self.key(ignore):
            return False  # 只改大小寫時，目的地就是自己
        if k in self.created:
            return True
        parts = k.split("/")
        if any("/".join(parts[:i]) in self.vacated for i in range(1, len(parts) + 1)):
            return False
        return bool(self.lookup.find(rel))

    def _child(self, parent: Entry, seg: str) -> Entry | None:
        if self.acc.masked:
            if parent.id not in self.masked_dirs:
                self.masked_dirs[parent.id] = {
                    self.masker.name(self.acc.target_id, c.id, c.kind, c.ext): c
                    for c in self.s.scalars(select(Entry).where(Entry.parent_id == parent.id, Entry.kind == "dir"))}
            return self.masked_dirs[parent.id].get(seg)
        found = self.lookup.children(parent.id, unicodedata.normalize("NFC", seg))
        return next((self.s.get(Entry, i) for i, kind in found if kind == "dir"), None)

    def resolve_dir(self, path: str | None) -> tuple[str, str]:
        """目的資料夾 → (真實 rel_path, 其中既有的最深一層)。可以是既有資料夾，或這份 Plan 前面 mkdir 的資料夾。
        反斜線在 Linux、macOS 上可以是名稱的一部分：先照原樣找，找不到才當成分隔字元。"""
        path = path or ""
        found = self._find_dir(path) or ("\\" in path and self._find_dir(path.replace("\\", "/")))
        if not found:
            raise NotFound(f"找不到目的資料夾：{path}")
        return found

    def _find_dir(self, path: str) -> tuple[str, str] | None:
        segs = [p for p in path.split("/") if p]
        cur: Entry | None = self.s.scalar(
            select(Entry).where(Entry.target_id == self.acc.target_id, Entry.rel_path == ""))
        rel = real = ""
        for seg in segs:
            child = self._child(cur, seg) if cur is not None else None
            if child is not None and self.acc.scope is not None and not self.acc.scope.visible(child.rel_path):
                child = None  # 白名單外的資料夾對這把 key 不存在（D39），與真的不存在回同樣的錯誤
            if child is not None and self.acc.rules is not None and self.acc.rules.excludes(child.rel_path, "dir"):
                child = None  # 剛被排除、還沒重新掃描的資料夾也一樣
            if child is not None:
                cur, rel = child, child.rel_path
                real = rel
                continue
            candidate = _join(rel, unicodedata.normalize("NFC", seg))
            if (self.key(real), self.key(candidate)) in self.planned_dirs:
                cur, rel = None, candidate
                continue
            return None
        return rel, real

    # ---- 單一操作 -----------------------------------------------------

    def pick(self, seq: int, o: PlanOpIn) -> None:
        """找出來源，只做不必讀資料夾內容的檢查。所有操作的來源都找到、確認互不重疊之後，才開始 build。"""
        if o.op == "mkdir":
            return
        if (o.source is None) == (o.source_id is None):
            raise BadRequest(f"{o.op} 需要 source 或 source_id（擇一）")
        e = self.resolve(o.source, o.source_id)
        if e.rel_path == "":
            raise BadRequest("不能對根目錄操作")
        # 先於其他檢查：白名單目錄的上層資料夾看得到，但底下白名單外的狀態（敏感檔、最近修改、hash）不能透露（D39）
        if self.acc.scope is not None and not self.acc.scope.contains(e.rel_path):
            raise Forbidden(SCOPE_DENIED)
        if e.is_sensitive:
            raise Forbidden("敏感檔不能成為 Plan 的操作對象")
        if e.id in self.touched:
            raise BadRequest("同一個項目只能出現在一個操作中")
        self.touched.add(e.id)
        self.sources.append((seq, e.rel_path))
        self.picked[seq] = e

    def _source(self, seq: int) -> Entry:
        e = self.picked[seq]
        if e.kind == "dir" and sensitive_inside(self.s, e):
            raise Forbidden(f"{self._show(e.rel_path)} 內有敏感檔，整個資料夾不能成為 Plan 的操作對象")
        self._check_idle(e)
        return e

    def _check_hashed(self, e: Entry) -> None:
        """永久移除（D42）：每個檔案都要有索引中的 hash，Executor 才能在刪除前比對內容。"""
        if e.kind == "file":
            missing = e.hash_xx is None
        else:
            missing = self.s.scalar(select(Entry.id).where(
                Entry.target_id == self.acc.target_id, Entry.kind == "file", Entry.hash_xx.is_(None),
                under(Entry.rel_path, e.rel_path)).limit(1)) is not None
        if missing:
            raise BadRequest(f"{self._show(e.rel_path)} 有檔案還沒有內容 hash（尚未擷取或擷取失敗），"
                             "不能永久移除；請等擷取完成後再提出，或改用一般 remove")

    def _check_idle(self, e: Entry) -> None:
        """min_idle_minutes：最近被修改過的項目不動（可能有人正在上傳或編輯）；資料夾看整棵子樹的索引。"""
        cutoff = self.cfg.idle_cutoff_ns()
        if cutoff is None:
            return
        latest = e.mtime_ns
        if e.kind == "dir":
            latest = self.s.scalar(select(func.max(Entry.mtime_ns)).where(
                Entry.target_id == self.acc.target_id,
                (Entry.rel_path == e.rel_path) | under(Entry.rel_path, e.rel_path)))
        if latest is not None and latest > cutoff:
            raise BadRequest(f"{self._show(e.rel_path)} 在最近 {self.cfg.min_idle_minutes} 分鐘內有修改，"
                             "可能有人正在使用，暫時不能操作")

    def _check_length(self, rel: str, quarantine: bool = False, shown: str | None = None) -> None:
        """Executor 要操作的完整路徑超過上限時不能執行（path_too_long）。

        只有相對路徑本身就超過時才告訴 agent；剛好多長會超過取決於根目錄，等於說出根目錄有多長（D46）。
        所以替根目錄預留固定的長度，用到這一段就交給使用者核准，不論實際上有沒有超過；真的超過時核准前會列出。"""
        if not PATH_MAX:
            return
        if self.acc.masked:  # 長度取決於真名
            self.hold = self.hold or path_too_long(self.cfg, rel, quarantine)
            return
        used = _operated_bytes(self.cfg, rel, quarantine)
        self.hold = self.hold or used >= PATH_MAX - PATH_MAX // ROOT_RESERVE or path_too_long(self.cfg, rel, quarantine)
        if used >= PATH_MAX:
            where = "移入隔離區後的" if quarantine else "的"
            raise BadRequest(f"{self._show(shown or rel)} {where}完整路徑超過系統上限 {PATH_MAX} 位元組，Executor 無法操作；"
                             "可先改短上層資料夾的名稱")

    def _expect(self, op: PlanOp, e: Entry) -> None:
        op.entry_id, op.kind, op.src_rel_path = e.id, e.kind, e.rel_path
        if e.kind == "file":
            op.expect_size, op.expect_mtime_ns, op.expect_hash = e.size, e.mtime_ns, e.hash_xx
        elif e.kind == "dir":
            op.expect_hash = tree_fingerprint(self.s, e)
        elif e.kind == "symlink":  # 指向哪裡不在索引中，核准時才記下（plan_admin.approve）
            op.expect_size, op.expect_mtime_ns = e.size, e.mtime_ns
            op.seal = {"kind": "symlink", "ino": e.inode}

    def _check_rules(self, dst: str, kind: str, e: Entry | None = None) -> None:
        problem = rule_problem(self.s, self.cfg, self.rules, dst, kind, e)
        if problem is None:
            return
        if self.acc.masked:  # 是否符合規則取決於真名
            self.hold = True
            return
        raise BadRequest(f"{problem}：{dst}")

    def _claim_unchecked(self, dst: str, real: str, src: str | None = None) -> None:
        """masked 且路徑含 agent 自訂的名稱：不管有沒有撞名，結果都一樣。real：dst 上層中既有的最深一層。
        也不記進 created，否則同一份 Plan 的下一個操作會透露撞名。"""
        if self.acc.scope is not None and not self.acc.scope.contains(real):
            raise Forbidden(SCOPE_DENIED)
        if src is not None:
            self.vacated.add(self.key(src))

    def _claim_masked_move(self, dst: str, real: str, e: Entry, replace: PlanOp | None) -> None:
        """masked 搬進既有資料夾：撞名等於告訴 agent 裡面有同名的項目，所以不回報，改由使用者在核准前看到。"""
        self._claim_unchecked(dst, real, src=e.rel_path)
        if replace is not None and self.occupied(dst):
            try:
                self._replace(dst, replace, e)
            except (BadRequest, Forbidden):
                pass  # 不能取代：核准前會列出「目的地已存在」
        self.created.add(self.key(dst))

    def _claim(self, dst: str, src: str | None = None, replace: tuple[PlanOp, Entry] | None = None) -> None:
        if self.acc.scope is not None and not self.acc.scope.contains(dst):
            # 先於「目的地已存在」檢查：否則可以從錯誤訊息推出白名單外有哪些名稱（D39）
            raise Forbidden(SCOPE_DENIED)
        if self.occupied(dst, ignore=src):
            if replace is None:
                raise BadRequest(f"目的地已存在或與其他操作衝突：{self._show(dst)}"
                                 "（要取代既有檔案請設 replace: true，需要移除權限與可取代規則）")
            self._replace(dst, *replace)
        if src is not None:
            self.vacated.add(self.key(src))
        self.created.add(self.key(dst))

    def _replace(self, dst: str, op: PlanOp, src: Entry) -> None:
        """目的地上的既有檔案可以被取代嗎（D25）？可以就記下它與前置條件。"""
        if self.key(dst) in self.created:
            raise BadRequest(f"目的地與同一份 Plan 的其他操作衝突：{self._show(dst)}")
        if not self.acc.perms.suggest_only and not self.acc.perms.allows("remove"):
            raise Forbidden("取代既有檔案等同移除，需要移除權限")
        old = next((self.s.get(Entry, i) for i in self.lookup.find(dst)), None)
        if old is None or old.kind != "file" or src.kind != "file":
            raise BadRequest(f"只能以檔案取代檔案：{self._show(dst)}")
        if old.is_sensitive:
            raise Forbidden("敏感檔不能被取代")
        self._check_idle(old)
        if old.id in self.touched:
            raise BadRequest("要被取代的檔案也在同一份 Plan 的其他操作中")
        # 部分 hash 只取樣三段，相同不代表內容相同。xxh3 可以刻意做出相同的值：有 SHA-256 時也要相同；
        # 沒有時只是初步篩選，Executor 取代前（或匯出腳本時）會逐位元組比對
        identical = (self.cfg.replace_identical and old.hash_xx and old.hash_xx == src.hash_xx
                     and not old.hash_partial and not src.hash_partial
                     and (None in (old.hash_sha256, src.hash_sha256) or old.hash_sha256 == src.hash_sha256))
        if not identical and not replace_allowed(self.cfg, self.rules, old):
            raise BadRequest(f"目的地的既有檔案不在可取代規則內，不能取代：{self._show(dst)}")
        if not self.acc.masked:  # masked：之後的操作或移除上限不能透露有沒有取代，改在核准前檢查
            self.touched.add(old.id)
            self.removal += 1
        op.replace_entry_id, op.replace_size, op.replace_mtime_ns, op.replace_hash = (
            old.id, old.size, old.mtime_ns, old.hash_xx)

    def _show(self, rel: str) -> str:
        return "(masked)" if self.acc.masked else rel

    def _template_values(self, e: Entry) -> dict:
        self.template_seq += 1
        return template_values(self.s, e, self.template_seq)

    def build(self, seq: int, o: PlanOpIn) -> _Built:
        op = PlanOp(seq=seq, op=o.op, status="pending")
        if o.op == "mkdir":
            parent, real = self.resolve_dir(o.dest_dir)
            self.dest_dirs.append((seq, real if self.acc.masked else parent))
            dst = _join(parent, validate_name(o.name))
            self._check_length(dst)
            if self.acc.masked:
                self._claim_unchecked(dst, real)
            else:
                self._claim(dst)
            self._check_rules(dst, "dir")
            self.planned_dirs.add((self.key(real), self.key(dst)))
            op.kind, op.dst_rel_path = "dir", dst
            return _Built(op, {"dest": dst if not self.acc.masked else _join(o.dest_dir or "", o.name)})

        e = self._source(seq)
        self._expect(op, e)
        self._check_length(e.rel_path)
        if o.op == "remove":
            self.removal += tree_files(self.s, e)[0] if e.kind == "dir" else 1
            op.permanent = o.permanent
            self._check_length(e.rel_path, quarantine=True)
            if o.permanent:
                self._check_hashed(e)
                if e.kind == "dir":  # 刪除前逐檔比對 hash，底下每個檔案都要開得起來
                    self._check_length(deepest(self.s, e), shown=e.rel_path)
            return _Built(op, {"permanent": True} if o.permanent else {})
        unchecked: str | None = None  # masked 且目的地含自訂名稱：既有的上層資料夾（見 _claim_unchecked）
        if o.op == "move":
            if o.dest_dir is None:
                raise BadRequest("move 需要 dest_dir（目的資料夾；根目錄請明確填空字串）")
            dest, real = self.resolve_dir(o.dest_dir)
            if self.acc.masked and o.replace and not self.acc.perms.suggest_only \
                    and not self.acc.perms.allows("remove"):  # 先拒絕：等撞名才檢查，等於透露有同名的檔案
                raise Forbidden("取代既有檔案等同移除，需要移除權限")
            if self.acc.masked and dest != real:
                unchecked = real
            elif self.key(dest) == self.key(_parent(e.rel_path)):
                raise BadRequest(f"{self._show(e.rel_path)} 已經在目的資料夾中")
            known = real if self.acc.masked else dest
            if self.key(known) == self.key(e.rel_path) or self.key(known).startswith(self.key(e.rel_path) + "/"):
                raise BadRequest("不能把資料夾搬進它自己底下")
            self.dest_dirs.append((seq, known))
            dst = _join(dest, e.name)
            display = {"dest_dir": dest if not self.acc.masked else o.dest_dir}
        else:  # rename
            if o.template:
                values = self._template_values(e)
                if self.acc.masked:
                    if o.replace:
                        raise BadRequest("masked 模式的 rename 不能使用 replace")
                    # 只檢查與真名無關的部分；真名代入後的問題在核准前告訴使用者
                    shown = validate_name(render_hidden(o.template, values, e), masked=True)
                    # 副檔名在 masked 下看得到：最後一個點之後（含用點填滿寬度，真名較長時點會消失）不能有真名
                    if e.kind == "file" and ("." in shown and HIDDEN_NAME in shown.rpartition(".")[2]
                                             or re.search(r"\{(?:name|ext|parent):\.[<>^=]", o.template)):
                        raise BadRequest("masked 模式的樣板在最後一個點之後不能有 name、parent，請以 {ext} 結尾")
                    new = unicodedata.normalize("NFC", render_template(o.template, values))
                    unchecked = _parent(e.rel_path)
                else:
                    new = validate_name(render_template(o.template, values))
                op.rename_template = o.template
                display = {"template": o.template}
            elif self.acc.masked:
                raise BadRequest("masked 模式的 rename 只能使用 template")
            else:
                new = validate_name(o.name)
                display = {"new_name": new}
            if new == e.name and not self.acc.masked:
                raise BadRequest(f"{self._show(e.rel_path)} 的名稱沒有改變")
            dst = _join(_parent(e.rel_path), new)
            if not self.acc.masked:
                display["dest"] = dst
        self._check_length(dst)
        if unchecked is not None:
            self._claim_unchecked(dst, unchecked, src=e.rel_path)
        elif self.acc.masked:
            self._claim_masked_move(dst, real, e, op if o.replace else None)
        else:
            self._claim(dst, src=e.rel_path, replace=(op, e) if o.replace else None)
        self._check_rules(dst, e.kind, e)
        if op.replace_entry_id is not None:
            self._check_length(dst, quarantine=True)
        op.dst_rel_path = dst
        if op.replace_entry_id is not None and not self.acc.masked:
            display["replace"] = True
        return _Built(op, display)

    def check_overlap(self) -> None:
        """來源之間、以及（build 之後）目的資料夾與來源之間，不能有上下層關係（語意會變得不明確）。"""
        srcs = {self.key(p): seq for seq, p in self.sources}
        for seq, path in self.sources + self.dest_dirs:
            above = _parent(self.key(path))
            while above:
                if above in srcs:
                    raise BadRequest(f"第 {srcs[above]}、{seq} 個操作：同一份 Plan 不能同時操作某個資料夾與它底下的項目"
                                     "（含把它當目的地）")
                above = _parent(above)
        for seq, d in self.dest_dirs:
            if (s_seq := srcs.get(self.key(d))) is not None:
                raise BadRequest(f"第 {s_seq}、{seq} 個操作：目的資料夾本身也在這份 Plan 中被搬移、改名或移除")


@contextmanager
def _numbered(seq: int, o: PlanOpIn) -> Iterator[None]:
    try:
        yield
    except (BadRequest, NotFound, Forbidden) as exc:
        raise type(exc)(f"第 {seq} 個操作（{o.op}）：{exc}") from exc


def _check_dest_size(ops: list[PlanOpIn]) -> None:
    """目的地的長度與層數。只看 agent 自己寫的內容，masked 也能照實回報。"""
    total = 0
    for i, o in enumerate(ops, start=1):
        dest = o.dest_dir or ""
        total += len(dest) + len(o.name or "")
        with _numbered(i, o):
            if len(dest) > MAX_DEST_CHARS:
                raise BadRequest(f"目的資料夾的路徑不能超過 {MAX_DEST_CHARS} 個字元")
            if sum(1 for p in re.split(r"[/\\]", dest) if p) > DEFAULT_MAX_DEPTH:
                raise BadRequest(f"目的資料夾不能超過 {DEFAULT_MAX_DEPTH} 層")
    if total > MAX_TOTAL_DEST_CHARS:
        raise BadRequest(f"目的地路徑合計不能超過 {MAX_TOTAL_DEST_CHARS} 個字元；請分成多份 Plan")


_running: Counter[int | None] = Counter()
_running_lock = threading.Lock()


@contextmanager
def _slot(key_id: int | None) -> Iterator[None]:
    """同一把 key 同時處理的提案數。超過就請它稍後再試，不排隊：等待的請求會一直佔用資料庫連線。"""
    with _running_lock:
        if _running[key_id] >= MAX_RUNNING:
            raise TooManyRequests(f"這把 API key 已有 {MAX_RUNNING} 份計畫正在處理，請等前面的回應後再提出")
        _running[key_id] += 1
    try:
        yield
    finally:
        with _running_lock:
            _running[key_id] -= 1
            if not _running[key_id]:
                del _running[key_id]


def _check_quota(s: Session, ctx: AuthContext, target_id: int, new_ops: int) -> None:
    """這把 key 還能不能提出計畫。沒有上限的話，確認視窗會一直跳出來，重要的計畫也會埋在其中。"""
    mine = select(func.count()).select_from(Plan).where(Plan.api_key_id == ctx.key_id)
    if s.scalar(mine.where(Plan.target_id == target_id, Plan.status == "pending_approval")) >= MAX_PENDING:
        raise TooManyRequests(f"這個 target 已有 {MAX_PENDING} 份你提出的計畫在等使用者決定；"
                              "請使用者先核准或拒絕，再提出新的")
    now = datetime.now(UTC)
    for period, limit in PLAN_LIMITS:
        if s.scalar(mine.where(Plan.created_at >= now - period)) >= limit:
            raise TooManyRequests(f"這把 API key 提出的計畫已達上限（{period.total_seconds() / 60:g} 分鐘 {limit} 份），"
                                  f"請稍後再試；一份計畫最多可以放 {MAX_OPS} 個操作")
    used = s.scalar(select(func.count()).select_from(PlanOp).join(Plan, Plan.id == PlanOp.plan_id).where(
        Plan.api_key_id == ctx.key_id, Plan.created_at >= now - timedelta(days=1)))
    if used + new_ops > MAX_DAILY_OPS:
        raise TooManyRequests(f"這把 API key 一天內提出的操作數已達上限（{MAX_DAILY_OPS} 個），請稍後再試")


def propose(s: Session, ctx: AuthContext, acc: TargetAccess, masker: Masker, title: str, rationale: str | None,
            ops: list[PlanOpIn], display_paths: Callable[[list[Entry]], dict[int, str]],
            resolve: Callable[[str | None, int | None], Entry]) -> dict:
    if not title or len(title) > 200:
        raise BadRequest("title 必填，且不超過 200 字")
    if rationale and len(rationale) > 2000:
        raise BadRequest("rationale 不超過 2000 字")
    if not 1 <= len(ops) <= MAX_OPS:
        raise BadRequest(f"操作數需介於 1 ~ {MAX_OPS}")
    _check_dest_size(ops)
    disallowed = {o.op for o in ops if not acc.perms.allows(o.op)}
    if any(o.permanent for o in ops):
        if any(o.permanent and o.op != "remove" for o in ops):
            raise BadRequest("permanent 只能用在 remove")
        if acc.perms.remove != "permanent":
            # 只能提建議的 key 也不行：匯出的腳本只做安全移除，不能讓人以為會真的刪除
            disallowed.add("permanent remove")
    if disallowed:
        raise Forbidden(f"目前的權限（{acc.perms.describe()}）不允許：{', '.join(sorted(disallowed))}")
    _check_quota(s, ctx, acc.target_id, len(ops))
    with _slot(ctx.key_id):
        return _propose(s, ctx, acc, masker, title, rationale, ops, display_paths, resolve)


def _propose(s: Session, ctx: AuthContext, acc: TargetAccess, masker: Masker, title: str, rationale: str | None,
             ops: list[PlanOpIn], display_paths: Callable[[list[Entry]], dict[int, str]],
             resolve: Callable[[str | None, int | None], Entry]) -> dict:
    target = s.get(ScanTarget, acc.target_id)
    cfg = target_config(target)
    builder = PlanBuilder(s, acc, masker, target.case_sensitive, resolve, cfg)
    for i, o in enumerate(ops, start=1):
        with _numbered(i, o):
            builder.pick(i, o)
    builder.check_overlap()
    built = []
    for i, o in enumerate(ops, start=1):
        with _numbered(i, o):
            built.append(builder.build(i, o))
    builder.check_overlap()
    if acc.scope is not None:  # D39：來源與目的地都要在白名單內（上層資料夾只能瀏覽，不能當來源或目的地）
        for b in built:
            for rel in (b.op.src_rel_path, b.op.dst_rel_path):
                if rel is not None and not acc.scope.contains(rel):
                    raise Forbidden(f"第 {b.op.seq} 個操作（{b.op.op}）：{SCOPE_DENIED}")
    if builder.removal > cfg.max_remove_per_plan:
        raise BadRequest(f"這份 Plan 會移入隔離區 {builder.removal} 個檔案（移除 + 取代），"
                         f"超過上限 {cfg.max_remove_per_plan}；請分成多份 Plan")

    # masked 的目的地沒有在提出時檢查，也不能自動執行：狀態與執行成敗同樣會透露有沒有猜中、有沒有同名的項目
    unchecked = acc.masked and any(o.op != "remove" for o in ops)
    if acc.perms.suggest_only:
        status = "suggested"
    elif unchecked or builder.hold or any(b.op.permanent for b in built):  # 不受 ask_before_run 影響（D42、D55）
        status = "pending_approval"
    elif asks_before_run(target) and (
            not target.auto_approve_organize or any(b.op.op == "remove" or b.op.replace_entry_id for b in built)):
        status = "pending_approval"
    else:
        status = "approved"
        # 沒有人會看到確認畫面：資料夾裡有索引以外的檔案（不在 max_remove_per_plan 的數量內）或無法確認時，改由使用者
        # 核准。原因與數量不告訴 agent
        found, complete = unindexed_files(s, target, [b.op for b in built], UNINDEXED_SECONDS, os_junk=False)
        if found or not complete:
            status = "pending_approval"
    # 計算過程可能很久，期間別的請求也可能提出計畫：鎖住這把 key 再算一次。不改變內容的 UPDATE：SQLite 因此取得
    # 寫入鎖，PostgreSQL 只鎖住這把 key
    s.execute(update(ApiKey).where(ApiKey.id == ctx.key_id).values(name=ApiKey.name)
              .execution_options(synchronize_session=False))
    try:
        _check_quota(s, ctx, acc.target_id, len(ops))
    except TooManyRequests:
        s.rollback()
        raise
    plan = Plan(
        target_id=acc.target_id, api_key_id=ctx.key_id, caller=ctx.caller, mode_at_submit=acc.op_mode,
        rename_at_submit=acc.perms.rename, remove_at_submit=acc.perms.remove,
        display_at_submit=acc.display_mode, title=title, rationale=rationale, status=status,
    )
    s.add(plan)
    s.flush()
    for b in built:
        b.op.plan_id = plan.id
        s.add(b.op)
    if status == "approved":
        notify_work(s)
    s.commit()
    return plan_view(s, plan, acc, masker, display_paths, extra={b.op.seq: b.display for b in built})


def _next_step(status: str, plan_id: int, permanent: bool, phrase: str | None, unchecked: bool = False,
               masked: bool = False) -> str:
    """phrase：含永久移除時，使用者核准要輸入的確認字串；None＝不能告訴這把 key。unchecked：masked 且含自訂名稱。"""
    typed = f"，並輸入「{phrase}」確認永久刪除（無法復原）" if phrase else "，並輸入畫面上的確認字串"
    if masked and phrase:
        typed += "；實際字串以核准時顯示的為準"
    note = "。masked 模式提出時不檢查新名稱是否撞名或不合法，使用者核准前才會看到" if unchecked else ""
    command = f"在 FileAtlas 命令列執行 `fileatlas plan approve {plan_id}`"
    how = f"含永久刪除，使用者要{command}{typed}" if permanent else (
        f"使用者要在電腦上跳出的 FileAtlas 確認視窗按「同意執行」；沒有跳出視窗時，{command}，或用 `fileatlas plan watch` 逐份決定")
    steps = {
        "suggested": f"observe 模式：請使用者以 `fileatlas plan export {plan_id}` 匯出腳本，檢查後自行執行{note}",
        "pending_approval": f"還沒有核准，檔案都沒有改動。{how}。只有使用者能核准，在聊天中回覆同意不算{note}",
        "approved": "已核准（或使用者設定不用逐份核准），幾秒後執行；用 get_plan 確認結果",
    }
    return steps.get(status, "")


def plan_view(s: Session, plan: Plan, acc: TargetAccess, masker: Masker,
              display_paths: Callable[[list[Entry]], dict[int, str]], extra: dict | None = None) -> dict:
    ops = list(s.scalars(select(PlanOp).where(PlanOp.plan_id == plan.id).order_by(PlanOp.seq)))
    # 項目移除後，SQLite 會把 id 給別的項目用（可能在別的 target）：路徑與這一步對不上的不是原本的項目
    paths_of: dict[int, set[str | None]] = {}
    for o in ops:
        if o.entry_id:
            paths_of.setdefault(o.entry_id, set()).update((o.src_rel_path, o.dst_rel_path))
    entries = {e.id: e for e in s.scalars(select(Entry).where(
        Entry.target_id == acc.target_id, Entry.id.in_(paths_of))) if e.rel_path in paths_of[e.id]}
    paths = display_paths(list(entries.values()))
    items = []
    for o in ops:
        item = {"seq": o.seq, "op": o.op, "status": o.status}  # cancelled：使用者核准時取消，不會執行（D64）
        if o.entry_id:
            e = entries.get(o.entry_id)
            if acc.masked:
                item["source"] = paths[e.id] if e else masker.name(acc.target_id, o.entry_id, o.kind, "")
            else:
                item["source"] = o.src_rel_path
        if not acc.masked and o.dst_rel_path and o.op != "remove":
            item["dest"] = o.dst_rel_path
        if extra and o.seq in extra:
            item.update(extra[o.seq])
        if o.permanent:
            item["permanent"] = True
        if o.replace_entry_id is not None and not acc.masked:  # 目的地的舊檔會移入隔離區（D25）；masked 會透露撞名
            item["replace"] = True
        if o.error:
            item["error"] = acc.public_text(o.error) if not acc.masked else "(masked)"
        items.append(item)
    # 資料夾已不在這把 key 的白名單內（白名單縮小）：目前的檔案數不能再讓它看到
    in_scope = acc.scope is None or all(acc.scope.contains(r) for o in ops for r in (o.src_rel_path, o.dst_rel_path) if r)
    permanent = permanent_summary(s, ops) if in_scope and any(o.permanent for o in ops) else None
    # 與核准時要輸入的字串同一個來源（D42）；門檻用 DB 中的設定副本。masked：取代的檔案數會透露撞名，不計入
    counted = [o for o in ops if o.replace_entry_id is None] if acc.masked else ops
    phrase = required_phrase(s, counted, target_config(s.get(ScanTarget, plan.target_id))) if permanent else None
    next_step = _next_step(plan.status, plan.id, any(o.permanent for o in ops), phrase,
                           acc.masked and any(o.op in ("mkdir", "rename") for o in ops), acc.masked)
    if n := sum(o.status == "cancelled" for o in ops):  # 只看 succeeded 會以為全部做完了
        next_step = "。".join(filter(None, [next_step, f"使用者核准時取消了 {n} 個操作（status 為 cancelled），那些不會執行；"
                                                   "請告訴使用者哪些沒有做，不要自行重新提出"]))
    view = {
        "plan_id": plan.id, "status": plan.status, "title": plan.title, "rationale": plan.rationale,
        "mode": plan.mode_at_submit, "created": dt_to_iso(plan.created_at),
        "next_step": next_step,
        "ops": items, "count": len(items),
    }
    if permanent:
        view["permanent_files"] = permanent.files
        view["approval_phrase"] = phrase
    return view


def own_plan(s: Session, ctx: AuthContext, acc: TargetAccess, plan_id: int) -> Plan:
    plan = s.get(Plan, plan_id) if is_db_id(plan_id) else None
    # API key 只能看自己提交的 Plan：別的 key 可能是 clear 模式，標題 / 理由含真實名稱。
    # 網頁帳號（唯讀，D30）可以看這個 target 的全部；masked 時由呼叫端遮掉標題與理由
    if plan is None or plan.target_id != acc.target_id or (ctx.web_user_id is None and plan.api_key_id != ctx.key_id):
        raise NotFound(Message("server.plan_not_found", id=plan_id))
    return plan
