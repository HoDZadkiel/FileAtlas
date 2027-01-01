"""`fileatlas serve` 的 HTTP 入口：同一個埠提供 REST（/）、唯讀網頁（/ui）、MCP（/mcp）、/healthz、/metrics。"""

from __future__ import annotations

import socket
from collections import Counter
from ipaddress import AddressValueError, IPv4Address, IPv4Network, ip_address

import anyio
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fileatlas import __version__
from fileatlas.metrics import render
from fileatlas.services.atlas import AtlasService


# 不用 is_private：它還包含文件用、保留等不是區域網路的位址
LAN = [IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")]


def is_lan(host: str) -> bool:
    try:
        return any(IPv4Address(host) in n for n in LAN)
    except AddressValueError:
        return False


class LanGuard:
    """開放區域網路時（D48）：這台電腦照常；區域網路的其他電腦只能用 /mcp；其他來源一律拒絕。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "lifespan":
            host = (scope.get("client") or ("",))[0]
            if not host.startswith("127.") and not (is_lan(host) and scope["path"].rstrip("/") == "/mcp"):
                if scope["type"] == "http":
                    await JSONResponse({"detail": "其他電腦只能從區域網路使用 /mcp"}, status_code=403)(scope, receive, send)
                else:
                    await send({"type": "websocket.close", "code": 1008})
                return
        await self.app(scope, receive, send)


def own_names() -> set[str]:
    """這台電腦自己的名稱：別的電腦冒用時，這台電腦仍會連到自己。"""
    name = socket.gethostname().lower().rstrip(".")
    short = name.partition(".")[0]
    return {name, short, f"{short}.local"} - {""}


def _host_name(host: str) -> str:
    """Host 標頭去掉埠與結尾的點。"""
    name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host.partition("]")[0].lstrip("[")
    return name.lower().rstrip(".")


def is_local_name(host: str) -> bool:
    """IP 與 localhost。其他沒有網域的名稱與 .local、.lan 等不算：同一個網路的電腦可以自稱任何這類名稱。"""
    name = _host_name(host)
    try:
        ip_address(name)
        return True
    except ValueError:
        return name == "localhost" or name.endswith(".localhost")


def _bearer(headers: Headers) -> str | None:
    scheme, _, key = headers.get("authorization", "").partition(" ")
    return (key.strip() or None) if scheme.lower() == "bearer" else None


def _needs_key(scope: Scope) -> bool:
    """會送內容的 MCP 與 REST 請求：由 KeyGuard 先驗證 key。"""
    path = scope["path"]
    return (scope["method"] not in ("GET", "HEAD", "OPTIONS")
            and any(path == p or path.startswith(p + "/") for p in ("/mcp", "/targets")))


_auth_threads = anyio.CapacityLimiter(8)  # 驗證 key 不占用其他請求的執行緒


async def _key_error(svc: AtlasService, scope: Scope) -> Response | None:
    """key 無效時的回應；停用中的 key 交給服務層回答（見 AtlasService.key_error）。"""
    path = scope["path"]
    interface = "mcp-http" if path == "/mcp" or path.startswith("/mcp/") else "rest"
    tool = {"plans": "propose_plan", "scan": "trigger_scan"}.get(path.rpartition("/")[2], "whoami")
    exc = await anyio.to_thread.run_sync(svc.key_error, _bearer(Headers(scope=scope)), tool, interface,
                                         limiter=_auth_threads)
    if exc is None:
        return None
    return JSONResponse({"detail": str(exc)}, status_code=exc.http_status,
                        headers={"WWW-Authenticate": "Bearer"} if exc.http_status == 401 else None)


class HostGuard:
    """網站可以把自己的網域改指到 127.0.0.1（DNS rebinding），瀏覽器就讓它的程式讀取這個服務：檢查 Host 名稱。

    IP、localhost 與這台電腦的名稱以外都要列在 web.allowed_hosts，除非請求不可能來自這種網站：
    - 帶 Sec-Fetch-Site：瀏覽器只在 HTTPS 送出，網頁程式不能自己加；服務本身不提供 HTTPS，所以是經過反向代理
    - 不是 /ui 且帶有效的 API key：網站拿不到 key"""

    def __init__(self, app: ASGIApp, svc: AtlasService) -> None:
        self.app, self.svc = app, svc
        self.allowed = {h.lower() for h in svc.web.allowed_hosts} | own_names()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            host = headers.get("host", "")
            if not (is_local_name(host) or _host_name(host) in self.allowed or "sec-fetch-site" in headers):
                path = scope["path"]
                if _bearer(headers) is None or path == "/ui" or path.startswith("/ui/"):
                    refused = JSONResponse({"detail": "不接受這個主機名稱；使用反向代理、容器或區域網路的名稱時，"
                                                      "請把它加入設定檔的 web.allowed_hosts"}, status_code=403)
                else:
                    refused = await _key_error(self.svc, scope)
                if refused is not None:
                    return await refused(scope, receive, send)
        await self.app(scope, receive, send)


class KeyGuard:
    """讀取請求內容之前先驗證 API key：沒有 key 的人不能讓服務讀進、解析大量內容，或建立 MCP 連線。

    沒有內容的 REST 查詢（GET）由服務層驗證。"""

    def __init__(self, app: ASGIApp, svc: AtlasService) -> None:
        self.app, self.svc = app, svc

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and _needs_key(scope):
            refused = await _key_error(self.svc, scope)
            if refused is not None:
                return await refused(scope, receive, send)
        await self.app(scope, receive, send)


MAX_BODY = 4 * 1024 * 1024  # 1000 個操作的計畫也只有幾百 KB
MAX_OPEN_BODY = 16 * 1024  # 還沒驗證 key 的請求：只有網頁登入會送內容
MAX_BODY_PER_KEY = 2 * MAX_BODY  # 同一把 key（或所有沒有 key 的請求）處理中的內容合計
MAX_BODIES = 16 * MAX_BODY  # 全部請求處理中的內容合計
BODY_SECONDS = 60  # 多久內要送完內容


class BodyLimit:
    """先讀完請求內容再交給後面處理：限制單一請求與合計的大小，以及傳送的時間。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.held: Counter[str] = Counter()  # 每把 key 處理中的內容大小

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = Headers(scope=scope) if scope["type"] == "http" else {}
        length = headers.get("content-length", "")
        if length in ("", "0") and "transfer-encoding" not in headers:  # 沒有內容
            return await self.app(scope, receive, send)
        verified = _needs_key(scope)
        limit = MAX_BODY if verified else MAX_OPEN_BODY
        owner = (_bearer(headers) if verified else None) or ""
        body, status = bytearray(), 408
        try:
            if length.isdigit() and int(length[:20]) > limit:
                status = 413
            else:
                with anyio.move_on_after(BODY_SECONDS):
                    status = await self._read(receive, body, limit, owner)
            if status is None:  # 對方已中斷連線
                return
            if status != 200:
                detail = {413: "請求內容過大", 408: "請求內容太久沒有送完", 503: "同時處理的請求內容太多，請稍後再試"}[status]
                return await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)
            message: Message | None = {"type": "http.request", "body": bytes(body), "more_body": False}

            async def replay() -> Message:
                nonlocal message
                if message is None:
                    return await receive()  # 之後只會收到中斷連線的通知
                first, message = message, None
                return first

            await self.app(scope, replay, send)
        finally:
            self.held[owner] -= len(body)
            if not self.held[owner]:
                del self.held[owner]

    async def _read(self, receive: Receive, body: bytearray, limit: int, owner: str) -> int | None:
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return None
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > limit:
                return 413
            if self.held[owner] + len(chunk) > MAX_BODY_PER_KEY or self.held.total() + len(chunk) > MAX_BODIES:
                return 503
            body += chunk
            self.held[owner] += len(chunk)
            if not message.get("more_body", False):
                return 200


