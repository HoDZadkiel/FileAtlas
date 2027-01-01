"""本機設定 App（M15b，D43）的管理端點：只給本機的設定視窗用，與 `serve` 的 REST／MCP／`/ui` 完全分開。

安全：
- 只綁 127.0.0.1（由 launcher 決定），而且檢查 Host 標頭只能是 `127.0.0.1:<埠>`（擋 DNS rebinding）
- 啟動時產生一次性 token：視窗開 `/auth?t=<token>`，換成 HttpOnly、SameSite=Strict 的 cookie 後 token 立即失效
- cookie 不分埠，瀏覽器也會送給 127.0.0.1 其他埠上的程式，所以只有 cookie 不夠：每個 API 還要帶 `X-FileAtlas-Key`。
  換 token 時，轉址的 `#claim=` 帶著領取憑證（瀏覽器不會把 # 之後的內容送給任何伺服器），頁面用它呼叫
  `POST /api/session` 領取 key，存在 sessionStorage（分埠）。領取憑證只能用一次，所以留在瀏覽紀錄裡也沒有用。
  下載 CSV 的連結不能帶標頭，改用一次性的 ticket
- POST 必須帶 `X-FileAtlas-App: 1`（跨站表單送不出自訂標頭）；有 Origin 時必須是自己
- 每個寫入操作寫 audit_log（interface=app，caller=作業系統使用者）
- 掃描資料夾（D45）：新增、修改、停用與立即掃描（增量，只排進佇列）；可修改的設定列在 `TargetOptions`、`SettingsIn`（D53），
  其他（永久移除、資料庫、假名密鑰等）仍只能改設定檔
- 不提供：Plan 核准、purge、立即全量掃描（只能設定全量的排程）、檔案內容。
  例外是計畫確認視窗（D54）：approvals=True 時多了核准與拒絕的端點，只有 launcher.run_approvals 會這樣建立
- 更新（D58）：使用者按下才連線到 GitHub，安裝前後端要求確認；見 app/update.py
"""

from __future__ import annotations

import csv
import io
import json
import re
import secrets
import sys
import time
import webbrowser
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Cookie, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.app import approvals as plan_approvals
from fileatlas.app.control import ControlError, Controller, lan_addresses, service_platform
from fileatlas.app.handoff import open_private
from fileatlas.app.targets import (
    NeedsConfirm,
    Snapshot,
    TargetsFile,
    check_overlap,
    check_root,
    flatten,
    merge_list,
    permission_changes,
    pick,
)
from fileatlas.app.update import PAGE, PROJECT, Updater
from fileatlas.config import DEFAULT_SENSITIVE, FileMatch, Settings, TagRule, TargetConfig, clean_pattern, default_config_path
from fileatlas.i18n import LOCALES, Message, languages, localize, request_language, system_language, text
from fileatlas.platform.service import mcp_command, shared_program_warning
from fileatlas.platform.user import current_user
from fileatlas.services import webauth
from fileatlas.services.auth import (
    capped_targets,
    create_key,
    edit_key,
    key_perms,
    parse_scope,
    revoke_key,
    rotate_key,
    set_key_disabled,
)
from fileatlas.services.errors import BadRequest, ServiceError
from fileatlas.services.plans import MAX_OPS
from fileatlas.services.shaping import dt_to_iso, parse_iso
from fileatlas.store.audit import key_name, list_audit
from fileatlas.store.models import ApiKey, AuditLog, Entry, Plan, ScanRun, ScanTarget
from fileatlas.store.targets import real_root, sync_targets, target_config
from fileatlas.surveyor.queue import enqueue
from fileatlas.ui.app import IMMUTABLE, SECURITY_HEADERS

COOKIE = "fa_app"
APP_HEADER = "x-fileatlas-app"
KEY_HEADER = "x-fileatlas-key"
CONFIRM_HEADER = "X-FileAtlas-Confirm"  # 428 時說明要確認什麼：auto／options／location
STATIC = Path(__file__).parent / "static"
MAX_AUDIT = 10000
Pattern = Annotated[str, Field(max_length=500)]
# {target: [目錄]}；空清單不能當成「整個 target」
Scope = dict[str, Annotated[list[str], Field(min_length=1)]]
LINK_USED = """<!DOCTYPE html>
<html lang="{lang}">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark"><title>{title}</title></head>
<body>
<h1>{heading}</h1>
<p>{once}</p>
<p>{command}</p>
</body>
</html>
"""



def saved_language(config: Path) -> str:
    """設定 App 的介面語言：選過就用選的（設定檔旁的 `language`），否則依作業系統。
    管理端點的埠每次不同，記在瀏覽器的 localStorage 下次就讀不到。"""
    try:
        saved = config.with_name("language").read_text(encoding="utf-8").strip()
    except OSError:
        saved = ""
    return saved if saved in languages() else system_language()


Sess = Annotated[str | None, Cookie(alias=COOKIE)]  # 模組層級：路由的字串註解要從模組 globals 解析


class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    targets: list[str] | None = Field(None, min_length=1)  # None＝全部 target；空清單不能當成「全部」
    preset: Literal["observe", "organize", "full"] = "observe"
    rename: bool | None = None
    remove: Literal["none", "safe", "permanent"] | None = None
    display: Literal["clear", "masked"] = "clear"
    can_trigger_scan: bool = False
    confirm_permanent: bool = False  # 給永久移除權限時必須為 true：使用者在畫面上多確認過一次
    scope: Scope | None = None


class KeyEdit(BaseModel):
    rename: bool | None = None
    remove: Literal["none", "safe", "permanent"] | None = None
    display: Literal["clear", "masked"] | None = None
    scope: Scope | None = None  # 取代整份白名單；{} 或 null 搭配 clear_scope
    clear_scope: bool = False
    confirm_permanent: bool = False


class FullPolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_interval_hours: float = Field(24, ge=0, le=8760)
    window: str | None = None


class MatchIn(BaseModel):
    """一條規則；內容由 config.py 的 FileMatch／TagRule 檢查，錯誤才能說明是第幾條。"""

    model_config = ConfigDict(extra="forbid")

    ext: list[Pattern] = Field([], max_length=200)
    mime: list[Pattern] = Field([], max_length=200)
    glob: list[Pattern] = Field([], max_length=200)


