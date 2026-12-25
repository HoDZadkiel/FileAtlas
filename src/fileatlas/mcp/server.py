"""MCP server：AtlasService 的薄轉接層。

認證：HTTP 傳輸讀 Authorization: Bearer <key>；stdio 傳輸讀環境變數 FILEATLAS_API_KEY。
兩者都交給同一個 AtlasService 驗證並寫 audit。
"""

from __future__ import annotations

import os
from typing import Annotated, Literal

import anyio
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_request
from pydantic import Field

from fileatlas.services.atlas import AtlasService
from fileatlas.services.errors import ServiceError
from fileatlas.services.plans import PlanOpIn

INSTRUCTIONS = """\
FileAtlas 提供已掃描資料夾的「索引」查詢。你看不到也讀不到檔案內容，只能看到結構與特徵
（名稱、大小、時間、類型、hash、頁數、解析度等）。

建議流程：
1. list_targets：先看有哪些資料夾可查，以及你在每個資料夾的權限（op_mode）與顯示模式（display）。
2. get_tree / get_stats：掌握整體結構與容量分布。
3. search_files / find_duplicates / get_changes：找出具體檔案。
4. get_file_info：查看單一檔案的完整資訊。
5. 需要整理檔案時，用 propose_plan 提出計畫；用 get_plan 追蹤結果。你不能直接改動檔案，但任何權限都能提出計畫
   （op_mode 為 observe 時是建議，由使用者自行執行），所以不要因為 observe 就回答「唯讀、無法整理」。

注意：
- 結果都有分頁；回傳中的 next_cursor 不為 null 時，帶入 cursor 參數取下一頁。
- 每個回傳都附 estimated_tokens，可用來控制查詢範圍。
- display 為 masked 時，名稱與路徑都是假名（例如 d_7Q2KM4XA/f_9XA3B2CD.pdf）。請原樣使用假名查詢，
  不要猜測真實名稱；masked 模式無法依檔名搜尋。
- path 參數一律是相對於該資料夾根目錄、以 / 分隔的路徑；根目錄為空字串。
"""

Target = Annotated[str, Field(description="資料夾名稱（來自 list_targets 的 name）")]
Path = Annotated[str, Field(description="相對路徑，以 / 分隔；根目錄為空字串。masked 模式請使用假名路徑")]
Cursor = Annotated[str | None, Field(description="上一頁回傳的 next_cursor；第一頁省略")]


def _credentials() -> tuple[str | None, str]:
    try:
        request = get_http_request()
    except RuntimeError:
        return os.environ.get("FILEATLAS_API_KEY"), "mcp-stdio"
    auth = request.headers.get("authorization", "")
    return (auth[7:].strip() if auth.lower().startswith("bearer ") else None), "mcp-http"


