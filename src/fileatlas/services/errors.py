"""服務層錯誤。status 會寫入 audit_log；REST 對應到 HTTP 狀態碼，MCP 轉成 tool error。"""

from __future__ import annotations


class ServiceError(Exception):
    status = "error"
    http_status = 500
    index: dict | None = None  # 索引的時間與警告（D62）：查不到時最容易被當成「沒有這個檔案」


class Unauthorized(ServiceError):
    status = "unauthorized"
    http_status = 401
    key_id: int | None = None  # 已撤銷或停用的 key：明文比對相符，認得出是哪一把，記入 audit_log 供追查
    caller: str | None = None


class Forbidden(ServiceError):
    status = "forbidden"
    http_status = 403


class NotFound(ServiceError):
    status = "not_found"
    http_status = 404


class BadRequest(ServiceError):
    status = "bad_request"
    http_status = 400


class TooManyRequests(ServiceError):
    status = "rate_limited"
    http_status = 429