class TagRuleIn(MatchIn):
    tag: str


class TargetOptions(BaseModel):
    """新增與修改都能設定的項目（D53）；沒送的欄位不變。未知欄位一律拒絕：永久移除等只能改設定檔。"""

    model_config = ConfigDict(extra="forbid")

    full_cron: str | None = None  # null＝不排程
    full_policy: FullPolicyIn = FullPolicyIn()
    include: list[Pattern] = Field([], max_length=200)
    exclude: list[Pattern] = Field([], max_length=200)
    builtin_exclude: bool = True
    max_depth: int | None = Field(None, ge=0, le=1000)
    sensitive_extra: list[Pattern] = Field([], max_length=200)  # 內建清單以外的；內建的不能從這裡移除
    content_index: bool = False
    text_snippet: bool = False
    text_snippet_chars: int = Field(200, ge=1, le=2000)
    hash_sha256: bool = False
    quarantine_days: int = Field(30, ge=1, le=36500)
    history_days: int = Field(365, ge=0, le=36500)
    partial_hash_threshold_mib: int = Field(256, ge=1, le=1048576)
    partial_hash_chunk_mib: int = Field(4, ge=1, le=1024)
    tag_rules: list[TagRuleIn] = Field([], max_length=200)
    replaceable: list[MatchIn] = Field([], max_length=200)
    replace_identical: bool = False
    delete_threshold: float = Field(0.30, gt=0, le=1)
    max_remove_per_plan: int = Field(200, ge=1, le=1_000_000)
    remove_confirm_files: int = Field(20, ge=0, le=1_000_000)
    remove_confirm_bytes: int = Field(1024**3, ge=0, le=1024**5)
    min_idle_minutes: int = Field(0, ge=0, le=525600)
    network_error_limit: int = Field(20, ge=1, le=10000)
    list_timeout_seconds: float = Field(120, gt=0, le=3600)
    clock_skew_seconds: float = Field(0, ge=0, le=86400)
    read_limit_mib_s: float | None = Field(None, gt=0, le=100000)
    follow_symlinks: bool = False
    case_sensitive: bool | None = None  # null＝自動判斷
    inode_stable: bool = True
    confirm_options: bool = False


class TargetIn(TargetOptions):
    """新增掃描資料夾（D45）。"""

    digest: str  # 畫面載入時的設定檔內容；期間被改過就拒絕
    name: str = Field(pattern=r"^[A-Za-z0-9_.-]+$", max_length=100)
    root: str = Field(min_length=1)
    cron: str = "0 3 * * *"
    min_display: Literal["clear", "masked"] = "clear"
    rename: bool = False
    remove: Literal["none", "safe"] = "none"
    auto_approve: bool = False
    confirm_auto_approve: bool = False
    confirm_location: bool = False


class TargetEdit(TargetOptions):
    """修改掃描資料夾；沒給的欄位不變。名稱與位置不能改（索引以它們辨識檔案）。"""

    digest: str
    cron: str | None = None
    min_display: Literal["clear", "masked"] | None = None
    rename: bool | None = None
    remove: Literal["none", "safe"] | None = None
    auto_approve: bool | None = None
    enabled: bool | None = None
    confirm_auto_approve: bool = False


class PortIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    digest: str
    port: int = Field(ge=1024, le=65535)  # 1024 以下在 Linux／macOS 需要管理者權限


class WebIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idle_minutes: int = Field(30, ge=1, le=1440)
    max_session_hours: int = Field(12, ge=1, le=720)
    max_failed_logins: int = Field(5, ge=1, le=20)
    lockout_minutes: int = Field(15, ge=1, le=1440)
    secure_cookie: Literal["auto"] | bool = "auto"


class LogIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["text", "json"] = "text"
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class WindowIn(BaseModel):
    action: Literal["minimize", "maximize", "close"]


class SettingsIn(BaseModel):
    """「設定」頁可以修改的項目（D53）；沒送的欄位不變，未知欄位一律拒絕。"""

    model_config = ConfigDict(extra="forbid")

    digest: str
    confirm: bool = False
    ephemeral_idle_minutes: float = Field(5, gt=0, le=1440)
    audit_days: int = Field(365, ge=0, le=36500)
    extract_workers: int = Field(4, ge=1, le=64)
    extract_batch: int = Field(64, ge=1, le=10000)
    batch_dirs: int = Field(50, ge=1, le=10000)
    mtime_granularity_s: float = Field(2.0, ge=0, le=3600)
    web: WebIn = WebIn()
    log: LogIn = LogIn()


SETTING_NAMES = set(SettingsIn.model_fields) - {"digest", "confirm"}
OPTION_NAMES = set(TargetOptions.model_fields) - {"sensitive_extra", "confirm_options"}


class ApproveIn(BaseModel):
    files: int  # 畫面上顯示的移入隔離區檔案數
    skip: list[int] = Field(default=[], max_length=MAX_OPS)  # 沒有勾選、不要執行的步驟（D64）


class ClaimIn(BaseModel):
    claim: str = Field(max_length=100)


class LanguageIn(BaseModel):
    language: str


class UpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str  # 畫面上顯示、使用者同意的版本
    confirm: bool = False


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    digest: str
    ask: bool
    confirm: bool = False


class LanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    digest: str
    enabled: bool
    confirm: bool = False


def _check_auto_approve(before: bool, after: bool, confirmed: bool) -> None:
    """before／after：搬移與改名會不會不經核准就執行。權限與自動核准分兩次開啟也要問。"""
    if after and not before and not confirmed:
        raise NeedsConfirm(Message("server.confirm_auto_approve"), "auto")


# 調高就是放寬保護：掃描的大量刪除門檻、每份 Plan 的移除上限、核准時要多輸入確認字串的門檻
LIMITS = ("delete_threshold", "max_remove_per_plan", "remove_confirm_files", "remove_confirm_bytes")


def _shorter(before: int, after: int) -> bool:
    """保留天數變短（0＝永久）：較舊的紀錄會被清除，無法復原。"""
    return after != 0 and (before == 0 or after < before)


def _patterns(items: list[str]) -> list[str]:
    return [x.strip() for x in items if x.strip()]


