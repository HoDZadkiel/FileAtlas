"""`fileatlas serve` 的 HTTP 入口：同一個埠提供 REST（/）、唯讀網頁（/ui）、MCP（/mcp）、/healthz、/metrics。"""

from __future__ import annotations

from ipaddress import AddressValueError, IPv4Address, IPv4Network

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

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


async def _healthz(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "version": __version__})


async def _ui_redirect(_: Request) -> RedirectResponse:
    return RedirectResponse("/ui/")


async def _metrics(_: Request) -> Response:
    return Response(render(), media_type="text/plain; version=0.0.4; charset=utf-8")


def build_web_app(svc: AtlasService, rest: bool = True, mcp: bool = True) -> Starlette:
    if mcp:
        from fileatlas.mcp.server import create_mcp

        # MCP 的 Starlette app 帶有 session manager 的 lifespan，因此以它為主體，其餘路由加在上面
        app = create_mcp(svc).http_app(path="/mcp")
    else:
        app = Starlette()
    app.add_route("/healthz", _healthz)
    app.add_route("/metrics", _metrics)
    if rest:
        from fileatlas.api.app import create_app
        from fileatlas.ui.app import create_ui

        app.add_route("/ui", _ui_redirect)
        app.mount("/ui", create_ui(svc))  # 要排在 "/" 前面，否則會被 REST 吃掉
        app.mount("/", create_app(svc))
    return app
