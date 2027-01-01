"""AtlasService：所有查詢與操作的唯一入口（REST、MCP 都只是轉接）。

每次呼叫：驗證 API key → 解析 target 與生效模式 → 執行 → 遮罩（masked）→ 估算 token → 寫 audit_log。
驗證失敗、權限不足、參數錯誤也都會寫 audit。
"""

from __future__ import annotations

import hashlib
import inspect
import json
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from itertools import islice

from pydantic import ValidationError
from sqlalchemy import (
    Integer, Numeric, and_, case, cast, desc, false, func, literal_column, not_, or_, select, true, update,
)
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.attributes import set_committed_value

from fileatlas.config import FullScanPolicy, WebConfig
from fileatlas.extractors.plugins.mime import guess_by_extension
from fileatlas.i18n import Message
from fileatlas.metrics import TOOL_CALLS
from fileatlas.platform.names import storable
from fileatlas.services import freshness, plans
from fileatlas.services.auth import AuthContext, TargetAccess, authenticate, effective_access
from fileatlas.services.errors import BadRequest, Forbidden, NotFound, ServiceError, TooManyRequests, Unauthorized
from fileatlas.services.masking import Masker, filter_features, visible_ext
from fileatlas.services.plans import PlanOpIn
from fileatlas.services import webauth
from fileatlas.services.shaping import (
    clamp_int,
    clamp_limit,
    cursor_int,
    cursor_text,
    decode_cursor,
    dt_to_iso,
    dt_to_ns,
    encode_cursor,
    estimate_tokens,
    is_db_id,
    ns_to_iso,
    parse_iso,
)
from fileatlas.store.models import (
    ApiKey,
    AuditLog,
    Entry,
    EntryHistory,
    EntryTag,
    Feature,
    Plan,
    PlanOp,
    ScanError,
    ScanRun,
    ScanTarget,
    WebUser,
    pending_content,
    utcnow,
)
from fileatlas.store.paths import under
from fileatlas.store.tree import bounded_sum
from fileatlas.store import search
from fileatlas.surveyor.current_rules import CurrentRules
from fileatlas.surveyor.lease import worker_running
from fileatlas.surveyor.queue import SCAN_MODES, describe, enqueue

AUDIT_PARAM_MAX = 2000  # audit 中單一文字的最大長度
AUDIT_TOTAL_MAX = 20_000  # audit 中一次呼叫的所有參數合計約保留多少字（計畫的完整內容另存在 plan_ops）
DENIED_WINDOW = 3600  # 沒有通過驗證的呼叫，同一種在這段時間（秒）內只留一筆 audit，記下次數
SMALL_FILE = 64  # 這個大小以內的檔案，內容 hash 等於內容：可以直接反推（xxh3 在 16 bytes 以內）或逐一嘗試
MAX_QUERY_CHARS = 255  # 搜尋條件的長度上限（檔名最長也是 255）；查詢成本隨長度增加
MAX_TREE_NODES = 2000  # get_tree 一次最多回傳幾個節點
# 每把 key、每個網頁帳號的內文搜尋次數上限。搜尋只回答「有沒有這段文字」，但不限次數就能一個字一個字試出整份內容
TEXT_SEARCH_LIMITS = ((timedelta(minutes=10), 30), (timedelta(days=1), 300))
# 網頁介面（D30）只能呼叫這些唯讀 tool；提出 Plan、觸發掃描一律拒絕
WEB_TOOLS = frozenset({
    "whoami", "list_targets", "get_tree", "search_files", "get_file_info", "find_duplicates", "get_changes",
    "get_stats", "get_scan_status", "get_plan", "list_plans",
})
# 結果來自索引的 tool：回傳的最前面附上資料時間與過期警告（D62）。list_targets 是每個資料夾各一份；
# 新增查詢 tool 時要放進來，由測試檢查
INDEXED_TOOLS = frozenset({
    "get_tree", "search_files", "get_file_info", "find_duplicates", "get_changes", "get_stats", "get_scan_status",
    "propose_plan",
})


def _renamed(h: EntryHistory) -> bool:
    """搬移紀錄其實是改名：仍在同一個資料夾。"""
    return (h.change_type == "moved" and h.old_rel_path is not None and h.new_rel_path is not None
            and h.old_rel_path.rpartition("/")[0] == h.new_rel_path.rpartition("/")[0])


@dataclass(slots=True)
class _Denied:
    """同一種沒有通過驗證的呼叫：這段時間內的次數，與記錄它的那一筆 audit。"""

    start: float
    count: int = 0
    written: int = 0
    row_id: int | None = None


@dataclass(slots=True)
class _Call:
    s: Session
    ctx: AuthContext
    # masked 的路徑解析：(資料夾 id, 種類, 副檔名) → {假名: entry id}。一次呼叫可能有上千個路徑指向同一個資料夾
    pseudonyms: dict[tuple[int, str, str], dict[str, int]] = field(default_factory=dict)
    audit_id: int | None = None  # 執行前就先寫入的 audit 紀錄（內文搜尋），結束時補上結果
    # 判斷索引新不新（D62）要用的：這次查詢的 target、資料夾，以及結果會不會受還沒讀內容的檔案影響
    acc: TargetAccess | None = None
    folder: str | None = None
    content: list | None = None  # Entry 的條件；None 表示這次查詢用不到檔案內容
    cron: str = ""


def _audit_params(v: object, left: list[int]) -> object:
    """要寫進 audit 的參數：文字與整體大小都有上限，超過的部分以「…」表示。left[0] 是剩餘的字數。"""
    if hasattr(v, "model_dump"):
        v = v.model_dump(exclude_none=True)
    left[0] -= 1
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if left[0] <= 0:
                out["…"] = f"其餘 {len(v) - len(out)} 項省略"
                break
            out[_audit_params(k, left)] = _audit_params(x, left)
        return out
    if isinstance(v, (list, tuple)):
        items = []
        for x in v:
            if left[0] <= 0:
                items.append(f"…其餘 {len(v) - len(items)} 項省略")
                break
            items.append(_audit_params(x, left))
        return items
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int) and v.bit_length() > 63:  # 整數可以有幾千位；超出資料庫範圍的不會是有效的值
        return "（超出範圍的整數）"
    if isinstance(v, (int, float)):
        left[0] -= len(str(v))
        return v
    text = storable(str(v), AUDIT_PARAM_MAX)
    left[0] -= len(text)
    return text