def create_mcp(svc: AtlasService) -> FastMCP:
    mcp = FastMCP("FileAtlas", instructions=INSTRUCTIONS, mask_error_details=True)  # 未預期的錯誤可能含實際路徑（D46）

    async def run(tool: str, **params) -> dict:
        key, interface = _credentials()  # 必須在 async context 取得 HTTP request
        clean = {k: v for k, v in params.items() if v is not None}
        try:
            return await anyio.to_thread.run_sync(lambda: svc.invoke(tool, key, interface, **clean))
        except ServiceError as exc:
            raise ToolError(f"[{exc.status}] {exc}") from exc

    read_only = {"readOnlyHint": True, "openWorldHint": False}

    @mcp.tool(annotations=read_only)
    async def list_targets() -> dict:
        """列出你可以查詢的資料夾（target），以及每個資料夾的檔案數、總大小、最近一次掃描狀態，
        和你在該資料夾的權限（rename：可否 mkdir／move／rename；remove：none／safe／permanent；op_mode 是這兩項的
        預設組合名稱 observe / organize / full，或 custom）與顯示模式（display：clear / masked）。
        任何查詢前請先呼叫這個 tool。"""
        return await run("list_targets")

    @mcp.tool(annotations=read_only)
    async def get_tree(
        target: Target,
        path: Path = "",
        depth: Annotated[int, Field(ge=0, le=6, description="展開幾層；預設 2。大型資料夾請先用小深度")] = 2,
        dirs_only: Annotated[bool, Field(description="只列資料夾，適合先看結構")] = False,
        max_children: Annotated[int, Field(ge=1, le=200, description="每個資料夾最多列幾個子項，其餘彙總成 more")] = 30,
    ) -> dict:
        """取得某個資料夾的目錄樹。資料夾排在前面，各自依大小遞減；超過 max_children 的子項會折疊成
        more（數量與總大小）。每個資料夾節點都附 files / dirs / size 彙總。
        用途：了解結構、找出佔空間的地方。要找特定檔案請改用 search_files。"""
        return await run("get_tree", target=target, path=path, depth=depth, dirs_only=dirs_only,
                         max_children=max_children)

    @mcp.tool(annotations=read_only)
    async def search_files(
        target: Target,
        name_contains: Annotated[str | None, Field(description="檔名包含（不分大小寫）；masked 模式不可用")] = None,
        ext: Annotated[str | None, Field(description="副檔名，例如 pdf")] = None,
        mime_prefix: Annotated[str | None, Field(description="MIME 前綴，例如 image/ 或 application/pdf")] = None,
        min_size: Annotated[int | None, Field(description="最小 bytes")] = None,
        max_size: Annotated[int | None, Field(description="最大 bytes")] = None,
        modified_after: Annotated[str | None, Field(description="ISO 8601，例如 2024-01-01")] = None,
        modified_before: Annotated[str | None, Field(description="ISO 8601")] = None,
        path: Annotated[str | None, Field(description="只搜尋這個資料夾底下")] = None,
        kind: Literal["file", "dir", "any"] = "file",
        sort: Literal["path", "name", "size", "modified"] = "path",
        order: Literal["asc", "desc"] = "asc",
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        cursor: Cursor = None,
        tag: Annotated[str | None, Field(description="標籤（get_file_info 的 tags）；masked 模式只能用依副檔名或類型產生的標籤")] = None,
        text: Annotated[str | None, Field(description=(
            "內文包含（不分大小寫），只搜尋 target 開啟內文索引的檔案；結果不含內文片段；masked 模式不可用"
        ))] = None,
    ) -> dict:
        """依條件搜尋檔案或資料夾，結果分頁並附 total（符合條件的總數）。
        常見用法：找大檔（sort=size, order=desc）、找某類型（ext / mime_prefix / tag）、找某段時間修改過的檔案、
        依內文關鍵字找文件（text）。"""
        return await run("search_files", target=target, name_contains=name_contains, ext=ext,
                         mime_prefix=mime_prefix, min_size=min_size, max_size=max_size,
                         modified_after=modified_after, modified_before=modified_before, path=path,
                         kind=kind, sort=sort, order=order, limit=limit, cursor=cursor, tag=tag, text=text)

    @mcp.tool(annotations=read_only)
    async def get_file_info(
        target: Target,
        path: Annotated[str | None, Field(description="檔案或資料夾路徑；與 id 擇一")] = None,
        id: Annotated[int | None, Field(description="entry id（其他 tool 回傳的 id）；與 path 擇一")] = None,  # noqa: A002
    ) -> dict:
        """取得單一檔案或資料夾的完整資訊：大小、時間、MIME、hash、特徵（文字編碼與行數、圖片解析度與
        拍攝時間、PDF / Office 頁數等）、是否為敏感檔或雲端佔位檔，以及最近的變更紀錄。不包含檔案內容。"""
        return await run("get_file_info", target=target, path=path, id=id)

    @mcp.tool(annotations=read_only)
    async def find_duplicates(
        target: Target,
        min_size: Annotated[int, Field(ge=0, description="忽略小於此 bytes 的檔案")] = 1,
        path: Annotated[str | None, Field(description="只看這個資料夾底下")] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 20,
        cursor: Cursor = None,
    ) -> dict:
        """依內容 hash 找出重複檔案，依「可省下的空間」遞減排序。每組最多列 10 個檔案。
        confidence 為 partial 的組別只比對了大檔的頭 / 中 / 尾，不能視為確定重複，建議提醒使用者確認。"""
        return await run("find_duplicates", target=target, min_size=min_size, path=path, limit=limit,
                         cursor=cursor)

    @mcp.tool(annotations=read_only)
    async def get_changes(
        target: Target,
        since: Annotated[str | None, Field(description="ISO 8601；預設 7 天前")] = None,
        until: Annotated[str | None, Field(description="ISO 8601；預設現在")] = None,
        change_types: Annotated[
            list[Literal["added", "modified", "deleted", "moved", "meta_changed", "quarantined"]] | None,
            Field(description="只看這些類型"),
        ] = None,
        include_children: Annotated[bool, Field(description="資料夾整個搬移時，是否逐一列出其中的檔案")] = False,
        limit: Annotated[int, Field(ge=1, le=200)] = 100,
        cursor: Cursor = None,
    ) -> dict:
        """查詢某段時間內的新增 / 修改 / 刪除 / 搬移 / 移入隔離區，由新到舊，附各類型的 summary 計數。
        資料夾整個搬移時預設只回傳一筆，並以 children_moved 表示其中的項目數。"""
        return await run("get_changes", target=target, since=since, until=until, change_types=change_types,
                         include_children=include_children, limit=limit, cursor=cursor)

    @mcp.tool(annotations=read_only)
    async def get_stats(
        target: Target,
        path: Path = "",
        top: Annotated[int, Field(ge=1, le=50, description="排行榜列幾個")] = 10,
        stale_days: Annotated[int, Field(ge=1, description="多少天未修改算「長期未動」")] = 365,
    ) -> dict:
        """資料夾統計：總容量、依副檔名的容量分布、最大的檔案、長期未修改的檔案（數量、總大小、最大的幾個）。
        適合回答「空間被什麼佔掉」「有哪些可以清理」。"""
        return await run("get_stats", target=target, path=path, top=top, stale_days=stale_days)

    @mcp.tool(annotations=read_only)
    async def get_scan_status(target: Target) -> dict:
        """最近幾次掃描的狀態與統計，以及最近一次的錯誤。索引資料若看起來過時或不完整，先用這個確認。
        status 為 suspicious 表示偵測到異常的大量刪除，需要使用者人工確認，索引暫時維持原狀；
        deferred 表示全量掃描依策略延後到允許時段。mode 為 incremental（只重讀有變的檔案）或 full（重讀所有內容）。"""
        return await run("get_scan_status", target=target)

    @mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True,
                           "openWorldHint": False})
    async def trigger_scan(
        target: Target,
        full: Annotated[bool, Field(description=(
            "true = 全量：重讀所有檔案內容，可抓出修改時間沒變的內容變更；耗時且對儲存設備負擔大，只在懷疑索引與實際內容不一致時使用"
        ))] = False,
    ) -> dict:
        """要求重新掃描某個資料夾（排入佇列，不會立即完成）。需要 API key 具備觸發掃描權限。
        掃描只讀取檔案系統、更新索引，不會修改任何檔案。已有可涵蓋這次請求的排程時直接回傳該筆。
        全量請求只是排程：系統依策略決定何時執行（回傳的 policy 說明規則），可能延後到允許時段（status=deferred），
        或因距上次全量太近而改做增量。之後用 get_scan_status 查看結果。"""
        return await run("trigger_scan", target=target, full=full)

    @mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False,
                           "openWorldHint": False})
    async def propose_plan(
        target: Target,
        title: Annotated[str, Field(max_length=200, description="一句話說明這份計畫要做什麼")],
        ops: Annotated[list[PlanOpIn], Field(min_length=1, max_length=1000, description="依序執行的操作")],
        rationale: Annotated[str | None, Field(max_length=2000, description="為什麼建議這樣整理")] = None,
    ) -> dict:
        """提交檔案整理計畫。你不能直接改動檔案；所有變更都要以計畫提出，由使用者決定。

        能提交哪些操作取決於 list_targets 中的 rename 與 remove：
        - 兩者都沒有（op_mode observe）：任何操作都可提出，但只是「建議」；使用者會匯出成腳本自行檢查與執行。
        - rename：mkdir / move / rename。是否需要使用者核准依資料夾設定（預設需要）。
        - remove 為 safe：可以 remove。remove 一律需要使用者核准，且只會移到隔離區（.fileatlasdelete），可以還原。
        - remove 為 permanent：remove 可以加 "permanent": true 真正刪除（無法復原、不能 undo）。使用者核准時
          必須輸入確認字串；請只在使用者明確要求刪除時使用，其他情況用一般 remove。

        操作格式（路徑皆為相對於資料夾根目錄、執行前的路徑）：
        - {"op":"mkdir","dest_dir":"上層資料夾","name":"新資料夾名"}
        - {"op":"move","source":"來源路徑","dest_dir":"目的資料夾"}（dest_dir 可指向本計畫前面 mkdir 的資料夾）
        - {"op":"rename","source":"來源路徑","name":"新名稱"} 或 {"op":"rename","source":"...","template":"{exif_date:%Y-%m-%d}_{seq:03d}{ext}"}
        - {"op":"remove","source":"來源路徑"}
        也可以用 source_id（其他 tool 回傳的 id）取代 source。

        規則：同一個項目只能出現一次；不能同時操作某資料夾與它底下的項目；目的地已存在就整份拒絕（不覆寫）；
        敏感檔與含有敏感檔的資料夾不能操作。masked 模式下請使用假名路徑，rename 只能用 template
        （可用 name / ext / seq / mtime / exif_date / parent，日期可加格式如 {mtime:%Y%m}），不能用 replace；
        新名稱是否撞名或不合法不會在提出時回報，由使用者核准前確認，含 mkdir 或 rename 的計畫一律需要核准。
        任何一個操作不合法，整份計畫都不會建立，錯誤訊息會指出是第幾個操作。"""
        return await run("propose_plan", target=target, title=title, ops=[o.model_dump() for o in ops],
                         rationale=rationale)

    @mcp.tool(annotations=read_only)
    async def get_plan(target: Target, plan_id: Annotated[int, Field(description="propose_plan 回傳的 plan_id")]) -> dict:
        """查詢你提交的計畫目前的狀態（suggested / pending_approval / approved / rejected / executing /
        succeeded / failed / partially_done / undone）與每個操作的結果。只能查詢自己提交的計畫。"""
        return await run("get_plan", target=target, plan_id=plan_id)

    @mcp.tool(annotations=read_only)
    async def list_plans(
        target: Target,
        status: Annotated[str | None, Field(description="只列出這個狀態")] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 20,
    ) -> dict:
        """列出你在某個資料夾提交過的計畫（新到舊），含每份計畫的狀態與標題。
        用途：忘記 plan_id、想確認之前的建議是否已被核准 / 拒絕 / 執行，或避免重複提出相同的計畫。
        只會列出同一把 API key 提交的計畫。"""
        return await run("list_plans", target=target, status=status, limit=limit)

    return mcp