def protect(app: Starlette, svc: AtlasService) -> Starlette:
    """每個 HTTP 入口共用的檢查，依序為 Host、API key、內容大小。"""
    app.add_middleware(BodyLimit)
    app.add_middleware(KeyGuard, svc=svc)
    app.add_middleware(HostGuard, svc=svc)
    return app


async def _healthz(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "version": __version__})


async def _ui_redirect(_: Request) -> RedirectResponse:
    return RedirectResponse("/ui/")


_metrics_threads = anyio.CapacityLimiter(2)  # 不占用其他請求的執行緒與資料庫連線


def _add_metrics(app: Starlette, svc: AtlasService) -> None:
    def build(key: str | None) -> bytes:
        return render(svc.can_read_all_metrics(key))

    async def metrics(request: Request) -> Response:  # 查詢資料庫時不擋住其他請求
        text = await anyio.to_thread.run_sync(build, _bearer(request.headers), limiter=_metrics_threads)
        return Response(text, media_type="text/plain; version=0.0.4; charset=utf-8")

    app.add_route("/metrics", metrics)


def build_metrics_app(svc: AtlasService) -> Starlette:
    """只啟動 worker 時的 HTTP 入口：只有 /metrics。"""
    app = Starlette()
    _add_metrics(app, svc)
    return protect(app, svc)


def build_api_app(svc: AtlasService) -> Starlette:
    """`fileatlas api` 的 HTTP 入口：只有 REST。"""
    from fileatlas.api.app import create_app

    return protect(create_app(svc), svc)


def build_mcp_app(svc: AtlasService) -> Starlette:
    """`fileatlas mcp --transport http` 的 HTTP 入口：只有 /mcp。"""
    return protect(_mcp_app(svc), svc)


def _mcp_app(svc: AtlasService) -> Starlette:
    from fileatlas.mcp.server import create_mcp

    # 不保留連線狀態：FileAtlas 不會主動傳訊息給 agent，留著只會占用記憶體；服務重新啟動後 agent 也不用重新連線
    return create_mcp(svc).http_app(path="/mcp", stateless_http=True)


def build_web_app(svc: AtlasService, rest: bool = True, mcp: bool = True) -> Starlette:
    # MCP 的 Starlette app 帶有 session manager 的 lifespan，因此以它為主體，其餘路由加在上面
    app = _mcp_app(svc) if mcp else Starlette()
    app.add_route("/healthz", _healthz)
    _add_metrics(app, svc)
    if rest:
        from fileatlas.api.app import create_app
        from fileatlas.ui.app import create_ui

        app.add_route("/ui", _ui_redirect)
        app.mount("/ui", create_ui(svc))  # 要排在 "/" 前面，否則會被 REST 吃掉
        app.mount("/", create_app(svc))
    return protect(app, svc)
