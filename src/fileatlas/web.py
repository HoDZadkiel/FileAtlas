"""`fileatlas serve` 的 HTTP 入口：同一個埠提供 REST（/）、唯讀網頁（/ui）、MCP（/mcp）、/healthz、/metrics。"""

from __future__ import annotations

from ipaddress import AddressValueError, IPv4Address, IPv4Network, ip_address

from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fileatlas import __version__
from fileatlas.config import WebConfig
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


# 只在本機或區域網路解析的名稱，外部網站不能註冊
LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".internal", ".home.arpa")


def is_local_name(host: str) -> bool:
    """IP、localhost、沒有網域的電腦或容器名稱、區域網路的網域。"""
    name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host.partition("]")[0].lstrip("[")
    try:
        ip_address(name)
        return True
    except ValueError:
        name = name.lower().rstrip(".")
        return "." not in name or name.endswith(LOCAL_SUFFIXES)


class HostGuard:
    """網站可以把自己的網域改指到 127.0.0.1（DNS rebinding），瀏覽器就讓它的程式讀取這個服務：檢查 Host 名稱。

    公開的網域要列在 web.allowed_hosts，除非請求不可能來自這種網站：
    - 帶 Sec-Fetch-Site：瀏覽器只在 HTTPS 送出，網頁程式不能自己加；服務本身不提供 HTTPS，所以是經過反向代理
    - 不是 /ui 且帶 API key：網站拿不到 key，沒有有效的 key 也得不到資料"""

    def __init__(self, app: ASGIApp, web: WebConfig) -> None:
        self.app = app
        self.allowed = {h.lower() for h in web.allowed_hosts}

    def _trusted(self, scope: Scope) -> bool:
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        return (is_local_name(host) or host.partition(":")[0].lower() in self.allowed or "sec-fetch-site" in headers
                or (headers.get("authorization", "").lower().startswith("bearer ")
                    and scope["path"] != "/ui" and not scope["path"].startswith("/ui/")))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not self._trusted(scope):
            return await JSONResponse({"detail": "不接受這個主機名稱；使用反向代理時，請把網域加入設定檔的 web.allowed_hosts"},
                                      status_code=403)(scope, receive, send)
        await self.app(scope, receive, send)


MAX_BODY = 4 * 1024 * 1024  # 1000 個操作的計畫也只有幾百 KB


class BodyLimit:
    """限制請求內容的大小：驗證 API key 之前就會把整個內容讀進記憶體並解析。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        length = Headers(scope=scope).get("content-length", "")
        if length.isdigit() and int(length[:20]) > MAX_BODY:
            return await JSONResponse({"detail": "請求內容過大"}, status_code=413)(scope, receive, send)
        received = 0

        async def limited() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_BODY:  # 沒有 Content-Length 時邊收邊算
                raise HTTPException(413, "請求內容過大")
            return message

        await self.app(scope, limited, send)


async def _healthz(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "version": __version__})


async def _ui_redirect(_: Request) -> RedirectResponse:
    return RedirectResponse("/ui/")


def _add_metrics(app: Starlette, svc: AtlasService) -> None:
    def metrics(request: Request) -> Response:  # 同步函式在執行緒中執行：查詢資料庫時不擋住其他請求
        scheme, _, key = request.headers.get("authorization", "").partition(" ")
        full = svc.can_read_all_metrics(key.strip() if scheme.lower() == "bearer" else None)
        return Response(render(full), media_type="text/plain; version=0.0.4; charset=utf-8")

    app.add_route("/metrics", metrics)


def build_metrics_app(svc: AtlasService) -> Starlette:
    """只啟動 worker 時的 HTTP 入口：只有 /metrics。"""
    app = Starlette()
    _add_metrics(app, svc)
    return app


def build_web_app(svc: AtlasService, rest: bool = True, mcp: bool = True) -> Starlette:
    if mcp:
        from fileatlas.mcp.server import create_mcp

        # MCP 的 Starlette app 帶有 session manager 的 lifespan，因此以它為主體，其餘路由加在上面
        app = create_mcp(svc).http_app(path="/mcp")
    else:
        app = Starlette()
    app.add_route("/healthz", _healthz)
    _add_metrics(app, svc)
    if rest:
        from fileatlas.api.app import create_app
        from fileatlas.ui.app import create_ui

        app.add_route("/ui", _ui_redirect)
        app.mount("/ui", create_ui(svc))  # 要排在 "/" 前面，否則會被 REST 吃掉
        app.mount("/", create_app(svc))
    app.add_middleware(BodyLimit)
    app.add_middleware(HostGuard, web=svc.web)
    return app
