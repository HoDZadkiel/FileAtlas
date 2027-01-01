"""MCP server：AtlasService 的薄轉接層。

認證：HTTP 傳輸讀 Authorization: Bearer <key>；stdio 傳輸讀環境變數 FILEATLAS_API_KEY。
兩者都交給同一個 AtlasService 驗證並寫 audit。
"""

from __future__ import annotations

import json
import logging
import os
from typing import Annotated, Any, Literal, get_args

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError, ValidationError
from fastmcp.server.dependencies import get_http_request
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from pydantic import Field

from fileatlas.services import calls
from fileatlas.services.atlas import AtlasService
from fileatlas.services.errors import ServiceError
from fileatlas.services.plans import PlanOpIn

# 每個連線的 agent 都會先載入這段與工具清單，沒用到 FileAtlas 也一樣佔用上下文：只寫何時該用，用法放在 help
INSTRUCTIONS = """\
FileAtlas：使用者已加入的資料夾的檔案索引。使用者要列出、尋找、統計、找重複、看最近變更或整理這些資料夾的檔案時，
先用 FileAtlas，不要用 dir、find 等命令列走訪。先查 list_targets 看有哪些資料夾；沒有加入的檔案（例如目前專案的程式碼）
照常用你自己的工具。不清楚使用者說的是哪個資料夾時，問使用者。
"""

HELP = """\
只能查到結構與特徵（名稱、大小、時間、類型、hash、頁數、解析度等），讀不到檔案內容。

建議流程：list_targets 看資料夾與權限 → get_tree／get_stats 看整體 → search_files／find_duplicates／get_changes 找檔案 →
get_file_info 看單一檔案 → 需要整理時用 propose_plan 提出計畫，再用 get_plan 追蹤。

注意：
- 提出計畫後，用幾句話告訴使用者：會動到哪些檔案、數量與大小、能不能還原，再照回傳的 next_step 說明怎麼核准。
  你不能替使用者核准，也不要請使用者在聊天中回覆「核准」：那不會讓計畫執行。使用者說已核准時，用 get_plan 確認結果。
- 使用者可以設定不用逐份核准：這時回傳的 status 是 approved，計畫提出後就會執行。所以只提出使用者要求的變更，
  不確定範圍就先問；提出後用 get_plan 確認結果再回報。
- 移入隔離區不會釋出磁碟空間，要等使用者清除隔離區才會；不要說「已釋出空間」。
- 你不能直接改動檔案，但任何權限都能提出計畫（op_mode 為 observe 時是建議，由使用者自行執行），不要因為 observe 就回答無法整理。
- 索引會定時更新。使用者說「掃描資料夾」多半是想知道裡面有什麼，直接查詢即可；要求更新索引時才用 trigger_scan。
- 查詢結果最前面的 index 是資料的時間（as_of）。有 warning 時，先告訴使用者資料可能過時或不完整，再回答；查不到檔案時尤其重要，
  不要直接說沒有這個檔案。as_of 之後的變更本來就看不到，沒有 warning 也不要說索引是最新的。
- trigger_scan 有兩種常用的 mode：先用 list（只列清單，快、不影響使用者用電腦），找剛新增或搬動的檔案、更新過期的索引都夠用；
  要找重複檔、搜尋內文、需要 hash，或 warning 說有檔案還沒讀內容時，才用 incremental（連內容一起讀）。
- 結果有分頁：next_cursor 不為 null 時，帶入 cursor 取下一頁。estimated_tokens 是這次回傳的大小，可用來控制範圍。
- path 一律是相對於資料夾根目錄、以 / 分隔的路徑；根目錄為空字串。
- display 為 masked 時，名稱與路徑都是假名（例如 d_7Q2KM4XA/f_9XA3B2CD.pdf）：原樣使用，不要猜測真實名稱；不能依檔名搜尋。

動作（有「=」的參數可省略）；要看某個動作的完整說明：action="help"、params={"action": "<名稱>"}
"""

