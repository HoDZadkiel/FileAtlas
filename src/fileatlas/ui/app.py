"""唯讀網頁介面（M8／M9，D30、D31）：`serve` 掛在 /ui。

- 靜態頁面：Vue 3 + Vite 的建置產物（原始碼在 src/web/，產物 commit 在 static/，執行期不需要 Node、
  不載入外部資源）。`/ui/` 回傳 index.html，`/ui/assets/*` 檔名含 hash，可長期快取
- /ui/open：設定 App 的一次性連結（D60），換成同樣的 cookie 與 key
- /ui/api/*：帳密登入發 HttpOnly cookie 與只有頁面知道的 key（存在 localStorage，分埠；每個要求以 X-FileAtlas-Key 送出）。
  cookie 不分埠，127.0.0.1 其他埠上的程式也收得到，所以只有 cookie 不能查詢，也不能再領取 key。
  其餘全是 GET，一律轉給 AtlasService（interface="web"），
  所以和 REST / MCP 一樣經過驗證、masking 與 audit。service 端只允許唯讀 tool（WEB_TOOLS）
- 不提供提出 Plan、核准、還原、purge，也不提供檔案內容、下載或預覽
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import Cookie, Depends, FastAPI, Header, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from fileatlas.i18n import LOCALES, Message, localize, request_language, text
from fileatlas.services import webauth
from fileatlas.services.atlas import AtlasService
from fileatlas.services.errors import Forbidden, ServiceError, Unauthorized

COOKIE = "fa_session"
BROWSER_COOKIE = "fa_browser"  # 這個瀏覽器以哪個帳號登入過（webauth.remember_browser），只在登入時送出
BROWSER_DAYS = 90
CSRF_HEADER = "x-fileatlas"  # POST 必須帶這個標頭：跨站表單送不出自訂標頭，跨站 fetch 會被 CORS 預檢擋下
STATIC = Path(__file__).parent / "static"
ASSETS = STATIC / "assets"
IMMUTABLE = "public, max-age=31536000, immutable"  # /ui/assets/* 檔名含內容 hash
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

LINK_EXPIRED = """<!DOCTYPE html>
<html lang="{lang}">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark"><title>FileAtlas</title></head>
<body>
<h1>{heading}</h1>
<p>{once}</p>
</body>
</html>
"""


async def _session_token(fa_session: Annotated[str | None, Cookie(alias=COOKIE)] = None,
                         x_fileatlas_key: Annotated[str | None, Header()] = None) -> str | None:
    """cookie 與頁面的 key 合起來才是 session 的 token。"""
    return f"{fa_session}.{x_fileatlas_key}" if fa_session and x_fileatlas_key else None


Session = Annotated[str | None, Depends(_session_token)]


class _HashedAssets(StaticFiles):
    """/ui/assets：檔名含內容 hash，成功回應可長期快取（其餘回應維持 no-store）。"""

    async def get_response(self, path: str, scope) -> Response:  # noqa: ANN001
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = IMMUTABLE
        return response


class LoginIn(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=1024)


def create_ui(svc: AtlasService) -> FastAPI:
    app = FastAPI(title="FileAtlas UI", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def _headers(request: Request, call_next):  # noqa: ANN001, ANN202
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    @app.exception_handler(ServiceError)
    async def _service_error(request: Request, exc: ServiceError) -> JSONResponse:
        lang = request_language(request.headers.get("accept-language"))
        return JSONResponse({"detail": localize(exc, lang)}, status_code=exc.http_status)

    def run(tool: str, token: str | None, **params) -> dict:
        return svc.invoke(tool, token, "web", **{k: v for k, v in params.items() if v is not None})

    def check_csrf(value: str | None) -> None:
        if value != "1":
            raise Forbidden(Message("server.missing_header", header="X-FileAtlas"))

    def secure(request: Request) -> bool:
        mode = svc.web.secure_cookie
        return request.url.scheme == "https" if mode == "auto" else mode

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", media_type="text/html; charset=utf-8")

    def set_session(request: Request, response: Response, cookie: str) -> None:
        response.set_cookie(COOKIE, cookie, max_age=svc.web.max_session_hours * 3600, path="/ui",
                            httponly=True, samesite="strict", secure=secure(request))

    @app.get("/open/check", include_in_schema=False)
    def open_check(request: Request, id: Annotated[int, Query(ge=1, le=2**63 - 1)],  # noqa: A002
                   nonce: Annotated[str, Query(min_length=16, max_length=100)]) -> dict:
        """設定 App 送出一次性連結前，先確認埠上的是本機的 FileAtlas（D60）。"""
        host, port = request.scope["server"]  # 這個連線實際到達的位址與埠，不是 Host 標頭
        return {"proof": svc.web_proof(id, nonce, port, host)}

    @app.get("/open", include_in_schema=False)
    def open_link(request: Request, t: Annotated[str, Query(max_length=100)] = "") -> Response:
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        try:
            cookie, _, key = svc.web_open(t).partition(".")
        except Unauthorized:
            lang = request_language(request.headers.get("accept-language"))
            return HTMLResponse(LINK_EXPIRED.format(lang=lang, **{k: text(lang, f"server.web_link.{k}") for k in ("heading", "once")}),
                                status_code=401)
        # key 放在頁面內容裡交給前端（src/web/src/api/key.ts），不放在會留在瀏覽紀錄的網址；只有拿到連結的這次請求看得到
        response = HTMLResponse(page.replace("</head>", f'<meta name="fileatlas-key" content="{key}"></head>', 1))
        set_session(request, response, cookie)
        return response

    @app.post("/api/login")
    def login(body: LoginIn, request: Request, response: Response,
              fa_browser: Annotated[str | None, Cookie(alias=BROWSER_COOKIE)] = None,
              x_fileatlas: Annotated[str | None, Header()] = None) -> dict:
        check_csrf(x_fileatlas)
        token, info = svc.web_login(
            body.username, body.password, webauth.login_source(request.client.host if request.client else None),
            forwarded="x-forwarded-for" in request.headers, browser=fa_browser)
        cookie, _, key = token.partition(".")
        set_session(request, response, cookie)
        response.set_cookie(BROWSER_COOKIE, svc.web_remember(body.username, fa_browser), max_age=BROWSER_DAYS * 86400,
                            path="/ui/api/login", httponly=True, samesite="strict", secure=secure(request))
        return info | {"key": key}

    @app.post("/api/logout")
    def logout(response: Response, fa_session: Session,
               x_fileatlas: Annotated[str | None, Header()] = None) -> dict:
        check_csrf(x_fileatlas)
        svc.web_logout(fa_session)
        response.delete_cookie(COOKIE, path="/ui")
        return {"ok": True}

    @app.get("/api/me")
    def me(fa_session: Session) -> dict:
        return run("whoami", fa_session) | {"idle_minutes": svc.web.idle_minutes}  # 頁面閒置到時間時自己清掉畫面

    @app.get("/api/targets")
    def targets(fa_session: Session) -> dict:
        return run("list_targets", fa_session)

    @app.get("/api/targets/{target}/tree")
    def tree(target: str, fa_session: Session, path: str = "") -> dict:
        return run("get_tree", fa_session, target=target, path=path, depth=1, max_children=200)

    @app.get("/api/targets/{target}/files")
    def files(target: str, fa_session: Session, name_contains: str | None = None, ext: str | None = None,
              tag: str | None = None, text: str | None = None, path: str | None = None,
              min_size: int | None = None, max_size: int | None = None, modified_after: str | None = None,
              modified_before: str | None = None, sort: str = "path", order: str = "asc", limit: int = 50,
              cursor: str | None = None) -> dict:
        return run("search_files", fa_session, target=target, name_contains=name_contains, ext=ext, tag=tag,
                   text=text, path=path, min_size=min_size, max_size=max_size, modified_after=modified_after,
                   modified_before=modified_before, sort=sort, order=order, limit=limit, cursor=cursor)

    @app.get("/api/targets/{target}/file")
    def file_info(target: str, id: int, fa_session: Session) -> dict:  # noqa: A002
        return run("get_file_info", fa_session, target=target, id=id)

    @app.get("/api/targets/{target}/duplicates")
    def duplicates(target: str, fa_session: Session, cursor: str | None = None) -> dict:
        return run("find_duplicates", fa_session, target=target, limit=20, cursor=cursor)

    @app.get("/api/targets/{target}/changes")
    def changes(target: str, fa_session: Session, since: str | None = None,
                change: str | None = None, first_scan: bool = False, cursor: str | None = None) -> dict:
        return run("get_changes", fa_session, target=target, since=since, limit=100, cursor=cursor,
                   change_types=[change] if change else None, include_first_scan=first_scan)

    @app.get("/api/targets/{target}/stats")
    def stats(request: Request, target: str, fa_session: Session) -> dict:
        res = run("get_stats", fa_session, target=target, top=10)
        lang = request_language(request.headers.get("accept-language"))
        for row in res["by_type"]:  # 沒有副檔名的那一列是文字，不是資料
            row["ext"] = localize(row["ext"], lang)
        return res

    @app.get("/api/targets/{target}/scan-status")
    def scan_status(target: str, fa_session: Session) -> dict:
        return run("get_scan_status", fa_session, target=target)

    @app.get("/api/targets/{target}/plans")
    def plans(target: str, fa_session: Session, status: str | None = None) -> dict:
        return run("list_plans", fa_session, target=target, status=status, limit=100)

    @app.get("/api/targets/{target}/plans/{plan_id}")
    def plan(target: str, plan_id: int, fa_session: Session) -> dict:
        return run("get_plan", fa_session, target=target, plan_id=plan_id)

    # 介面文字（D49）：前端開啟時載入，與內容無關，不需要登入
    app.mount("/locales", StaticFiles(directory=LOCALES), name="locales")
    # check_dir=False：沒建置過前端（例如只裝 wheel 卻缺產物）時仍能啟動，/ui/assets 回 404
    app.mount("/assets", _HashedAssets(directory=ASSETS, check_dir=False), name="assets")
    return app