def _rules(items: list[dict], model: type[FileMatch], message: Callable[[int], Message]) -> list[dict]:
    out = []
    for n, item in enumerate(items, 1):
        try:
            clean = {k: _patterns(v) if isinstance(v, list) else v.strip() for k, v in item.items()}
            out.append(model.model_validate(clean).model_dump())
        except ValidationError as exc:
            raise ControlError(message(n)) from exc
    return out


def _option_changes(cfg: TargetConfig, body: TargetOptions) -> dict[str, object]:
    """body 送來的進階項目中和現在不同的，以「外層.內層」表示。"""
    asked = flatten(body.model_dump(include=OPTION_NAMES, exclude_unset=True))
    if "include" in asked:
        include = [clean_pattern(x, everywhere=False) for x in _patterns(asked["include"])]
        asked["include"] = merge_list(cfg.include, include) or ["**"]
    if "exclude" in asked:
        asked["exclude"] = merge_list(cfg.exclude, [clean_pattern(x) for x in _patterns(asked["exclude"])])
    if "sensitive_extra" in body.model_fields_set:
        builtin = [x for x in cfg.sensitive if x in DEFAULT_SENSITIVE]
        extra = [clean_pattern(x) for x in _patterns(body.sensitive_extra)]
        asked["sensitive"] = merge_list(cfg.sensitive, builtin + extra)
    now = cfg.model_dump()
    for key, model, message in (("tag_rules", TagRule, lambda n: Message("server.rule_invalid_tag", n=n)),
                                ("replaceable", FileMatch, lambda n: Message("server.rule_invalid_replace", n=n))):
        if key in asked:
            asked[key] = merge_list(now[key], _rules(asked[key], model, message))
    return {k: v for k, v in asked.items() if v != pick(now, k)}


def _confirm(warnings: list[Message], confirmed: bool) -> None:
    if warnings and not confirmed:
        raise NeedsConfirm(_joined(warnings), "options")


def _joined(warnings: list[Message]) -> Message:
    joined = warnings[0]
    for more in warnings[1:]:  # 串接的標點也依語言而定
        joined = Message("server.joined_warnings", first=joined, second=more)
    return joined


def _option_warnings(cfg: TargetConfig, changes: dict[str, object], new: bool = False) -> list[Message]:
    out = []
    if changes.get("text_snippet"):
        out.append(Message("server.warn_snippet"))
    if set(cfg.sensitive) - set(changes.get("sensitive", cfg.sensitive)):
        out.append(Message("server.warn_sensitive_removed"))
    if not new and _shorter(cfg.history_days, changes.get("history_days", cfg.history_days)):
        out.append(Message("server.warn_history_shorter", days=changes["history_days"]))
    now = cfg.model_dump()
    if changes.get("replace_identical") or any(r not in now["replaceable"] for r in changes.get("replaceable", [])):
        out.append(Message("server.warn_replace"))
    if any(changes.get(k, now[k]) > now[k] for k in LIMITS) or changes.get("min_idle_minutes", 10**9) < now["min_idle_minutes"]:
        out.append(Message("server.warn_limits"))
    if changes.get("follow_symlinks"):
        out.append(Message("server.warn_symlinks"))
    return out


def _target_view(t: TargetConfig, advanced: list[str], row: ScanTarget | None, run: ScanRun | None,
                 files: int | None) -> dict:
    p = t.max_perms
    return {
        "name": t.name, "root": str(t.root), "enabled": t.enabled, "cron": t.cron, "full_cron": t.full_cron,
        "min_display": t.min_display, "rename": p.rename, "remove": p.remove, "auto_approve": t.auto_approve_organize,
        **t.model_dump(include=OPTION_NAMES),
        "sensitive_extra": [x for x in t.sensitive if x not in DEFAULT_SENSITIVE],
        "sensitive_builtin": [x for x in t.sensitive if x in DEFAULT_SENSITIVE],
        "advanced": advanced, "synced": row is not None, "files": files,
        "scan": None if run is None else {
            "id": run.id, "status": run.status, "mode": run.mode, "notes": run.notes, "scanned": run.scanned,
            "queued_at": dt_to_iso(run.queued_at), "finished_at": dt_to_iso(run.finished_at)},
    }


def _check_permanent(remove: str | None, before: str | None, confirmed: bool) -> None:
    """把 key 改成永久移除（D42）前要再確認一次，避免在選單誤選；原本就是永久移除的不再問。"""
    if remove == "permanent" and before != "permanent" and not confirmed:
        raise BadRequest(Message("server.confirm_permanent"))


def _scope_map(scope: dict[str, list[str]] | None, targets: list[str] | None) -> dict[str, list[str]] | None:
    """{target: [目錄]} → 與 CLI `--scope` 相同的驗證與正規化（parse_scope）。"""
    if not scope:
        return None
    entries = [f"{t}:{p}" for t, paths in scope.items() for p in paths]
    return parse_scope(entries, targets) if entries else None


def _cell(v: object) -> object:
    """CSV 儲存格：以 = + - @（含全形）、定位字元或換行開頭的文字加上 '，避免 Excel 當成公式執行。
    儲存格中間的分號、定位字元與換行之後也一樣：清單分隔符號不是逗號的地區，Excel 會從那裡拆成新的一格。
    紀錄中有外部可控的文字（例如 /ui 登入失敗時輸入的帳號）。"""
    if not isinstance(v, str):
        return v
    v = re.sub(r"""([;\t\r\n][\s"]*)(?=[=+\-@＝＋－＠])""", r"\1'", v)
    return "'" + v if re.match(r"""[\t\r\n]|[\s"]*[=+\-@＝＋－＠]""", v) else v


def _key_view(s: Session, k: ApiKey) -> dict:
    p = key_perms(k)
    return {
        "name": k.name, "prefix": k.key_prefix, "revoked": k.revoked_at is not None,
        "disabled": k.disabled_at is not None,
        "targets": k.allowed_targets, "preset": p.label, "rename": p.rename, "remove": p.remove,
        "display": k.display_mode, "can_trigger_scan": k.can_trigger_scan, "scope": k.scope,
        "created": dt_to_iso(k.created_at),
        "limited": [{"target": t.name, "preset": actual.label, "rename": actual.rename, "remove": actual.remove,
                     "display": display} for t, actual, display in capped_targets(s, k)],
    }