Query = Literal["help", "list_targets", "get_tree", "search_files", "get_file_info", "find_duplicates", "get_changes",
                "get_stats", "get_scan_status", "get_plan", "list_plans"]
Request = Literal["propose_plan", "trigger_scan"]
REQUESTS = get_args(Request)
Params = Annotated[dict[str, Any] | None, Field(description="該動作的參數")]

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


def _signature(name: str, schema: dict) -> str:
    required = schema.get("required", [])
    args = [k if k in required else f"{k}={json.dumps(p.get('default'), ensure_ascii=False)}"
            for k, p in schema.get("properties", {}).items()]
    return f"{name}({', '.join(args)})"


MAX_ARGUMENTS = 20  # 一次呼叫、params 與單一操作各自最多幾個欄位；實際上最多 16 個
MAX_ERROR_CHARS = 2000


class _ArgumentLimit(Middleware):
    """檢查參數之前先擋下欄位太多的呼叫：每個不認得的欄位都會在錯誤訊息與日誌裡占一段文字。"""

    async def on_call_tool(self, context: MiddlewareContext, call_next: CallNext) -> ToolResult:
        args = context.message.arguments or {}
        params = args.get("params")
        ops = params.get("ops") if isinstance(params, dict) else None
        for x in (args, params, *(ops if isinstance(ops, list) else ())):
            if isinstance(x, dict) and len(x) > MAX_ARGUMENTS:
                raise ToolError(f"[bad_request] 參數錯誤：欄位太多（{len(x)} 個，最多 {MAX_ARGUMENTS} 個）")
        try:
            return await call_next(context)
        except ValidationError as exc:
            raise ToolError(f"[bad_request] 參數錯誤：{_short(exc)}") from exc


def _short(detail: object) -> str:
    text = str(detail)
    return text if len(text) <= MAX_ERROR_CHARS else text[:MAX_ERROR_CHARS] + "…（其餘省略）"


def _short_log(record: logging.LogRecord) -> bool:
    """FastMCP 把參數錯誤逐項連同參數內容寫進日誌：排版很慢，期間整個服務都不能回應。"""
    if isinstance(record.args, tuple):
        record.args = tuple(_short(a[:5]) if isinstance(a, list) else a for a in record.args)
    return True


logging.getLogger("fastmcp.server.server").addFilter(_short_log)


def create_mcp(svc: AtlasService) -> FastMCP:
    """agent 只看到兩個工具（查詢、提出變更），所有動作由 action 選擇；參數檢查與說明沿用 create_actions。"""
    mcp = FastMCP("FileAtlas", instructions=INSTRUCTIONS, mask_error_details=True)  # 未預期的錯誤可能含實際路徑（D46）
    mcp.add_middleware(_ArgumentLimit())
    actions = create_actions(svc)

    async def usage(name: str | None) -> str:
        tools = {t.name: t for t in await actions.list_tools()}
        if name is None:
            lines = [f"- {_signature(t.name, t.parameters)}：{(t.description or '').split('。')[0].replace(chr(10), '')}"
                     f"{'（用 fileatlas_request）' if t.name in REQUESTS else ''}" for t in tools.values()]
            return HELP + "\n".join(lines)
        if name not in tools:
            raise ToolError(f"沒有這個動作：{name}。可用的動作：{', '.join(tools)}")
        t = tools[name]
        return f"{t.name}：{t.description}\n\n參數（JSON Schema）：{json.dumps(t.parameters, ensure_ascii=False)}"

    async def dispatch(action: str, params: dict[str, Any] | None) -> ToolResult:
        try:
            return await actions.call_tool(action, params or {})
        except ValidationError as exc:  # 附上用法，讓 agent 直接改正，不用再查一次
            raise ToolError(f"[bad_request] 參數錯誤：{_short(exc)}\n\n{await usage(action)}") from exc

    @mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
    async def fileatlas_query(action: Query = "help", params: Params = None) -> ToolResult:
        """查詢使用者資料夾的檔案索引：列出資料夾、目錄樹、搜尋檔案、重複檔案、最近變更、容量統計。
        不帶參數呼叫（action="help"）會列出所有動作與參數。"""
        if action == "help":
            return ToolResult(content=await usage((params or {}).get("action")))
        return await dispatch(action, params)

    @mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False})
    async def fileatlas_request(action: Request, params: Params = None) -> ToolResult:
        """提出檔案整理計畫（改名、搬移、移除，由使用者決定是否執行）或要求重新掃描。
        先用 fileatlas_query 的 action="help"、params={"action": "propose_plan"} 查格式。"""
        return await dispatch(action, params)

    return mcp


