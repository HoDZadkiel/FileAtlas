"""服務層錯誤。status 會寫入 audit_log；REST 對應到 HTTP 狀態碼，MCP 轉成 tool error。"""

from __future__ import annotations


class ServiceError(Exception):
    status = "error"
    http_status = 500


class Unauthorized(ServiceError):
    status = "unauthorized"
    http_status = 401


class Forbidden(ServiceError):
    status = "forbidden"
    http_status = 403


class NotFound(ServiceError):
    status = "not_found"
    http_status = 404


class BadRequest(ServiceError):
    status = "bad_request"
    http_status = 400
