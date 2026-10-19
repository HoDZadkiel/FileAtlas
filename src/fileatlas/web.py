"""`fileatlas serve` 的 HTTP 入口：同一個埠提供 REST（/）、唯讀網頁（/ui）、MCP（/mcp）、/healthz、/metrics。"""

from __future__ import annotations

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from fileatlas import __version__
from fileatlas.metrics import render
from fileatlas.services.atlas import AtlasService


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