def create_actions(svc: AtlasService) -> FastMCP:
    """所有動作的參數定義與說明；不直接提供給 agent。"""
    mcp = FastMCP("FileAtlas actions", mask_error_details=True)

    async def run(tool: str, **params) -> dict:
        key, interface = _credentials()  # 必須在 async context 取得 HTTP request
        clean = {k: v for k, v in params.items() if v is not None}
        try:
            return await calls.invoke(svc, tool, key, interface, **clean)
        except ServiceError as exc:
            note = f"\n\n{exc.index['warning']}" if exc.index and "warning" in exc.index else ""
            raise ToolError(f"[{exc.status}] {exc}{note}") from exc

    read_only = {"readOnlyHint": True, "openWorldHint": False}

    @mcp.tool(annotations=read_only)
    async def list_targets() -> dict:
        """列出你可以查詢的資料夾（target），以及每個資料夾的檔案數、總大小、最近一次掃描狀態，
        索引的時間與警告（index）、和你在該資料夾的權限（rename：可否 mkdir／move／rename；remove：none／safe／permanent；op_mode 是這兩項的
        預設組合名稱 observe / organize / full，或 custom）與顯示模式（display：clear / masked）、能否依內文搜尋（text_search）。
        任何查詢前請先呼叫。"""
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
        more（數量與總大小）。每個資料夾節點都附 files / dirs / size 彙總。truncated 為 true 表示總數太多沒有列完，請縮小範圍。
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
            "內文包含（不分大小寫）；只有 list_targets 的 text_search 為 true 的資料夾可用，其他資料夾會回錯誤；結果不含內文片段；masked 模式不可用；次數有上限"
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
        id: Annotated[int | None, Field(description="entry id（其他動作回傳的 id）；與 path 擇一")] = None,  # noqa: A002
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
        confidence 為 partial 的組別只比對了大檔的頭 / 中 / 尾，不能視為確定重複，建議提醒使用者確認。
        exact 是大小與完整內容的 xxh3-128 相同；xxh3 不是密碼學雜湊，刻意製作的檔案可能內容不同而 hash 相同，
        verified 為 true 表示 SHA-256 也相同（資料夾有開啟時）；為 false 時，移除來源不可信的重複檔前請使用者確認內容。"""
        return await run("find_duplicates", target=target, min_size=min_size, path=path, limit=limit,
                         cursor=cursor)

    @mcp.tool(annotations=read_only)
    async def get_changes(
        target: Target,
        since: Annotated[str | None, Field(description="ISO 8601；預設 7 天前")] = None,
        until: Annotated[str | None, Field(description="ISO 8601；預設現在")] = None,
        change_types: Annotated[
            list[Literal["added", "modified", "deleted", "moved", "meta_changed", "quarantined"]] | None,
            Field(max_length=20, description="只看這些類型"),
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
        deferred 表示全量掃描依策略延後到允許時段。mode 為 list（只列清單，不讀內容）、incremental（只重讀有變的檔案）
        或 full（重讀所有內容）。pending_content 是還沒讀內容的檔案數：這些檔案的名稱、大小與時間已經更新，
        但還沒有 hash，也搜尋不到內文；電腦閒置時會自動讀取。"""
        return await run("get_scan_status", target=target)

    @mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True,
                           "openWorldHint": False})
    async def trigger_scan(
        target: Target,
        mode: Annotated[Literal["list", "incremental", "full"] | None, Field(description=(
            "省略時是 list。list：只列清單（名稱、大小、時間、位置），不讀檔案內容，很快；適合找不到剛新增或搬動的檔案、"
            "索引過期、只需要檔名、大小或時間時。incremental：列清單，並立即讀新增與變更的檔案；適合要找重複檔、搜尋內文、"
            "需要 hash 時。full：重讀所有檔案內容，可抓出修改時間沒變的內容變更；耗時且對儲存設備負擔大，"
            "只在懷疑索引與實際內容不一致時使用"
        ))] = None,
        full: Annotated[bool, Field(description="舊寫法，等於 mode: full")] = False,
    ) -> dict:
        """要求重新掃描某個資料夾（排入佇列，不會立即完成）。需要 API key 具備觸發掃描權限。
        先用 list，不夠再用 incremental。使用者正在用電腦時，incremental 讀檔案內容會放慢，檔案多時要等比較久。
        掃描只讀取檔案系統、更新索引，不會修改任何檔案。已有可涵蓋這次請求的排程時直接回傳該筆。
        全量請求只是排程：系統依策略決定何時執行（回傳的 policy 說明規則），可能延後到允許時段（status=deferred），
        或因距上次全量太近而改做增量。之後用 get_scan_status 查看結果。"""
        return await run("trigger_scan", target=target, mode=mode, full=full)

    @mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False,
                           "openWorldHint": False})
    async def propose_plan(
        target: Target,
        title: Annotated[str, Field(max_length=200, description="一句話說明這份計畫要做什麼")],
        ops: Annotated[list[PlanOpIn], Field(min_length=1, max_length=1000, description="依序執行的操作")],
        rationale: Annotated[str, Field(min_length=1, max_length=2000, description=(
            "給使用者看的說明，會顯示在確認視窗最上方。用使用者的語言寫 1～3 句：這次要做什麼、為什麼、會保留什麼"))],
    ) -> dict:
        """提交檔案整理計畫。你不能直接改動檔案；所有變更都要以計畫提出，由使用者決定。

        能提交哪些操作取決於 list_targets 中的 rename 與 remove：
        - 兩者都沒有（op_mode observe）：任何操作都可提出，但只是「建議」；使用者會匯出成腳本自行檢查與執行。
        - rename：mkdir / move / rename。是否需要使用者核准依資料夾設定（預設需要）。
        - remove 為 safe：可以 remove。remove 一律需要使用者核准，且只會移到隔離區（.fileatlasdelete），可以還原，也還不會釋出磁碟空間。
        - remove 為 permanent：remove 可以加 "permanent": true 真正刪除（無法復原、不能 undo）。使用者核准時
          必須輸入確認字串；請只在使用者明確要求刪除時使用，其他情況用一般 remove。

        操作格式（路徑皆為相對於資料夾根目錄、執行前的路徑）：
        - {"op":"mkdir","dest_dir":"上層資料夾","name":"新資料夾名"}
        - {"op":"move","source":"來源路徑","dest_dir":"目的資料夾"}（dest_dir 必填，根目錄為空字串；可指向本計畫前面 mkdir 的資料夾）
        - {"op":"rename","source":"來源路徑","name":"新名稱"} 或 {"op":"rename","source":"...","template":"{exif_date:%Y-%m-%d}_{seq:03d}{ext}"}
        - {"op":"remove","source":"來源路徑"}
        也可以用 source_id（其他動作回傳的 id）取代 source。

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
        succeeded / failed / partially_done / undone）與每個操作的結果；操作的 status 為 cancelled 是使用者核准時取消的，
        不會執行，計畫仍會是 succeeded。只能查詢自己提交的計畫。"""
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
