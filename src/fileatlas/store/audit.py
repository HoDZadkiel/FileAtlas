"""agent 行為紀錄（D40）：audit_log 的查詢、Executor 寫入與保留期限。"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from fileatlas.store.models import ApiKey, AuditLog, Plan, PlanOp, utcnow

PRUNE_BATCH = 5000
AGENT_INTERFACES = ("rest", "mcp-stdio", "mcp-http")


def record_op(s: Session, plan: Plan, op: PlanOp, action: str, status: str, error: str | None) -> None:
    """Executor 的每一步（執行與 undo）寫一筆，連到提出 Plan 的 key。masked 的 Plan 不記路徑與錯誤訊息
    （訊息含路徑），只記哪一步、成功與否。"""
    params = {"plan_id": plan.id, "seq": op.seq, "op": op.op}
    if op.permanent:
        params["permanent"] = True
    masked = plan.display_at_submit == "masked"
    if not masked:
        params.update({k: v for k, v in (("source", op.src_rel_path), ("dest", op.dst_rel_path)) if v})
    s.add(AuditLog(
        api_key_id=plan.api_key_id, caller=plan.caller, interface="executor", tool=f"{action}.{op.op}",
        params=params, duration_ms=0, status=status, error=("(masked)" if masked and error else error),
    ))


def record_blocked(s: Session, plan: Plan, error: str) -> None:
    """整份 Plan 在第一步之前就被擋下（權限上限調低、掛載或檔案不符）：沒有任何一步可記，另記一筆。"""
    s.add(AuditLog(
        api_key_id=plan.api_key_id, caller=plan.caller, interface="executor", tool="plan.blocked",
        params={"plan_id": plan.id}, duration_ms=0, status="error",
        error="(masked)" if plan.display_at_submit == "masked" else error,
    ))


def key_name(r: AuditLog) -> str | None:
    """這筆紀錄使用的 API key；網頁帳號、本機操作與認不出來的 key 為 None（caller 是共用欄位）。"""
    return r.caller if r.api_key_id is not None else None


def list_audit(s: Session, since: datetime | None = None, until: datetime | None = None, key: str | None = None,
               tool: str | None = None, status: str | None = None, interface: str | None = None,
               limit: int = 100, before: int | None = None) -> list[AuditLog]:
    """interface="agent"：agent 的呼叫（REST 與 MCP）。before：只取 id 更小的（分頁）。"""
    q = select(AuditLog)
    if since is not None:
        q = q.where(AuditLog.ts >= since)
    if until is not None:
        q = q.where(AuditLog.ts < until)
    if key is not None:  # key 名稱：用 id 比對（caller 可能是作業系統使用者或網頁帳號）
        q = q.where(AuditLog.api_key_id.in_(select(ApiKey.id).where(ApiKey.name == key)))
    if tool is not None:
        q = q.where(AuditLog.tool.startswith(tool, autoescape=True))
    if status is not None:
        q = q.where(AuditLog.status == status)
    if interface is not None:
        q = q.where(AuditLog.interface.in_(AGENT_INTERFACES if interface == "agent" else (interface,)))
    if before is not None:
        q = q.where(AuditLog.id < before)
    return list(s.scalars(q.order_by(AuditLog.id.desc()).limit(limit)))


def prune_audit(s: Session, days: int, now: datetime | None = None, batch: int = PRUNE_BATCH) -> int:
    """刪除早於 audit_days 的紀錄（0＝永久保留），回傳刪除筆數。每批都會 commit。"""
    if days <= 0:
        return 0
    cutoff = (now or utcnow()) - timedelta(days=days)
    total = 0
    while True:
        ids = list(s.scalars(select(AuditLog.id).where(AuditLog.ts < cutoff).limit(batch)))
        if not ids:
            return total
        s.execute(delete(AuditLog).where(AuditLog.id.in_(ids)))
        s.commit()
        total += len(ids)