class AtlasService:
    def __init__(self, sf: sessionmaker[Session], masker: Masker, web: WebConfig | None = None) -> None:
        self._sf = sf
        self._masker = masker
        self.web = web or WebConfig()
        self._logins = webauth.LoginLimiter()
        self._rules = CurrentRules()
        self._denied: dict[tuple, _Denied] = {}
        self._denied_lock = threading.Lock()
        self.on_activity: Callable[[], None] | None = None  # 臨時模式（D37）：每次通過驗證的 REST／MCP 呼叫與網頁操作
        # 由 agent 自己啟動的 MCP（D52）：服務沒有執行時拒絕查詢；None 表示本身就是服務，不用檢查
        self.service_running: Callable[[Session], bool] | None = None
        self._tools: dict[str, Callable[..., dict]] = {
            "whoami": self._whoami,
            "list_targets": self._list_targets,
            "get_tree": self._get_tree,
            "search_files": self._search_files,
            "get_file_info": self._get_file_info,
            "find_duplicates": self._find_duplicates,
            "get_changes": self._get_changes,
            "get_stats": self._get_stats,
            "get_scan_status": self._get_scan_status,
            "trigger_scan": self._trigger_scan,
            "propose_plan": self._propose_plan,
            "get_plan": self._get_plan,
            "list_plans": self._list_plans,
        }

    @property
    def tool_names(self) -> list[str]:
        """REST / MCP 提供的 tool（whoami 只給網頁介面用）。"""
        return [t for t in self._tools if t != "whoami"]

    # ---- 入口 ---------------------------------------------------------

    def invoke(self, tool: str, api_key: str | None, interface: str, **params) -> dict:
        """interface="web" 時 api_key 是網頁登入 session 的 token。"""
        t0 = time.perf_counter()
        ctx: AuthContext | None = None
        call: _Call | None = None
        status, error, result = "ok", None, None
        revoked: Unauthorized | None = None
        try:
            fn = self._tools.get(tool)
            if fn is None:
                raise NotFound(f"沒有這個 tool：{tool}")
            with self._sf() as s:
                if interface == "web":
                    ctx = webauth.authenticate_session(s, self.web, api_key)
                    if self.on_activity is not None:  # 使用者還在看網頁時不結束：之後登入會失效，要重新開啟
                        self.on_activity()
                    if tool not in WEB_TOOLS:
                        raise Forbidden(Message("server.web_read_only"))
                else:
                    ctx = authenticate(s, api_key, interface)
                    if self.on_activity is not None:
                        self.on_activity()
                    if self.service_running is not None and not self.service_running(s):
                        raise Forbidden(Message("server.service_off"))
                call = _Call(s, ctx)
                try:
                    inspect.signature(fn).bind(call, **params)
                except TypeError as exc:
                    raise BadRequest(Message("server.bad_params", error=exc)) from exc
                try:
                    result = fn(call, **params)
                except NotFound as exc:
                    if tool in INDEXED_TOOLS and call.acc is not None:
                        # 只看 target 的掃描狀態，不看路徑：白名單外與真的不存在仍是同樣的回應
                        call.folder = call.content = None
                        exc.index = self._index(call)
                    raise
                if tool in INDEXED_TOOLS:
                    result = {"index": self._index(call)} | result  # 放最前面；結果都組好之後才判斷
            result["estimated_tokens"] = estimate_tokens(result)
            return result
        except ServiceError as exc:
            status, error = exc.status, str(exc)
            if isinstance(exc, Unauthorized):
                revoked = exc
            raise
        except Exception as exc:
            status, error = "error", f"{type(exc).__name__}: {exc}"
            raise
        finally:
            if revoked is not None:
                self._audit_denied(tool, interface, params, revoked, t0)
            else:
                self._audit(tool, ctx, interface, params, result, status, error, t0,
                            row_id=call.audit_id if call else None)

    def _audit_denied(self, tool: str, interface: str, params: dict, exc: Unauthorized, t0: float) -> None:
        """沒有有效 key 的人也能寫入這張表：不留他送來的內容，同一種呼叫也只留一筆，在 attempts 記下至少幾次。
        次數加倍時才更新，寫入量不會隨呼叫次數增加。撤銷或停用的 key 認得出是哪一把，保留第一次的參數。"""
        key, now = (tool, interface, exc.key_id, str(exc)), time.monotonic()
        with self._denied_lock:
            d = self._denied.get(key)
            if d is None or now - d.start >= DENIED_WINDOW:
                d = self._denied[key] = _Denied(now)
            d.count += 1
            if d.written and (d.row_id is None or d.count < 2 * d.written):
                TOOL_CALLS.labels(tool, interface, exc.status).inc()
                return
            d.written = count = d.count
        kept = params if exc.key_id is not None else {}
        try:
            d.row_id = self._audit(tool, None, interface, kept | ({"attempts": count} if count > 1 else {}), None,
                                   exc.status, str(exc), t0, caller=exc.caller, key_id=exc.key_id, row_id=d.row_id)
        except Exception:
            d.written = 0  # 沒有寫成功：下一次再試
            raise

    # ---- 網頁登入（D30）-------------------------------------------------

    def web_login(self, name: str, password: str, source: str | None = None, forwarded: bool = False,
                  browser: str | None = None) -> tuple[str, dict]:
        """帳密登入，回傳 (session token, 帳號資訊)。成功與失敗都寫 audit；來源失敗過多（見 webauth.LoginLimiter）
        或超過同時處理的數量時不處理也不記。browser：web_remember 之前給這個瀏覽器的值。"""
        known = False
        if browser:
            with self._sf() as s:
                known = webauth.is_known_browser(s, name, browser)
        limits = ({"browser:" + hashlib.sha256(browser.encode()).hexdigest(): self.web.max_failed_logins} if known
                  else webauth.login_limits(self.web, source, forwarded))
        limit = self.web.max_failed_logins * webauth.ACCOUNT_FACTOR
        with self._logins.attempt(self.web, limits), webauth.login_slot():
            return self._web_login("web.login", name,
                                   lambda s: webauth.login(s, self.web, name, password, limit, known), source)

    def web_remember(self, name: str, browser: str | None) -> str:
        """登入成功後要記在瀏覽器的值，見 webauth.remember_browser。"""
        with self._sf() as s:
            return webauth.remember_browser(s, name, browser)

    def end_web_sessions(self) -> None:
        """服務啟動時呼叫：停止期間，其他程式可能佔用同一個埠而收到瀏覽器送出的登入資料。"""
        with self._sf() as s:
            webauth.revoke_all_sessions(s)

    def web_open(self, ticket: str) -> str:
        """設定 App 的一次性連結登入（D60），回傳 session token。成功與失敗都寫 audit。"""
        return self._web_login("web.open", webauth.LOCAL_USER, lambda s: webauth.redeem_ticket(s, ticket))[0]

    def web_proof(self, ticket_id: int, nonce: str, port: int, host: str = "127.0.0.1") -> str | None:
        """讓設定 App 確認這個位址與埠上的是本機的 FileAtlas（D60）；不回傳任何索引內容，不寫 audit。"""
        with self._sf() as s:
            return webauth.prove_ticket(s, ticket_id, nonce, port, host)

    def _web_login(self, tool: str, name: str, login: Callable[[Session], tuple[str, WebUser]],
                   source: str | None = None) -> tuple[str, dict]:
        t0 = time.perf_counter()
        status, error = "ok", None
        try:
            with self._sf() as s:
                token, user = login(s)
                return token, {"user": user.name, "display": user.display_mode}
        except ServiceError as exc:
            status, error = exc.status, str(exc)
            raise
        finally:
            self._audit(tool, None, "web", {"user": name} | ({"source": source} if source else {}), None, status, error, t0, caller=name or None)

    def web_logout(self, token: str | None) -> None:
        t0 = time.perf_counter()
        with self._sf() as s:
            try:
                caller = webauth.authenticate_session(s, self.web, token).caller
            except ServiceError:
                caller = None
            webauth.logout(s, token)
        self._audit("web.logout", None, "web", {}, None, "ok", None, t0, caller=caller)

    def key_error(self, api_key: str | None, tool: str, interface: str) -> ServiceError | None:
        """HTTP 入口在讀取請求內容之前呼叫：key 有效時為 None；拒絕時和一般呼叫一樣寫 audit。

        停用中的 key 也是 None，由 invoke 拒絕：它可以重新啟用，agent 要留在連線中並看到原因。"""
        with self._sf() as s:
            try:
                authenticate(s, api_key, interface)
                return None
            except Unauthorized as exc:
                if exc.key_id is not None and s.get(ApiKey, exc.key_id).revoked_at is None:
                    return None
        try:
            self.invoke(tool, api_key, interface)
        except ServiceError as exc:
            return exc
        return None

    def can_read_all_metrics(self, api_key: str | None) -> bool:
        """/metrics 含每個 target 的名稱與大小：只給能看全部 target 的 key。"""
        with self._sf() as s:
            try:
                ctx = authenticate(s, api_key, "rest")
            except Unauthorized:
                return False
        return ctx.allowed_targets is None and ctx.scope is None

    def _audit(self, tool, ctx, interface, params, result, status, error, t0, caller=None,  # noqa: ANN001
               key_id=None, row_id=None) -> int:  # noqa: ANN001
        clean = _audit_params(params, [AUDIT_TOTAL_MAX])
        TOOL_CALLS.labels(tool, interface, status).inc()
        with self._sf() as s:
            values = dict(
                api_key_id=ctx.key_id if ctx else key_id, caller=ctx.caller if ctx else caller and storable(caller[:100]),
                interface=interface, tool=tool, params=clean,
                result_count=result.get("count") if result else None,
                est_tokens=result.get("estimated_tokens") if result else None,
                duration_ms=int((time.perf_counter() - t0) * 1000), status=status,
                error=error and storable(error, AUDIT_PARAM_MAX),
            )
            row = s.get(AuditLog, row_id) if row_id is not None else None
            if row is None:
                s.add(row := AuditLog(**values))
            else:
                for k, v in values.items():
                    setattr(row, k, v)
            s.commit()
            return row.id

    # ---- 共用 ---------------------------------------------------------

    def _target(self, c: _Call, name: str) -> TargetAccess:
        t = c.s.scalar(select(ScanTarget).where(ScanTarget.name == name, ScanTarget.enabled.is_(True)))
        # 不存在與無權限回同樣的錯誤，避免以此探測有哪些 target
        if t is None or not c.ctx.can_access(name):
            raise NotFound(Message("server.target_not_found", name=name))
        c.acc, c.cron = replace(effective_access(c.ctx, t), rules=self._rules.view(c.s, t)), t.cron
        return c.acc

    def _index(self, c: _Call) -> dict:
        """這次查詢的資料時間與警告（D62）。worker_running 會讓 session 中的物件過期，所以在結果組好之後才呼叫。"""
        acc = c.acc
        state = freshness.assess(c.s, acc.target_id, c.cron, utcnow(), lambda: worker_running(c.s), c.folder)
        if c.content is not None and c.s.scalar(
                select(Entry.id).where(pending_content(acc.target_id), *c.content).limit(1)) is not None:
            state = state.plus("content_pending")
        return freshness.view(state, c.ctx.can_trigger_scan, text=c.ctx.web_user_id is None)

    def _resolve(self, c: _Call, acc: TargetAccess, path: str | None = None, entry_id: int | None = None) -> Entry:
        e = self._resolve_any(c, acc, path, entry_id)
        if acc.scope is not None and not acc.scope.visible(e.rel_path) or acc.rules.hides(e):
            # 白名單外（D39）與已經排除的項目對這把 key 不存在：與真的不存在回同樣的錯誤
            raise NotFound(Message("server.entry_not_found", id=entry_id) if entry_id is not None
                           else Message("server.path_not_found", path=path))
        self._apply_sensitive(acc, e)
        c.folder = e.rel_path if e.kind == "dir" else e.rel_path.rpartition("/")[0]
        return e

    @staticmethod
    def _apply_sensitive(acc: TargetAccess, e: Entry) -> None:
        """剛列為敏感檔、下一次掃描才會標記的項目：這次呼叫就當成敏感檔（不寫回資料庫）。"""
        if acc.rules.newly_sensitive(e):
            set_committed_value(e, "is_sensitive", True)
            set_committed_value(e, "mime", guess_by_extension(e.name) if e.kind == "file" else e.mime)

    def _resolve_any(self, c: _Call, acc: TargetAccess, path: str | None, entry_id: int | None) -> Entry:
        if entry_id is not None:
            e = c.s.scalar(select(Entry).where(Entry.target_id == acc.target_id, Entry.id == entry_id)
                           ) if is_db_id(entry_id) else None
            if e is None:
                raise NotFound(Message("server.entry_not_found", id=entry_id))
            return e
        if not acc.masked:
            # 反斜線在 Linux、macOS 上可以是名稱的一部分（不是 UTF-8 的名稱也以它表示）：先照原樣找，找不到才當成分隔字元
            for given in dict.fromkeys((path or "", (path or "").replace("\\", "/"))):
                rel = unicodedata.normalize("NFC", "/".join(p for p in given.split("/") if p))
                e = c.s.scalar(select(Entry).where(Entry.target_id == acc.target_id, Entry.rel_path == rel))
                if e is not None and (acc.scope is None or acc.scope.visible(e.rel_path)):
                    return e
            # 照原樣帶回輸入，與白名單外的錯誤完全相同（見 _resolve）
            raise NotFound(Message("server.path_not_found", path=path or '/'))
        segments = [p for p in (path or "").replace("\\", "/").split("/") if p]
        # masked：逐層以假名比對子項
        e = c.s.scalar(select(Entry).where(Entry.target_id == acc.target_id, Entry.rel_path == ""))
        if e is None:  # 還沒掃描過
            raise NotFound(Message("server.path_not_found", path=path or '/'))
        for seg in segments:
            match = self._children_by_pseudonym(c, acc, e.id, seg).get(seg)
            if match is None:
                raise NotFound(Message("server.path_not_found", path=path))
            e = c.s.get(Entry, match)
        return e

    def _children_by_pseudonym(self, c: _Call, acc: TargetAccess, parent_id: int, seg: str) -> dict[str, int]:
        """parent 底下與 seg 同種類、同副檔名（假名看得出來的部分）的子項：假名 → id。"""
        stem, _, ext = seg.partition(".")
        key = (parent_id, stem[:2], ext)
        if key not in c.pseudonyms:
            q = select(Entry.id, Entry.kind, Entry.ext).where(
                Entry.parent_id == parent_id, Entry.kind == "dir" if stem[:2] == "d_" else Entry.kind != "dir")
            if ext:
                q = q.where(Entry.ext == ext)
            found: dict[str, int] = {}
            for eid, kind, e in c.s.execute(q.order_by(Entry.id)):
                found.setdefault(self._masker.name(acc.target_id, eid, kind, e), eid)
            c.pseudonyms[key] = found
        return c.pseudonyms[key]

    def _display_paths(self, c: _Call, acc: TargetAccess, entries: list[Entry]) -> dict[int, str]:
        """entry id → 對外顯示的路徑（masked 時每一層都換成假名）。"""
        if not acc.masked:
            return {e.id: e.rel_path for e in entries}
        prefixes: set[str] = set()
        for e in entries:
            parts = e.rel_path.split("/") if e.rel_path else []
            prefixes.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
        pseudo: dict[str, str] = {}
        plist = sorted(prefixes)
        for i in range(0, len(plist), 500):
            rows = c.s.execute(
                select(Entry.rel_path, Entry.id, Entry.kind, Entry.ext)
                .where(Entry.target_id == acc.target_id, Entry.rel_path.in_(plist[i : i + 500]))
            )
            for rel, eid, kind, ext in rows:
                pseudo[rel] = self._masker.name(acc.target_id, eid, kind, ext)
        out = {}
        for e in entries:
            parts = e.rel_path.split("/") if e.rel_path else []
            out[e.id] = "/".join(pseudo["/".join(parts[:i])] for i in range(1, len(parts) + 1))
        return out

    def _name(self, acc: TargetAccess, e: Entry) -> str:
        return self._masker.name(acc.target_id, e.id, e.kind, e.ext) if acc.masked else e.name

    def _totals(self, c: _Call, acc: TargetAccess, e: Entry) -> tuple[int, int, int]:
        """資料夾的 (大小, 檔案數, 資料夾數)。白名單目錄的上層資料夾只計算底下白名單目錄的部分（D39）。"""
        sc = acc.scope
        if sc is None or not sc.is_ancestor(e.rel_path):
            return e.subtree_size or 0, e.subtree_files or 0, e.subtree_dirs or 0
        roots = [p for p in sc.paths if e.rel_path == "" or p.startswith(e.rel_path + "/")]
        if not roots:
            return 0, 0, 0
        size, files, dirs, n = c.s.execute(
            select(func.coalesce(bounded_sum(Entry.subtree_size), 0), func.coalesce(bounded_sum(Entry.subtree_files), 0),
                   func.coalesce(bounded_sum(Entry.subtree_dirs), 0), func.count())
            .where(Entry.target_id == acc.target_id, Entry.kind == "dir", Entry.rel_path.in_(roots))
        ).one()
        return int(size), int(files), int(dirs) + int(n)

    def _view(self, c: _Call, acc: TargetAccess, e: Entry, path: str) -> dict:
        v = {
            "id": e.id,
            "name": self._name(acc, e),
            "path": path,
            "kind": e.kind,
            "size": e.size,
            # 白名單的上層資料夾只供瀏覽（D39）：它的時間會透露白名單外有沒有變更
            "modified": None if self._navigation_only(acc, e) else ns_to_iso(e.mtime_ns),
        }
        if e.kind == "file":
            v.update(ext=visible_ext(e.ext) if acc.masked else e.ext, mime=e.mime)
        else:
            v["size"], files, dirs = self._totals(c, acc, e)
            v.update(files=files, dirs=dirs)
        return v

    @staticmethod
    def _navigation_only(acc: TargetAccess, e: Entry) -> bool:
        return acc.scope is not None and acc.scope.is_ancestor(e.rel_path)

    @staticmethod
    def _scoped(acc: TargetAccess):  # noqa: ANN205
        """白名單內（不含只供導覽的上層資料夾）、且沒有被目前的規則排除的條件。"""
        return and_(acc.scope.sql_contains(Entry.rel_path) if acc.scope is not None else true(), acc.rules.visible())

    @staticmethod
    def _scoped_history(acc: TargetAccess):  # noqa: ANN205
        """白名單內的變更：以變更後的位置判斷；刪除的項目看原本的位置。"""
        if acc.scope is None:
            return true()
        new, old = EntryHistory.new_rel_path, EntryHistory.old_rel_path
        return or_(and_(new.is_not(None), acc.scope.sql_contains(new)),
                   and_(new.is_(None), acc.scope.sql_contains(old)))

    @staticmethod
    def _old_path(acc: TargetAccess, h: EntryHistory) -> str | None:
        """變更前的路徑；從白名單外或已排除的位置移入時不透露原本的位置。"""
        old = h.old_rel_path
        if old is not None and (acc.scope is not None and not acc.scope.contains(old) or acc.rules.excludes(old, h.kind)):
            return None
        return old

    def _views(self, c: _Call, acc: TargetAccess, entries: list[Entry]) -> list[dict]:
        for e in entries:
            self._apply_sensitive(acc, e)
        paths = self._display_paths(c, acc, entries)
        return [self._view(c, acc, e, paths[e.id]) for e in entries]

    @staticmethod
    def _access_info(acc: TargetAccess) -> dict:
        return {"target": acc.name, "op_mode": acc.op_mode, "rename": acc.perms.rename, "remove": acc.perms.remove,
                "display": acc.display_mode}

    def _under(self, acc: TargetAccess, base: Entry):  # noqa: ANN202
        """base 底下（不含自己）、且在白名單內的條件。"""
        if base.rel_path == "":
            return and_(Entry.target_id == acc.target_id, Entry.rel_path != "", self._scoped(acc))
        return and_(Entry.target_id == acc.target_id, under(Entry.rel_path, base.rel_path),
                    self._scoped(acc))

    # ---- tools --------------------------------------------------------

    def _whoami(self, c: _Call) -> dict:
        return {"user": c.ctx.caller, "display": c.ctx.display_mode, "op_mode": c.ctx.op_mode, "count": 1}

    def _list_targets(self, c: _Call) -> dict:
        items = []
        now, running = utcnow(), worker_running(c.s)
        for t in c.s.scalars(select(ScanTarget).where(ScanTarget.enabled.is_(True)).order_by(ScanTarget.name)).all():
            if not c.ctx.can_access(t.name):
                continue
            acc = effective_access(c.ctx, t)
            root = c.s.scalar(select(Entry).where(Entry.target_id == t.id, Entry.rel_path == ""))
            last = c.s.scalar(select(ScanRun).where(ScanRun.target_id == t.id).order_by(ScanRun.id.desc()).limit(1))
            size, files, dirs = self._totals(c, acc, root) if root else (0, 0, 0)
            state = freshness.assess(c.s, t.id, t.cron, now, lambda: running)
            item = {
                "name": t.name,
                "index": freshness.view(state, c.ctx.can_trigger_scan, text=c.ctx.web_user_id is None),
                "op_mode": acc.op_mode,
                "rename": acc.perms.rename,
                "remove": acc.perms.remove,
                "display": acc.display_mode,
                "text_search": acc.text_search,
                "files": files,
                "dirs": dirs,
                "size": size,
                "last_scan": {"status": last.status, "finished": dt_to_iso(last.finished_at)} if last else None,
            }
            if acc.perms != c.ctx.perms:  # 只看到 observe，agent 會以為 key 是唯讀的，使用者也不知道要改哪裡
                item["limited_by"] = (f"這把 key 的權限是 {c.ctx.perms.label}，但這個資料夾的權限上限較低，實際為 {acc.op_mode}。"
                                      "要放寬，請使用者在 FileAtlas 設定修改這個資料夾的權限")
            if not acc.masked and acc.location is None:  # 實際位置只給網頁帳號，不給 agent（D46）
                item["root"] = t.root_path
            items.append(item)
        return {"items": items, "count": len(items)}

    def _get_tree(self, c: _Call, target: str, path: str = "", depth: int = 2, dirs_only: bool = False,
                  max_children: int = 30) -> dict:
        acc = self._target(c, target)
        if not 0 <= depth <= 6:
            raise BadRequest(Message("server.depth_range"))
        max_children = max(1, min(max_children, 200))
        base = self._resolve(c, acc, path)
        if base.kind != "dir":
            raise BadRequest(Message("server.tree_needs_dir"))
        base_path = self._display_paths(c, acc, [base])[base.id]
        tree = self._view(c, acc, base, base_path)
        count, truncated = 1, False
        queue = deque([(base, base_path, tree, 0)])
        while queue:  # 逐層展開：到達總數上限時，每一層都先列到，而不是只有第一個資料夾
            e, display_path, n, level = queue.popleft()
            if e.kind != "dir" or level >= depth:
                continue
            room = min(max_children, MAX_TREE_NODES - count)
            kids, more = self._largest_children(c, acc, e, dirs_only, room)
            n["children"] = []
            for k in kids:
                self._apply_sensitive(acc, k)
                name = self._name(acc, k)
                path_k = f"{display_path}/{name}" if display_path else name
                n["children"].append(self._view(c, acc, k, path_k))
                queue.append((k, path_k, n["children"][-1], level + 1))
            count += len(kids)
            if more:
                n["more"] = more
                truncated = truncated or room < max_children
        out = {"access": self._access_info(acc), "tree": tree, "count": count}
        if truncated:  # 有資料夾因為總數上限沒有列完（數量在各自的 more）
            out["truncated"] = True
        return out

    def _largest_children(self, c: _Call, acc: TargetAccess, e: Entry, dirs_only: bool,
                          limit: int) -> tuple[list[Entry], dict | None]:
        """前 limit 個子項與其餘的彙總。資料夾在前，各自依大小遞減：對 agent 最有資訊量的先出現。"""
        conds = [Entry.parent_id == e.id, acc.rules.visible()]
        if dirs_only:
            conds.append(Entry.kind == "dir")
        if self._navigation_only(acc, e):  # 子項的大小只算白名單內的部分，不能由資料庫排序；數量不多
            kids = list(c.s.scalars(select(Entry).where(*conds, acc.scope.sql_visible(Entry.rel_path))))
            sizes = {k.id: (self._totals(c, acc, k)[0] if k.kind == "dir" else k.size or 0) for k in kids}
            kids.sort(key=lambda k: (k.kind != "dir", -sizes[k.id]))
            hidden = kids[limit:]
            return kids[:limit], ({"count": len(hidden), "size": sum(sizes[k.id] for k in hidden)} if hidden else None)
        size = case((Entry.kind == "dir", func.coalesce(Entry.subtree_size, 0)), else_=func.coalesce(Entry.size, 0))
        kids = list(c.s.scalars(select(Entry).where(*conds).order_by(
            case((Entry.kind == "dir", 0), else_=1), size.desc(), Entry.id).limit(limit + 1)))
        if len(kids) <= limit:
            return kids, None
        kids = kids[:limit]
        n, total = c.s.execute(select(func.count(), func.coalesce(bounded_sum(size), 0)).where(*conds)).one()
        shown = sum((k.subtree_size if k.kind == "dir" else k.size) or 0 for k in kids)
        return kids, {"count": n - limit, "size": total - shown}

    @staticmethod
    def _is_owner(c: _Call) -> bool:
        """從設定 App 開啟的 local 帳號（沒有密碼）是使用者本人；其他網頁帳號可以給別人使用。"""
        return c.ctx.web_user_id is not None and c.s.get(WebUser, c.ctx.web_user_id).password_hash == webauth.NO_PASSWORD

    @staticmethod
    def _limit_text_searches(c: _Call, target: str, text: str) -> None:
        """依 audit_log 計算，所以 REST、MCP 與 stdio 的行程合併計算。搜尋之前就先寫入這次的紀錄（結束時補上結果），
        而且同一把 key（或網頁帳號）一次只有一個交易能計算並寫入：同時送出很多次也不能超過上限。
        其他條件都檢查完才呼叫：計入的一定執行了搜尋，執行了搜尋的一定計入。"""
        now = datetime.now(UTC)
        web = c.ctx.web_user_id is not None
        model, row_id = (WebUser, c.ctx.web_user_id) if web else (ApiKey, c.ctx.key_id)
        # 不改變內容的 UPDATE：SQLite 因此取得寫入鎖，PostgreSQL 只鎖住這把 key
        c.s.execute(update(model).where(model.id == row_id).values(name=model.name)
                    .execution_options(synchronize_session=False))
        who = and_(AuditLog.interface == "web", AuditLog.caller == c.ctx.caller) if web else AuditLog.api_key_id == row_id
        for period, limit in TEXT_SEARCH_LIMITS:
            n = c.s.scalar(select(func.count()).select_from(AuditLog).where(
                AuditLog.ts >= now - period, who, AuditLog.tool == "search_files",
                AuditLog.status.in_(("ok", "error")), AuditLog.params["text"].as_string().is_not(None)))
            if n >= limit:
                c.s.rollback()
                raise TooManyRequests(Message("server.text_search_limited") if web else "這把 API key 的內文搜尋次數已達上限（"
                                      + "、".join(f"{p.total_seconds() / 60:g} 分鐘 {m} 次" for p, m in TEXT_SEARCH_LIMITS)
                                      + "），請稍後再試，或改用檔名、標籤、類型等條件")
        row = AuditLog(api_key_id=c.ctx.key_id, caller=c.ctx.caller, interface=c.ctx.interface, tool="search_files",
                       params=_audit_params({"target": target, "text": text}, [AUDIT_TOTAL_MAX]), duration_ms=0,
                       status="ok", error="尚未結束")
        c.s.add(row)
        c.s.commit()
        c.audit_id = row.id

    # 資料夾自己的 size 是 0，回傳與篩選都用底下的總和。白名單的上層資料夾不在搜尋結果內，不必另外計算
    _SIZE = case((Entry.kind == "dir", func.coalesce(Entry.subtree_size, 0)), else_=Entry.size)
    _SORTS = {"name": Entry.name, "size": _SIZE, "modified": Entry.mtime_ns, "path": Entry.rel_path}

    def _search_files(self, c: _Call, target: str, name_contains: str | None = None, ext: str | None = None,
                      mime_prefix: str | None = None, min_size: int | None = None, max_size: int | None = None,
                      modified_after: str | None = None, modified_before: str | None = None,
                      path: str | None = None, kind: str = "file", sort: str = "path", order: str = "asc",
                      limit: int = 50, cursor: str | None = None, tag: str | None = None,
                      text: str | None = None) -> dict:
        acc = self._target(c, target)
        if any(len(v) > MAX_QUERY_CHARS for v in (name_contains, ext, mime_prefix, tag, text) if v):
            raise BadRequest(Message("server.query_too_long", max=MAX_QUERY_CHARS))
        if acc.masked and name_contains:
            raise BadRequest(Message("server.masked_no_name_search"))
        if acc.masked and text:
            raise BadRequest(Message("server.masked_no_text_search"))
        if text and not acc.text_search:  # 回 0 筆會讓人以為沒有符合的檔案；剛關閉時索引裡也還有舊的內文
            raise BadRequest(Message("server.text_search_off", name=target))
        if acc.masked and sort in ("name", "path"):
            sort = "id"  # 依真實名稱排序會洩漏名稱的相對順序
        if kind not in ("file", "dir", "any"):
            raise BadRequest(Message("server.kind_invalid"))
        if order not in ("asc", "desc"):
            raise BadRequest(Message("server.order_invalid"))
        col = Entry.id if sort == "id" else self._SORTS.get(sort)
        if col is None:
            raise BadRequest(Message("server.sort_invalid", values=', '.join(self._SORTS)))
        limit = clamp_limit(limit)
        base = self._resolve(c, acc, path) if path else None

        conds = [self._under(acc, base) if base is not None else and_(
            Entry.target_id == acc.target_id, Entry.rel_path != "", self._scoped(acc))]
        if kind != "any":
            conds.append(Entry.kind == kind)
        if name_contains:
            conds.append(search.name_contains(c.s, name_contains))
        if text:
            conds += [search.text_contains(c.s, text), acc.rules.not_sensitive()]
            c.content = [self._scoped(acc)] + ([self._under(acc, base)] if base is not None else [])
        if tag:
            conds.append(Entry.id.in_(select(EntryTag.entry_id).where(
                EntryTag.tag == tag, EntryTag.source.in_(self._tag_sources(acc)))))
        if ext:
            ext = ext.lower().lstrip(".")
            # masked 看不到的副檔名是真名的一部分，也不能用來篩選
            conds.append(Entry.ext == ext if not acc.masked or visible_ext(ext) else false())
        if mime_prefix:
            conds.append(Entry.mime.startswith(mime_prefix, autoescape=True))
        if min_size is not None:
            conds.append(self._SIZE >= clamp_int(min_size))
        if max_size is not None:
            conds.append(self._SIZE <= clamp_int(max_size))
        for value, field, op in ((modified_after, "modified_after", ">="), (modified_before, "modified_before", "<")):
            dt = parse_iso(value, field)
            if dt is not None:
                ns = dt_to_ns(dt)
                conds.append(Entry.mtime_ns >= ns if op == ">=" else Entry.mtime_ns < ns)

        q = select(Entry).where(*conds)
        if cursor:
            cur = decode_cursor(cursor)
            if cur.get("s") != sort or cur.get("o") != order:
                raise BadRequest(Message("server.cursor_sort_mismatch"))
            k = cursor_text(cur, "k") if sort in ("name", "path") else cursor_int(cur, "k", minimum=-2**63)
            last_id = cursor_int(cur, "id")
            if order == "asc":
                q = q.where(or_(col > k, and_(col == k, Entry.id > last_id)))
            else:
                q = q.where(or_(col < k, and_(col == k, Entry.id < last_id)))
        if text and not self._is_owner(c):
            self._limit_text_searches(c, target, text)
        total = c.s.scalar(select(func.count()).select_from(Entry).where(*conds))
        ordering = (col.asc(), Entry.id.asc()) if order == "asc" else (col.desc(), Entry.id.desc())
        rows = list(c.s.scalars(q.order_by(*ordering).limit(limit + 1)))
        has_more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = None
        if has_more:
            last = rows[-1]
            if sort == "size":
                key = (last.subtree_size or 0) if last.kind == "dir" else last.size
            else:
                key = last.id if sort == "id" else getattr(last, col.key)
            next_cursor = encode_cursor({"s": sort, "o": order, "k": key, "id": last.id})
        return {
            "access": self._access_info(acc), "items": self._views(c, acc, rows),
            "count": len(rows), "total": total, "next_cursor": next_cursor,
        }

    @staticmethod
    def _tag_sources(acc: TargetAccess) -> tuple[str, ...]:
        # masked 只回傳依副檔名 / mime 產生的標籤；依路徑與 LLM 產生的標籤會洩漏名稱或內容
        return ("type",) if acc.masked else ("type", "path", "llm")

    def _get_file_info(self, c: _Call, target: str, path: str | None = None, id: int | None = None) -> dict:  # noqa: A002
        acc = self._target(c, target)
        if path is None and id is None:
            raise BadRequest(Message("server.need_path_or_id"))
        e = self._resolve(c, acc, path, id)
        info = self._view(c, acc, e, self._display_paths(c, acc, [e])[e.id])
        info.update(
            created=None if self._navigation_only(acc, e) else ns_to_iso(e.birthtime_ns),
            is_sensitive=e.is_sensitive,
            is_placeholder=e.is_placeholder,
            needs_recheck=e.needs_recheck,
        )
        if e.kind == "file":
            c.content = [Entry.id == e.id]
            info["tags"] = sorted(set(c.s.scalars(select(EntryTag.tag).where(
                EntryTag.entry_id == e.id, EntryTag.source.in_(self._tag_sources(acc))))))
            hidden = acc.masked or e.size <= SMALL_FILE
            xx, sha = (v and (self._masker.content_hash(v) if hidden else v) for v in (
                (None, None) if e.is_sensitive else (e.hash_xx, e.hash_sha256)))
            info["hash"] = {"xxh3_128": xx, "sha256": sha, "partial": e.hash_partial}
            feats = {} if e.is_sensitive else {
                f.extractor: f.data for f in c.s.scalars(select(Feature).where(Feature.entry_id == e.id))}
            if "snippet" in (feats.get("text") or {}):  # 索引裡可能還是先前的設定擷取的
                snippet = feats["text"]["snippet"][:acc.snippet_chars]
                feats["text"] = {k: v for k, v in feats["text"].items() if k != "snippet"} | (
                    {"snippet": snippet} if acc.snippet_chars else {})
            info["features"] = filter_features(feats) if acc.masked else feats
        if not acc.masked:
            info["owner"] = e.owner
        # SQLite 會重用已刪除項目的 id：最後一次刪除（或移入隔離區）以前的紀錄屬於之前的項目
        ended = c.s.scalar(select(func.max(EntryHistory.id)).where(
            EntryHistory.entry_id == e.id, EntryHistory.change_type.in_(("deleted", "quarantined"))))
        hist = c.s.scalars(
            select(EntryHistory).where(EntryHistory.target_id == acc.target_id, EntryHistory.entry_id == e.id,
                                       EntryHistory.id > (ended or 0), self._scoped_history(acc))
            .order_by(EntryHistory.id.desc()).execution_options(yield_per=50)
        )
        hist = islice((h for h in hist if not acc.rules.excludes(h.new_rel_path or h.old_rel_path or "", h.kind)), 5)
        info["recent_changes"] = [
            {"change": h.change_type, "at": dt_to_iso(h.changed_at)}
            | ({} if acc.masked else {"from": self._old_path(acc, h), "to": h.new_rel_path})
            | ({"renamed": _renamed(h)} if c.ctx.web_user_id is not None else {})
            for h in hist
        ]
        return {"access": self._access_info(acc), "entry": info, "count": 1}

    def _find_duplicates(self, c: _Call, target: str, min_size: int = 1, path: str | None = None,
                         limit: int = 20, cursor: str | None = None) -> dict:
        acc = self._target(c, target)
        limit = clamp_limit(limit, 20)
        offset = cursor_int(decode_cursor(cursor), "offset") if cursor else 0
        c.content = [self._scoped(acc)]
        if path:
            c.content = [self._under(acc, self._resolve(c, acc, path))]
        conds = [c.content[0] if path else and_(Entry.target_id == acc.target_id, self._scoped(acc)),
                 Entry.kind == "file", Entry.hash_xx.is_not(None), acc.rules.not_sensitive(),
                 Entry.size >= clamp_int(max(min_size, 0))]
        n = func.count().label("n")
        # xxh3 相同、SHA-256 卻不同：內容不同，是刻意製作的檔案
        forged = func.count(Entry.hash_sha256.distinct()) > 1
        columns = (Entry.size, Entry.hash_xx, n, func.max(cast(Entry.hash_partial, Integer)).label("p"),
                   func.count(Entry.hash_sha256).label("verified"))
        groups_q = select(*columns, literal_column("NULL").label("sha"), case((forged, 1), else_=0).label("forged")).where(
            *conds).group_by(Entry.size, Entry.hash_xx).having(func.count() > 1)

        def totals():  # noqa: ANN202
            sub = groups_q.subquery()
            return c.s.execute(select(
                func.count(), func.coalesce(bounded_sum(cast(sub.c.size, Numeric) * (sub.c.n - 1)), 0),
                func.coalesce(func.max(sub.c.forged), 0))).one()

        total_groups, total_wasted, found = totals()
        if found:  # 很少見，有的時候才多做：這些組改依 SHA-256 再分，沒有 SHA-256 的無法判斷屬於哪一份，不列出
            f = select(Entry.size, Entry.hash_xx).where(*conds).group_by(Entry.size, Entry.hash_xx).having(forged).subquery()
            sha = case((f.c.size.is_not(None), Entry.hash_sha256))
            groups_q = select(*columns, sha.label("sha"), literal_column("0").label("forged")).outerjoin(
                f, and_(f.c.size == Entry.size, f.c.hash_xx == Entry.hash_xx)).where(
                *conds, or_(f.c.size.is_(None), Entry.hash_sha256.is_not(None))).group_by(
                Entry.size, Entry.hash_xx, sha).having(func.count() > 1)
            total_groups, total_wasted, _ = totals()
        groups = c.s.execute(
            groups_q.order_by(desc(cast(Entry.size, Numeric) * (func.count() - 1)), Entry.hash_xx, literal_column("sha")).offset(offset).limit(limit)
        ).all()
        items = []
        for size, h, count, partial, verified, sha, _ in groups:
            same = [Entry.size == size, Entry.hash_xx == h, *([Entry.hash_sha256 == sha] if sha else [])]
            members = list(c.s.scalars(select(Entry).where(*conds, *same).order_by(Entry.id).limit(10)))
            items.append({
                "size": size, "copies": count, "wasted": size * (count - 1),
                # 部分 hash 只看了頭 / 中 / 尾，不能當成確定重複
                "confidence": "partial" if partial else "exact",
                "verified": verified == count,  # 每一份的 SHA-256 也相同；沒有開啟 hash_sha256 時為 false
                "files": self._views(c, acc, members),
            })
        has_more = offset + limit < total_groups
        return {
            "access": self._access_info(acc), "items": items, "count": len(items),
            "total_groups": total_groups, "total_wasted": total_wasted,
            "next_cursor": encode_cursor({"offset": offset + limit}) if has_more else None,
        }

    def _get_changes(self, c: _Call, target: str, since: str | None = None, until: str | None = None,
                     change_types: list[str] | None = None, include_children: bool = False,
                     limit: int = 100, cursor: str | None = None, include_first_scan: bool = True) -> dict:
        acc = self._target(c, target)
        web = c.ctx.web_user_id is not None
        limit = clamp_limit(limit, 100)
        since_dt = parse_iso(since, "since") or (datetime.now(UTC) - timedelta(days=7))
        until_dt = parse_iso(until, "until") or datetime.now(UTC)
        conds = [EntryHistory.target_id == acc.target_id, EntryHistory.changed_at >= since_dt,
                 EntryHistory.changed_at < until_dt]
        if change_types:
            conds.append(EntryHistory.change_type.in_(change_types))
        shown = acc.rules.visible_history(since_dt)
        conds += [self._scoped_history(acc), shown]
        first_scan = None
        if not include_first_scan:  # 首次掃描的「新增」是建立基準，不是真的變更（網頁預設隱藏）
            done = c.s.scalar(select(func.min(ScanRun.id)).where(
                ScanRun.target_id == acc.target_id, ScanRun.status == "succeeded"))
            base = EntryHistory.run_id.is_not(None)
            if done is not None:  # 之前失敗的幾次也算：它們寫入的是同一份基準
                base = and_(base, EntryHistory.run_id <= done)
            first_scan = c.s.scalar(select(func.count()).select_from(EntryHistory).where(*conds, base))
            conds.append(not_(base))
        summary = dict(c.s.execute(
            select(EntryHistory.change_type, func.count()).where(*conds).group_by(EntryHistory.change_type)
        ).all())
        if not include_children:
            conds.append(EntryHistory.via_parent_move.is_(False))
        if cursor:
            conds.append(EntryHistory.id < cursor_int(decode_cursor(cursor), "before"))
        rows = list(c.s.scalars(select(EntryHistory).where(*conds).order_by(EntryHistory.id.desc()).limit(limit + 1)))
        has_more = len(rows) > limit
        rows = rows[:limit]
        last_id = rows[-1].id if rows else None
        rows = [h for h in rows if not acc.rules.excludes(h.new_rel_path or h.old_rel_path or "", h.kind)]  # 查詢途中才寫入的

        # 刪除後的 id 可能由別的 target 重用（SQLite），要限定 target
        live = {e.id: e for e in c.s.scalars(select(Entry).where(
                    Entry.target_id == acc.target_id, Entry.id.in_({h.entry_id for h in rows})))
                if acc.scope is None or acc.scope.visible(e.rel_path)}  # 之後被移出白名單的，只顯示自己的假名
        paths = self._display_paths(c, acc, list(live.values()))
        items = []
        for h in rows:
            item = {"change": h.change_type, "kind": h.kind, "at": dt_to_iso(h.changed_at),
                    "size": h.new_size if h.new_size is not None else h.old_size}
            e = live.get(h.entry_id)
            if acc.masked:
                # 已刪除項目的舊路徑無法以假名表示，只回傳該項目自己的假名
                item["path"] = paths[e.id] if e else self._masker.name(acc.target_id, h.entry_id, h.kind, "")
            else:
                item.update(path=h.new_rel_path or h.old_rel_path, old_path=self._old_path(acc, h))
            if web:
                item |= {"run_id": h.run_id, "plan_id": h.plan_id, "renamed": _renamed(h)}
            if h.change_type == "moved":
                item["method"] = h.move_method
                if h.kind == "dir" and not include_children:
                    item["children_moved"] = c.s.scalar(select(func.count()).select_from(EntryHistory).where(
                        EntryHistory.run_id == h.run_id, EntryHistory.via_parent_move.is_(True),
                        under(EntryHistory.new_rel_path, h.new_rel_path), shown,
                        *([acc.scope.sql_contains(EntryHistory.new_rel_path)] if acc.scope is not None else []),
                    ))
            items.append(item)
        out = {
            "access": self._access_info(acc), "since": dt_to_iso(since_dt), "until": dt_to_iso(until_dt),
            "summary": summary, "items": items, "count": len(items),
            "next_cursor": encode_cursor({"before": last_id}) if has_more else None,
        }
        if first_scan is not None:
            out["first_scan_hidden"] = first_scan
        return out

    def _get_stats(self, c: _Call, target: str, path: str = "", top: int = 10, stale_days: int = 365) -> dict:
        acc = self._target(c, target)
        top = max(1, min(top, 50))
        base = self._resolve(c, acc, path)
        if base.kind != "dir":
            raise BadRequest(Message("server.stats_needs_dir"))
        files = and_(self._under(acc, base), Entry.kind == "file")
        types = select(Entry.ext, func.count(), bounded_sum(Entry.size)).where(files).group_by(Entry.ext).order_by(
            desc(bounded_sum(Entry.size)))
        if acc.masked:  # 看不到的副檔名併入「沒有副檔名」
            merged: dict[str, tuple[int, int]] = {}
            for ext, n, size in c.s.execute(types):
                files_n, total = merged.get(visible_ext(ext), (0, 0))
                merged[visible_ext(ext)] = files_n + n, total + int(size or 0)
            rows = sorted(((ext, *v) for ext, v in merged.items()), key=lambda r: -r[2])[:15]
        else:
            rows = c.s.execute(types.limit(15))
        by_type = [{"ext": ext or Message("server.no_extension"), "files": n, "size": size or 0} for ext, n, size in rows]
        largest = list(c.s.scalars(select(Entry).where(files).order_by(Entry.size.desc(), Entry.id).limit(top)))
        cutoff = clamp_int(dt_to_ns(datetime.now(UTC)) - stale_days * 86_400 * 10**9)
        stale = and_(files, Entry.mtime_ns < cutoff)
        stale_n, stale_size = c.s.execute(select(func.count(), func.coalesce(bounded_sum(Entry.size), 0)).where(stale)).one()
        stale_top = list(c.s.scalars(select(Entry).where(stale).order_by(Entry.size.desc(), Entry.id).limit(top)))
        return {
            "access": self._access_info(acc),
            "summary": self._view(c, acc, base, self._display_paths(c, acc, [base])[base.id]),
            "by_type": by_type,
            "largest": self._views(c, acc, largest),
            "stale": {"older_than_days": stale_days, "files": stale_n, "size": stale_size,
                      "largest": self._views(c, acc, stale_top)},
            "count": len(largest) + len(stale_top),
        }

    def _get_scan_status(self, c: _Call, target: str, runs: int = 5, errors: int = 10) -> dict:
        acc = self._target(c, target)
        recent = list(c.s.scalars(
            select(ScanRun).where(ScanRun.target_id == acc.target_id).order_by(ScanRun.id.desc()).limit(max(0, min(runs, 20)))
        ))
        out_runs = []
        for r in recent:
            item = {
                "id": r.id, "status": r.status, "trigger": r.trigger, "mode": r.mode,
                "started": dt_to_iso(r.started_at), "finished": dt_to_iso(r.finished_at),
            }
            if acc.scope is None:  # 數量是整個 target 的，有白名單時不提供（D39）
                item.update(scanned=r.scanned, added=r.added, modified=r.modified, moved=r.moved, deleted=r.deleted,
                            pending_deletions=r.pending_deletions, errors=r.errors)
            if not acc.masked and acc.scope is None:
                item["notes"] = acc.public_text(r.notes)  # 可能含路徑或系統錯誤訊息
            out_runs.append(item)
        latest_errors = []
        if recent:
            q = select(ScanError).where(ScanError.run_id == recent[0].id)
            if acc.scope is not None:
                q = q.where(acc.scope.sql_contains(ScanError.rel_path))
            errs = list(islice((x for x in c.s.scalars(q) if not acc.rules.excludes(x.rel_path, "dir")),
                               max(0, min(errors, 50))))
            if acc.masked:
                live = {e.rel_path: e for e in c.s.scalars(select(Entry).where(
                    Entry.target_id == acc.target_id, Entry.rel_path.in_([x.rel_path for x in errs])))}
                paths = self._display_paths(c, acc, list(live.values()))
                latest_errors = [{"type": x.error_type,
                                  "path": paths[live[x.rel_path].id] if x.rel_path in live else None} for x in errs]
                latest_errors.sort(key=lambda x: x["path"] or "")  # 依假名排序，不透露名稱的順序
            else:
                latest_errors = [{"type": x.error_type, "path": x.rel_path, "message": acc.public_text(x.message)}
                                 for x in errs]
        c.content = [self._scoped(acc)]
        return {"access": self._access_info(acc), "runs": out_runs, "latest_errors": latest_errors,
                "pending_content": freshness.count_pending(c.s, acc.target_id, self._scoped(acc)),
                "count": len(out_runs)}

    # ---- 變更計畫 -----------------------------------------------------

    def _propose_plan(self, c: _Call, target: str, title: str, ops: list, rationale: str | None = None) -> dict:
        acc = self._target(c, target)
        try:
            parsed = [o if isinstance(o, PlanOpIn) else PlanOpIn.model_validate(o) for o in ops]
        except ValidationError as exc:
            raise BadRequest(f"ops 格式錯誤：{exc.errors(include_url=False)}") from exc
        result = plans.propose(
            c.s, c.ctx, acc, self._masker, title, rationale, parsed,
            display_paths=lambda es: self._display_paths(c, acc, es),
            resolve=lambda path, eid: self._resolve(c, acc, path, eid),
        )
        result["access"] = self._access_info(acc)
        c.folder = None  # 一份計畫有很多路徑，不針對其中一個說明
        return result

    def _get_plan(self, c: _Call, target: str, plan_id: int) -> dict:
        acc = self._target(c, target)
        plan = plans.own_plan(c.s, c.ctx, acc, plan_id)
        result = plans.plan_view(c.s, plan, acc, self._masker, lambda es: self._display_paths(c, acc, es))
        if c.ctx.web_user_id is not None and acc.masked:
            result["title"], result["rationale"] = "(masked)", None  # 別人寫的標題 / 理由可能含真實名稱
        result["access"] = self._access_info(acc)
        return result

    def _list_plans(self, c: _Call, target: str, status: str | None = None, limit: int = 20) -> dict:
        acc = self._target(c, target)
        q = select(Plan).where(Plan.target_id == acc.target_id)
        web = c.ctx.web_user_id is not None
        if not web:  # API key 只看得到自己提出的；網頁帳號（唯讀）看得到這個 target 的全部
            q = q.where(Plan.api_key_id == c.ctx.key_id)
        if status:
            q = q.where(Plan.status == status)
        rows = list(c.s.scalars(q.order_by(Plan.id.desc()).limit(clamp_limit(limit, 20))))
        ops: dict[int, dict[str, int]] = {}
        listed = (PlanOp.plan_id.in_([p.id for p in rows]), PlanOp.status != "cancelled")  # 使用者取消的不會執行（D64）
        for pid, op, n in c.s.execute(select(PlanOp.plan_id, PlanOp.op, func.count())
                                      .where(*listed)
                                      .group_by(PlanOp.plan_id, PlanOp.op)):
            ops.setdefault(pid, {})[op] = n
        permanent = dict(c.s.execute(
            select(PlanOp.plan_id, func.count()).where(*listed, PlanOp.permanent)
            .group_by(PlanOp.plan_id)).all())
        replaces = dict(c.s.execute(
            select(PlanOp.plan_id, func.count())
            .where(*listed, PlanOp.replace_entry_id.is_not(None))
            .group_by(PlanOp.plan_id)).all())
        hide = web and acc.masked
        items = [{"plan_id": p.id, "status": p.status, "title": "(masked)" if hide else p.title,
                  "created": dt_to_iso(p.created_at), "ops": ops.get(p.id, {})}
                 | ({"permanent": permanent[p.id]} if p.id in permanent else {})
                 # masked 不回傳：等於說出目的地有同名的檔案（同 propose_plan、get_plan）
                 | ({"replace": replaces[p.id]} if p.id in replaces and not acc.masked else {}) for p in rows]
        return {"access": self._access_info(acc), "items": items, "count": len(items)}

    def _trigger_scan(self, c: _Call, target: str, mode: str | None = None, full: bool = False) -> dict:
        """mode（D63）：list 只列清單、incremental 連同內容、full 重讀全部；沒有給時是 list。full=True 是舊寫法。"""
        acc = self._target(c, target)
        if not c.ctx.can_trigger_scan:
            raise Forbidden("這把 API key 沒有觸發掃描的權限")
        if mode is not None and mode not in SCAN_MODES:
            raise BadRequest(f"mode 只能是 {'、'.join(SCAN_MODES)}")
        if full and mode not in (None, "full"):
            raise BadRequest(f"full: true 與 mode: {mode} 互相衝突，請只給 mode")
        full = full or mode == "full"
        # 只排入佇列；全量是否、何時執行由 worker 依 target 的 full_policy 決定
        res = enqueue(c.s, acc.target_id, "agent", mode="full" if full else mode or "list")
        out = {"run_id": res.run.id, "status": res.run.status, "mode": res.run.mode,
               "already_pending": res.already_pending, "count": 1}
        if full:
            policy = FullScanPolicy.model_validate(c.s.get(ScanTarget, acc.target_id).config.get("full_policy") or {})
            out["policy"] = describe(policy)
        return out
