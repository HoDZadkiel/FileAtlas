"""REST API：AtlasService 的薄轉接層。認證方式為 Authorization: Bearer <API key>。"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from fileatlas import __version__
from fileatlas.services import calls
from fileatlas.services.atlas import AtlasService
from fileatlas.services.errors import ServiceError
from fileatlas.services.plans import PlanOpIn

MAX_ERRORS = 10  # 參數錯誤最多列幾個

_bearer = HTTPBearer(auto_error=False)
Creds = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


def create_app(svc: AtlasService) -> FastAPI:
    app = FastAPI(
        title="FileAtlas",
        version=__version__,
        description="目錄索引查詢 API。agent 只能查詢索引，無法讀取檔案內容。",
        docs_url=None, redoc_url=None,  # 這兩個頁面從 CDN 載入程式，和 /ui 同一個來源；規格仍在 /openapi.json
    )

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        """預設的回應會附上整份請求內容，每個錯誤一次；這裡只列前幾個錯誤，不附內容。"""
        return JSONResponse({"detail": [
            {"type": e["type"], "loc": [str(x)[:100] if isinstance(x, str) else x for x in e["loc"]], "msg": e["msg"][:300]}
            for e in exc.errors()[:MAX_ERRORS]]}, status_code=422)

    async def run(tool: str, creds: HTTPAuthorizationCredentials | None, **params) -> dict:
        key = creds.credentials if creds else None
        try:
            return await calls.invoke(svc, tool, key, "rest", **{k: v for k, v in params.items() if v is not None})
        except ServiceError as exc:
            headers = {"WWW-Authenticate": "Bearer"} if exc.http_status == 401 else None
            note = f"（{exc.index['warning']}）" if exc.index and "warning" in exc.index else ""
            raise HTTPException(exc.http_status, detail=f"{exc}{note}", headers=headers) from exc

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/targets", tags=["query"])
    async def list_targets(creds: Creds) -> dict:
        return await run("list_targets", creds)

    @app.get("/targets/{target}/tree", tags=["query"])
    async def get_tree(creds: Creds, target: str, path: str = "", depth: int = 2, dirs_only: bool = False,
                 max_children: int = 30) -> dict:
        return await run("get_tree", creds, target=target, path=path, depth=depth, dirs_only=dirs_only,
                   max_children=max_children)

    @app.get("/targets/{target}/files", tags=["query"])
    async def search_files(creds: Creds, target: str, name_contains: str | None = None, ext: str | None = None,
                     mime_prefix: str | None = None, min_size: int | None = None, max_size: int | None = None,
                     modified_after: str | None = None, modified_before: str | None = None,
                     path: str | None = None, kind: str = "file", sort: str = "path", order: str = "asc",
                     limit: int = 50, cursor: str | None = None, tag: str | None = None,
                     text: str | None = None) -> dict:
        return await run("search_files", creds, target=target, name_contains=name_contains, ext=ext,
                   mime_prefix=mime_prefix, min_size=min_size, max_size=max_size,
                   modified_after=modified_after, modified_before=modified_before, path=path, kind=kind,
                   sort=sort, order=order, limit=limit, cursor=cursor, tag=tag, text=text)

    @app.get("/targets/{target}/file", tags=["query"])
    async def get_file_info(creds: Creds, target: str, path: str | None = None, id: int | None = None) -> dict:  # noqa: A002
        return await run("get_file_info", creds, target=target, path=path, id=id)

    @app.get("/targets/{target}/duplicates", tags=["query"])
    async def find_duplicates(creds: Creds, target: str, min_size: int = 1, path: str | None = None, limit: int = 20,
                        cursor: str | None = None) -> dict:
        return await run("find_duplicates", creds, target=target, min_size=min_size, path=path, limit=limit,
                   cursor=cursor)

    @app.get("/targets/{target}/changes", tags=["query"])
    async def get_changes(creds: Creds, target: str, since: str | None = None, until: str | None = None,
                    change_types: Annotated[list[str] | None, Query()] = None, include_children: bool = False,
                    limit: int = 100, cursor: str | None = None) -> dict:
        return await run("get_changes", creds, target=target, since=since, until=until, change_types=change_types,
                   include_children=include_children, limit=limit, cursor=cursor)

    @app.get("/targets/{target}/stats", tags=["query"])
    async def get_stats(creds: Creds, target: str, path: str = "", top: int = 10, stale_days: int = 365) -> dict:
        return await run("get_stats", creds, target=target, path=path, top=top, stale_days=stale_days)

    @app.get("/targets/{target}/scan-status", tags=["query"])
    async def get_scan_status(creds: Creds, target: str) -> dict:
        return await run("get_scan_status", creds, target=target)

    @app.post("/targets/{target}/scan", tags=["admin"], status_code=202)
    async def trigger_scan(creds: Creds, target: str, mode: Literal["list", "incremental", "full"] | None = None,
                           full: bool = False) -> dict:
        """mode 省略時是 list：只列清單，不讀檔案內容（D63）。full=true 是舊寫法，等於 mode=full。"""
        return await run("trigger_scan", creds, target=target, mode=mode, full=full)

    @app.post("/targets/{target}/plans", tags=["plans"], status_code=201)
    async def propose_plan(creds: Creds, target: str, body: PlanIn) -> dict:
        return await run("propose_plan", creds, target=target, title=body.title, rationale=body.rationale,
                   ops=[o.model_dump() for o in body.ops])

    @app.get("/targets/{target}/plans", tags=["plans"])
    async def list_plans(creds: Creds, target: str, status: str | None = None, limit: int = 20) -> dict:
        return await run("list_plans", creds, target=target, status=status, limit=limit)

    @app.get("/targets/{target}/plans/{plan_id}", tags=["plans"])
    async def get_plan(creds: Creds, target: str, plan_id: int) -> dict:
        return await run("get_plan", creds, target=target, plan_id=plan_id)

    return app


class PlanIn(BaseModel):
    title: str = Field(max_length=200)
    rationale: str | None = Field(default=None, max_length=2000)
    ops: list[PlanOpIn] = Field(min_length=1, max_length=1000)