def _audit_view(r: AuditLog) -> dict:
    return {"id": r.id, "ts": dt_to_iso(r.ts), "interface": r.interface, "api_key": key_name(r), "caller": r.caller,
            "tool": r.tool, "status": r.status, "result_count": r.result_count, "duration_ms": r.duration_ms,
            "error": r.error, "params": r.params}


def open_web_page(sf: sessionmaker[Session], controller: Controller) -> dict:
    """用一次性連結開啟唯讀網頁（D60）；「服務」頁與系統匣選單共用。"""
    if controller.responding() is None:
        raise ControlError(Message("server.web_not_running"))
    with sf() as s:
        ticket = webauth.create_ticket(s)
    if not controller.verify(sf, ticket):
        raise ControlError(Message("server.web_not_verified", port=controller.port))
    if not open_private(f"http://127.0.0.1:{controller.port}/ui/open?t={ticket}"):
        raise ControlError(Message("server.browser_failed", url=f"http://127.0.0.1:{controller.port}/ui"))
    return {"ok": True}


def create_admin_app(sf: sessionmaker[Session], settings: Settings, controller: Controller, port: int,
                     token: str, clock: Callable[[], float] = time.perf_counter, approvals: bool = False) -> FastAPI:
    """port：這個管理端點自己的埠（用來檢查 Host 與 Origin）。token：一次性啟動 token。
    approvals：計畫確認視窗用，加上核准與拒絕的端點（D54）。"""
    app = FastAPI(title="FileAtlas App", docs_url=None, redoc_url=None, openapi_url=None)
    allowed_host = f"127.0.0.1:{port}"
    origin = f"http://{allowed_host}"
    state = {"token": token, "session": None, "key": None, "claim": None, "download": None}
    app.state.pick_folder = None  # 有原生視窗時由 launcher 換成資料夾對話框；瀏覽器模式直接輸入路徑
    app.state.updater = Updater()  # 測試時換成不連線的
    app.state.window_action = None  # 視窗沒有標題列時由 launcher 換成最小化／最大化／關閉（D57）
    controller.sf = sf
    targets_file = TargetsFile(controller.config)
    db = make_url(settings.database_url)
    own_files = [controller.config] + ([Path(db.database)] if db.drivername.startswith("sqlite") and db.database else [])
    caller = current_user()

    def lang_of(request: Request) -> str:
        return request_language(request.headers.get("accept-language"))

    def refuse(request: Request, reason: Message) -> JSONResponse:
        return JSONResponse({"detail": localize(reason, lang_of(request))}, status_code=403)

    def same(given: str | None, expected: str | None) -> bool:
        return bool(given and expected) and secrets.compare_digest(given.encode(), expected.encode())

    def has_key(request: Request) -> bool:
        if request.url.path == "/api/audit.csv":
            if not same(request.query_params.get("ticket"), state["download"]):
                return False
            state["download"] = None  # 一次性
            return True
        return same(request.headers.get(KEY_HEADER), state["key"])

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse({"detail": localize(exc.detail, lang_of(request))}, status_code=exc.status_code,
                            headers=exc.headers)

    @app.middleware("http")
    async def _guard(request: Request, call_next):  # noqa: ANN001, ANN202
        if request.headers.get("host") != allowed_host:
            return refuse(request, Message("server.local_only"))
        if request.method != "GET":
            if request.headers.get(APP_HEADER) != "1":
                return refuse(request, Message("server.missing_header", header="X-FileAtlas-App"))
            if request.headers.get("origin") not in (None, origin):
                return refuse(request, Message("server.other_origin"))
        path = request.url.path
        if path.startswith("/api/") and path != "/api/session" and not has_key(request):
            return JSONResponse({"detail": localize(Message("server.reopen_app"), lang_of(request))}, status_code=401)
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    def require(session: str | None) -> None:
        if state["session"] is None or session is None or not secrets.compare_digest(session, state["session"]):
            raise HTTPException(401, detail=Message("server.reopen_app"))

    def audit(action: str, params: dict, status: str, error: str | None, t0: float) -> None:
        with sf() as s:
            s.add(AuditLog(api_key_id=None, caller=caller, interface="app", tool=action, params=params,
                           duration_ms=int((clock() - t0) * 1000), status=status, error=error))
            s.commit()

    def act(action: str, params: dict, fn: Callable[[], dict]) -> dict:
        """執行一個寫入操作並寫 audit；ServiceError／ControlError 轉成 400。"""
        t0 = clock()
        try:
            result = fn()
        except (ServiceError, ControlError) as exc:
            audit(action, params, "error", str(exc), t0)
            what = getattr(exc, "what", "")
            raise HTTPException(getattr(exc, "http_status", 400), detail=exc.args[0] if exc.args else str(exc),
                                headers={CONFIRM_HEADER: what} if what else None) from exc
        except Exception as exc:
            audit(action, params, "error", f"{type(exc).__name__}: {exc}", t0)
            raise
        audit(action, params, "ok", None, t0)
        return result

    @app.get("/auth", include_in_schema=False)
    def auth(t: str = "") -> Response:
        if state["token"] is None or not secrets.compare_digest(t, state["token"]):
            lang = saved_language(controller.config)
            return HTMLResponse(LINK_USED.format(lang=lang, **{k: text(lang, f"server.link_used.{k}")
                                                               for k in ("title", "heading", "once")},
                command=text(lang, "server.link_used.command", command="<code>fileatlas app</code>")), status_code=401)
        state["token"] = None  # 一次性
        state["session"], state["key"], state["claim"] = (secrets.token_urlsafe(32) for _ in range(3))
        r = RedirectResponse(f"/#claim={state['claim']}{'/approve' if approvals else ''}", status_code=303)
        r.set_cookie(COOKIE, state["session"], httponly=True, samesite="strict", path="/")
        return r

    @app.post("/api/session")
    def claim(body: ClaimIn, fa_app: Sess = None) -> dict:
        """頁面載入時領取 key。要有只交給這個頁面的領取憑證，而且只給一次：拿到 cookie 的其他程式領不到。"""
        require(fa_app)
        if not same(body.claim, state["claim"]):
            raise HTTPException(401, detail=Message("server.reopen_app"))
        state["claim"] = None
        return {"key": state["key"]}

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "app.html", media_type="text/html; charset=utf-8")

    @app.get("/api/language")
    def language(fa_app: Sess = None) -> dict:
        require(fa_app)
        return {"language": saved_language(controller.config)}

    @app.post("/api/language")
    def language_set(body: LanguageIn, fa_app: Sess = None) -> dict:
        require(fa_app)

        def run() -> dict:
            if body.language not in languages():
                raise ControlError(Message("server.unknown_language", language=body.language))
            try:
                controller.config.with_name("language").write_text(body.language + "\n", encoding="utf-8")
            except OSError as exc:
                raise ControlError(Message("server.language_not_saved", error=exc.strerror or str(exc))) from exc
            return {"language": body.language}

        return act("app.language", {"language": body.language}, run)

    # ---- 服務 -------------------------------------------------------------

    def service_info(request: Request) -> dict:
        snap = targets_file.snapshot()
        return {"platform": service_platform(), "port": controller.port, "config": str(controller.config),
                "config_error": localize(snap.reason, lang_of(request)) if snap.settings is None else None, "run_mode": settings.run_mode,
                "idle_minutes": (snap.settings or settings).ephemeral_idle_minutes, "user": caller, "lan_urls": lan_urls(snap),
                "folder_warning": localize(shared_program_warning(), lang_of(request))}

    @app.get("/api/service")
    def service(request: Request, fa_app: Sess = None) -> dict:
        """不必查詢服務狀態就知道的部分，讓「服務」頁先顯示；狀態要等系統工具與埠的回應，由 /api/status 補上。"""
        require(fa_app)
        return service_info(request)

    @app.get("/api/status")
    def status(request: Request, fa_app: Sess = None) -> dict:
        require(fa_app)
        return {**service_info(request), **controller.status().as_dict()}

    def lan_enabled(snap: Snapshot) -> bool:
        return (snap.settings or settings).lan_access

    def lan_urls(snap: Snapshot) -> list[str]:
        """其他電腦連線用的 MCP 網址；沒有開放區域網路時是空的。"""
        return [f"http://{a}:{controller.port}/mcp" for a in lan_addresses()] if lan_enabled(snap) else []

    @app.get("/api/connect")
    def connect(fa_app: Sess = None) -> dict:
        """agent 連線設定要用的值；設定檔不在預設位置時，agent 要用環境變數指定。"""
        require(fa_app)
        cmd = mcp_command()
        config = Path(controller.config).resolve()
        return {"command": cmd.program, "args": list(cmd.args),
                "lan_urls": lan_urls(targets_file.snapshot()),
                "config": None if config == default_config_path().resolve() else str(config),
                "url": f"http://127.0.0.1:{controller.port}/mcp", "windows": sys.platform == "win32"}

    @app.post("/api/service/resident")
    def resident(enable: bool, fa_app: Sess = None) -> dict:
        require(fa_app)
        if enable:
            return act("app.service.resident_on", {}, lambda: (controller.enable_resident(), {"ok": True})[1])
        return act("app.service.resident_off", {}, lambda: {"removed": controller.disable_resident()})

    @app.post("/api/service/ephemeral")
    def ephemeral(start: bool, fa_app: Sess = None) -> dict:
        require(fa_app)
        if start:
            return act("app.service.ephemeral_start", {}, lambda: {"pid": controller.start_ephemeral()})
        return act("app.service.ephemeral_stop", {}, lambda: {"stopped": controller.stop_ephemeral()})

    # ---- 掃描資料夾（D45）------------------------------------------------------

    @app.get("/api/config/targets")
    def config_targets(request: Request, fa_app: Sess = None) -> dict:
        require(fa_app)
        snap = targets_file.snapshot()
        with sf() as s:
            rows = {t.name: t for t in s.scalars(select(ScanTarget))}
            if snap.settings is not None:
                cfgs = snap.settings.targets
            else:  # 設定檔有錯誤：顯示服務仍在使用的設定
                cfgs = [target_config(t) for t in rows.values()]
            items = []
            for cfg in sorted(cfgs, key=lambda c: c.name.lower()):
                row = rows.get(cfg.name)
                run = files = None
                if row is not None:
                    run = s.scalar(select(ScanRun).where(ScanRun.target_id == row.id).order_by(ScanRun.id.desc()).limit(1))
                    files = s.scalar(select(Entry.subtree_files).where(Entry.target_id == row.id, Entry.rel_path == ""))
                items.append(_target_view(cfg, snap.advanced.get(cfg.name, []), row, run, files))
        return {"digest": snap.digest, "config": str(controller.config), "editable": snap.reason is None,
                "reason": localize(snap.reason, lang_of(request)), "unknown": localize(snap.unknown, lang_of(request)),
                "can_pick": app.state.pick_folder is not None,
                "sensitive_builtin": DEFAULT_SENSITIVE, "items": items}

    def sync(new: Settings, real_roots: dict[str, str] | None = None) -> None:
        for attempt in (1, 2):  # 服務可能同時在套用同一份設定而先寫入
            try:
                with sf() as s:
                    sync_targets(s, new, real_roots)
                return
            except SQLAlchemyError as exc:
                if attempt == 2:
                    raise ControlError(
                        Message("server.saved_not_applied")) from exc

    def current() -> Settings:
        snap = targets_file.snapshot()
        if snap.reason is not None or snap.settings is None:
            raise ControlError(snap.reason or Message("server.config_uneditable"))
        return snap.settings

    @app.post("/api/config/targets")
    def config_target_add(body: TargetIn, fa_app: Sess = None) -> dict:
        require(fa_app)
        params = body.model_dump(exclude={"digest"}, exclude_unset=True)

        def run() -> dict:
            now = current()
            if any(t.name == body.name for t in now.targets):
                raise ControlError(Message("server.target_name_exists", name=body.name))
            root, warnings = check_root(body.root, now.targets, own_files)
            real = real_root(root)  # 同意的是現在這個位置：存檔之前被換掉的話，掃描時會發現
            with sf() as s:  # 從設定檔拿掉的 target，索引仍在；換了位置會把舊檔案全部當成刪除
                old = s.scalar(select(ScanTarget.root_path).where(ScanTarget.name == body.name))
            if old is not None and Path(old) != root:
                raise ControlError(Message("server.target_name_used", name=body.name, root=old))
            _check_auto_approve(False, body.auto_approve and body.rename, body.confirm_auto_approve)
            fresh = TargetConfig(name=body.name, root=root)
            options = _option_changes(fresh, body)
            _confirm(_option_warnings(fresh, options, new=True), body.confirm_options)
            if warnings and not body.confirm_location:
                raise NeedsConfirm(Message("server.confirm_location", warnings=_joined(warnings)), "location")
            values = {"name": body.name, "root": root.as_posix(), "cron": body.cron, "min_display": body.min_display,
                      **{"max_mode": "observe", **permission_changes(fresh, body.rename, body.remove)},
                      "auto_approve_organize": body.auto_approve, **options}
            sync(targets_file.add(body.digest, values), {body.name: real})
            return {"ok": True}

        return act("app.target.create", params, run)

    @app.post("/api/config/targets/{name}")
    def config_target_edit(name: str, body: TargetEdit, fa_app: Sess = None) -> dict:
        require(fa_app)
        asked = body.model_dump(exclude={"digest", "confirm_auto_approve", "confirm_options"}, exclude_unset=True)
        params: dict = {"name": name, **asked}

        def run() -> dict:
            now = current()
            cfg = next((t for t in now.targets if t.name == name), None)
            if cfg is None:
                raise ControlError(Message("server.target_not_in_config", name=name))
            changes = permission_changes(cfg, body.rename, body.remove)
            for key, value in (("cron", body.cron), ("min_display", body.min_display), ("enabled", body.enabled),
                               ("auto_approve_organize", body.auto_approve)):
                if value is not None and value != getattr(cfg, key):
                    changes[key] = value
            options = _option_changes(cfg, body)
            changes |= options
            params["before"] = {k: pick(cfg.model_dump(mode="json"), k) for k in changes}
            params["after"] = changes
            if changes.get("enabled"):
                check_overlap(cfg.root, [t for t in now.targets if t.name != name])
            auto = changes.get("auto_approve_organize", cfg.auto_approve_organize)
            rename = cfg.max_perms.rename if body.rename is None else body.rename
            _check_auto_approve(cfg.auto_approve_organize and cfg.max_perms.rename, auto and rename,
                                body.confirm_auto_approve)
            _confirm(_option_warnings(cfg, options), body.confirm_options)
            if changes:
                sync(targets_file.edit(body.digest, name, changes))
            return {"ok": True}

        return act("app.target.edit", params, run)

    @app.post("/api/config/targets/{name}/scan")
    def config_target_scan(name: str, fa_app: Sess = None) -> dict:
        """立即掃描：只把增量掃描排進佇列，由服務執行。全量掃描仍只在 CLI。"""
        require(fa_app)

        def run() -> dict:
            with sf() as s:
                row = s.scalar(select(ScanTarget).where(ScanTarget.name == name))
                if row is None or not row.enabled:
                    raise ControlError(Message("server.scan_unavailable", name=name))
                r = enqueue(s, row.id, "manual")
                return {"run_id": r.run.id, "already_pending": r.already_pending}

        return act("app.scan", {"name": name}, run)

    @app.get("/api/config/port")
    def config_port(request: Request, fa_app: Sess = None) -> dict:
        require(fa_app)
        snap = targets_file.snapshot()
        return {"digest": snap.digest, "config": str(controller.config), "editable": snap.reason is None,
                "reason": localize(snap.reason, lang_of(request)), "unknown": localize(snap.unknown, lang_of(request)),
                "port": controller.port, "lan": lan_enabled(snap),
                "settings": (snap.settings or settings).model_dump(include=SETTING_NAMES),
                "ask": (snap.settings or settings).ask_before_run,
                "windows": sys.platform == "win32"}

    @app.post("/api/config/port")
    def config_port_set(body: PortIn, fa_app: Sess = None) -> dict:
        """修改服務使用的埠；由 App 管理的服務會重新啟動。"""
        require(fa_app)
        return act("app.config.port", {"before": controller.port, "after": body.port}, lambda: {
            "restarted": controller.change_port(body.port, lambda: targets_file.set_port(body.digest, body.port)),
            "port": body.port})

    @app.post("/api/config/lan")
    def config_lan_set(body: LanIn, fa_app: Sess = None) -> dict:
        """開啟或關閉區域網路連線（D48）；由 App 管理的服務會重新啟動。"""
        require(fa_app)

        def run() -> dict:
            if body.enabled and not body.confirm:
                raise NeedsConfirm(Message("server.confirm_lan"))
            return {"restarted": controller.change_settings(lambda: targets_file.set_lan(body.digest, body.enabled)),
                    "enabled": body.enabled}

        return act("app.config.lan", {"enabled": body.enabled}, run)

    @app.post("/api/config/settings")
    def config_settings_set(body: SettingsIn, fa_app: Sess = None) -> dict:
        """修改服務的其他設定（D53）；服務啟動時才讀取，所以由 App 管理的服務會重新啟動。"""
        require(fa_app)
        params: dict = {}

        def run() -> dict:
            now = current().model_dump(include=SETTING_NAMES)
            asked = flatten(body.model_dump(include=SETTING_NAMES, exclude_unset=True))
            changes = {k: v for k, v in asked.items() if v != pick(now, k)}
            params.update(before={k: pick(now, k) for k in changes}, after=changes)
            if _shorter(now["audit_days"], changes.get("audit_days", now["audit_days"])):
                _confirm([Message("server.warn_audit_shorter", days=changes["audit_days"])], body.confirm)
            return {"restarted": bool(changes) and controller.change_settings(
                lambda: targets_file.set(body.digest, changes))}

        return act("app.config.settings", params, run)

    @app.post("/api/config/ask")
    def config_ask_set(body: AskIn, fa_app: Sess = None) -> dict:
        """執行計畫前是否先問使用者（D55）；立即生效，不用重新啟動。"""
        require(fa_app)

        def run() -> dict:
            if not body.ask and not body.confirm:
                raise NeedsConfirm(Message("server.confirm_no_ask"))
            sync(targets_file.set_ask(body.digest, body.ask))
            return {"ask": body.ask}

        return act("app.config.ask", {"ask": body.ask}, run)

    # ---- 更新（D58）----------------------------------------------------------

    def update_state(request: Request) -> dict:
        s = app.state.updater.state()
        return {**s, "error": localize(s["error"], lang_of(request)) if s["error"] else None}

    @app.get("/api/update")
    def update(request: Request, fa_app: Sess = None) -> dict:
        """只回報目前狀態，不連線。"""
        require(fa_app)
        return update_state(request)

    @app.post("/api/update/check")
    def update_check(request: Request, fa_app: Sess = None) -> dict:
        """使用者按下「檢查更新」才連線到 GitHub。"""
        require(fa_app)
        act("app.update.check", {}, app.state.updater.check)
        return update_state(request)

    @app.post("/api/update/install")
    def update_install(body: UpdateIn, request: Request, fa_app: Sess = None) -> dict:
        require(fa_app)

        def run() -> dict:
            if not body.confirm:
                raise NeedsConfirm(Message("server.confirm_update"))
            with sf() as s:  # 安裝程式會直接結束服務：搬移檔案途中被中斷要人工恢復
                if s.scalar(select(func.count()).select_from(Plan).where(Plan.status == "executing")):
                    raise ControlError(Message("server.update_plan_running"))
            app.state.updater.install(body.version)
            return {}

        act("app.update.install", {"version": body.version}, run)
        return update_state(request)

    @app.post("/api/update/page")
    def update_page(fa_app: Sess = None) -> dict:
        require(fa_app)
        return act("app.update.page", {}, lambda: {"ok": webbrowser.open(PAGE)})

    @app.post("/api/open-project")
    def open_project(fa_app: Sess = None) -> dict:
        """「關於」頁的專案網址：固定的位置，不接受畫面傳來的網址。"""
        require(fa_app)
        return act("app.project.open", {}, lambda: {"ok": webbrowser.open(PROJECT)})

    @app.post("/api/open-web")
    def open_web(fa_app: Sess = None) -> dict:
        """用預設瀏覽器開啟唯讀網頁並自動登入（D60）；連結只能用一次，不回傳給前端也不寫入紀錄。"""
        require(fa_app)

        return act("app.web.open", {}, lambda: open_web_page(sf, controller))

    @app.post("/api/pick-folder")
    def pick_folder(fa_app: Sess = None) -> dict:
        require(fa_app)
        if app.state.pick_folder is None:
            raise HTTPException(404, detail=Message("server.no_folder_dialog"))
        return {"path": app.state.pick_folder()}

    @app.get("/api/window")
    def window_controls(fa_app: Sess = None) -> dict:
        require(fa_app)
        return {"controls": app.state.window_action is not None}

    @app.post("/api/window")
    def window_action(body: WindowIn, fa_app: Sess = None) -> dict:
        """代替標題列的按鈕；只影響視窗，不是寫入，所以不寫 audit。"""
        require(fa_app)
        if app.state.window_action is None:
            raise HTTPException(404)
        app.state.window_action(body.action)
        return {"ok": True}

    @app.post("/api/open-config")
    def open_config(fa_app: Sess = None) -> dict:
        require(fa_app)
        return act("app.config.open", {}, lambda: (controller.open_config(), {"ok": True})[1])

    # ---- target 與目錄樹（只讀索引，不走訪檔案系統）------------------------------

    @app.get("/api/targets")
    def targets(fa_app: Sess = None) -> dict:
        require(fa_app)
        with sf() as s:
            items = []
            for t in s.scalars(select(ScanTarget).order_by(ScanTarget.name)):
                limit = target_config(t).max_perms
                items.append({"name": t.name, "enabled": t.enabled, "root": t.root_path,
                              "max_rename": limit.rename, "max_remove": limit.remove, "min_display": t.min_display})
        return {"items": items}

    @app.get("/api/targets/{target}/dirs")
    def dirs(target: str, path: str = "", fa_app: Sess = None) -> dict:
        """某個資料夾底下的子資料夾（白名單勾選用）。"""
        require(fa_app)
        with sf() as s:
            t = s.scalar(select(ScanTarget).where(ScanTarget.name == target))
            if t is None:
                raise HTTPException(404, detail=Message("server.target_not_found", name=target))
            parent = s.scalar(select(Entry).where(Entry.target_id == t.id, Entry.rel_path == path,
                                                  Entry.kind == "dir"))
            if parent is None:
                raise HTTPException(404, detail=Message("server.folder_not_indexed", path=path or '/'))
            kids = list(s.scalars(select(Entry).where(Entry.parent_id == parent.id, Entry.kind == "dir")
                                  .order_by(func.lower(Entry.name))))
            return {"target": target, "path": path, "items": [
                {"name": k.name, "path": k.rel_path, "files": k.subtree_files or 0, "size": k.subtree_size or 0,
                 "has_dirs": bool(k.subtree_dirs)} for k in kids]}

    # ---- API key ----------------------------------------------------------

    @app.get("/api/keys")
    def keys(fa_app: Sess = None) -> dict:
        require(fa_app)
        with sf() as s:
            return {"items": [_key_view(s, k) for k in s.scalars(select(ApiKey).order_by(ApiKey.name))]}

    @app.post("/api/keys")
    def key_create(body: KeyIn, fa_app: Sess = None) -> dict:
        require(fa_app)

        def run() -> dict:
            _check_permanent(body.remove, None, body.confirm_permanent)
            with sf() as s:
                scope = _scope_map(body.scope, body.targets)
                row, plaintext = create_key(s, body.name, body.targets, body.preset, body.display,
                                            body.can_trigger_scan, body.rename, body.remove, scope)
                return {"key": _key_view(s, row), "plaintext": plaintext}  # 明文只在這裡出現一次

        params = body.model_dump()
        return act("app.apikey.create", params, run)

    @app.post("/api/keys/{name}")
    def key_edit(name: str, body: KeyEdit, fa_app: Sess = None) -> dict:
        require(fa_app)

        def run() -> dict:
            with sf() as s:
                row = s.scalar(select(ApiKey).where(ApiKey.name == name))
                _check_permanent(body.remove, row.remove_level if row else None, body.confirm_permanent)
                scope = _scope_map(body.scope, row.allowed_targets if row else None)
                clear = body.clear_scope or (body.scope is not None and scope is None)
                row = edit_key(s, name, None, body.rename, body.remove, body.display, scope, clear)
                return {"key": _key_view(s, row)}

        return act("app.apikey.edit", {"name": name, **body.model_dump()}, run)

    @app.post("/api/keys/{name}/revoke")
    def key_revoke(name: str, fa_app: Sess = None) -> dict:
        require(fa_app)

        def run() -> dict:
            with sf() as s:
                if not revoke_key(s, name):
                    raise HTTPException(404, detail=Message("server.key_not_found", name=name))
            return {"ok": True}

        return act("app.apikey.revoke", {"name": name}, run)

    @app.post("/api/keys/{name}/rotate")
    def key_rotate(name: str, fa_app: Sess = None) -> dict:
        require(fa_app)

        def run() -> dict:
            with sf() as s:
                row, plaintext = rotate_key(s, name)
                return {"key": _key_view(s, row), "plaintext": plaintext}  # 新明文只在這裡出現一次

        return act("app.apikey.rotate", {"name": name}, run)

    def switch_key(name: str, disabled: bool) -> dict:
        def run() -> dict:
            with sf() as s:
                return {"key": _key_view(s, set_key_disabled(s, name, disabled))}

        return act(f"app.apikey.{'disable' if disabled else 'enable'}", {"name": name}, run)

    @app.post("/api/keys/{name}/disable")
    def key_disable(name: str, fa_app: Sess = None) -> dict:
        require(fa_app)
        return switch_key(name, True)

    @app.post("/api/keys/{name}/enable")
    def key_enable(name: str, fa_app: Sess = None) -> dict:
        require(fa_app)
        return switch_key(name, False)

    # ---- agent 紀錄 ---------------------------------------------------------

    def query_audit(since: str | None, until: str | None, key: str | None, tool: str | None, status: str | None,
                    interface: str | None, limit: int, before: int | None = None) -> list[AuditLog]:
        try:
            since_dt: datetime | None = parse_iso(since, "since")
            until_dt: datetime | None = parse_iso(until, "until")
        except ServiceError as exc:
            raise HTTPException(400, detail=exc.args[0]) from exc
        with sf() as s:
            return list_audit(s, since_dt, until_dt, key or None, tool or None, status or None, interface or None,
                              max(1, min(limit, MAX_AUDIT)), before)

    @app.get("/api/audit")
    def audit_list(fa_app: Sess = None, since: str | None = None, until: str | None = None, key: str | None = None,
                   tool: str | None = None, status: str | None = None, interface: str | None = None,
                   limit: int = 50, cursor: int | None = None) -> dict:
        require(fa_app)
        limit = max(1, min(limit, MAX_AUDIT - 1))
        rows = query_audit(since, until, key, tool, status, interface, limit + 1, cursor)  # 多取一筆：還有沒有下一頁
        items = [_audit_view(r) for r in rows[:limit]]
        return {"items": items, "count": len(items), "next_cursor": str(items[-1]["id"]) if len(rows) > limit else None}

    @app.post("/api/audit/ticket")
    def audit_ticket(fa_app: Sess = None) -> dict:
        """下載 CSV 用的一次性 ticket。"""
        require(fa_app)
        state["download"] = secrets.token_urlsafe(32)
        return {"ticket": state["download"]}

    @app.get("/api/audit.csv")
    def audit_csv(fa_app: Sess = None, since: str | None = None, until: str | None = None, key: str | None = None,
                  tool: str | None = None, status: str | None = None, interface: str | None = None,
                  limit: int = MAX_AUDIT) -> Response:
        require(fa_app)
        rows = query_audit(since, until, key, tool, status, interface, limit)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["ts", "interface", "api_key", "caller", "tool", "status", "result_count", "duration_ms", "error", "params"])
        for r in rows:
            v = _audit_view(r)
            w.writerow([_cell(x) for x in (
                v["ts"], v["interface"], v["api_key"], v["caller"], v["tool"], v["status"], v["result_count"], v["duration_ms"],
                v["error"] or "", "" if v["params"] is None else json.dumps(v["params"], ensure_ascii=False))])
        # BOM：Excel 以 UTF-8 開啟中文
        return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="fileatlas-audit.csv"'})

    # ---- 計畫確認視窗（D54）---------------------------------------------------

    if approvals:
        app.state.close_window = None  # 由 launcher 換成關閉視窗的函式

        @app.get("/api/approvals")
        def approvals_list(fa_app: Sess = None) -> dict:
            require(fa_app)
            with sf() as s:
                return plan_approvals.list_pending(s)

        @app.get("/api/approvals/{plan_id}")
        def approvals_detail(plan_id: int, skip: Annotated[str, Query(pattern=r"^(\d{1,6}(,\d{1,6})*)?$")] = "",
                             fa_app: Sess = None) -> dict:
            require(fa_app)
            with sf() as s:
                try:
                    return plan_approvals.plan_detail(s, plan_id, {int(x) for x in skip.split(",") if x})
                except ControlError as exc:
                    raise HTTPException(404, detail=exc.args[0]) from exc

        @app.post("/api/approvals/{plan_id}/approve")
        def approvals_approve(plan_id: int, body: ApproveIn, fa_app: Sess = None) -> dict:
            require(fa_app)

            def run() -> dict:
                with sf() as s:
                    return plan_approvals.approve(s, plan_id, body.files, set(body.skip))

            return act("plan.approve", {"plan_id": plan_id, "files": body.files, "skip": sorted(set(body.skip))}, run)

        @app.post("/api/approvals/{plan_id}/reject")
        def approvals_reject(plan_id: int, fa_app: Sess = None) -> dict:
            require(fa_app)

            def run() -> dict:
                with sf() as s:
                    return plan_approvals.reject(s, plan_id)

            return act("plan.reject", {"plan_id": plan_id}, run)

        @app.post("/api/close")
        def close_window(fa_app: Sess = None) -> dict:
            require(fa_app)
            if app.state.close_window is not None:
                app.state.close_window()
            return {"ok": True}

    if (STATIC / "assets").is_dir():
        class _Assets(StaticFiles):
            async def get_response(self, path: str, scope) -> Response:  # noqa: ANN001
                response = await super().get_response(path, scope)
                if response.status_code == 200:
                    response.headers["Cache-Control"] = IMMUTABLE
                return response

        app.mount("/assets", _Assets(directory=STATIC / "assets"), name="assets")
    app.mount("/locales", StaticFiles(directory=LOCALES), name="locales")  # 介面文字（D49），不需要登入
    return app
