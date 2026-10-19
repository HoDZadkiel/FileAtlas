"""人工處理被安全閥擋下的 run（只由 CLI 呼叫）。"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from fileatlas.store.models import ScanPendingDeletion, ScanRun
from fileatlas.surveyor.runner import delete_subtrees, recompute_aggregates


class RunStateError(Exception):
    pass


def _suspicious_latest(s: Session, run_id: int) -> ScanRun:
    run = s.get(ScanRun, run_id)
    if run is None:
        raise RunStateError(f"找不到 run {run_id}")
    if run.status != "suspicious":
        raise RunStateError(f"run {run_id} 狀態為 {run.status}，不是 suspicious")
    newer = s.scalar(
        select(ScanRun.id).where(
            ScanRun.target_id == run.target_id,
            ScanRun.id > run.id,
            ScanRun.status.in_(["running", "succeeded", "suspicious"]),
        )
    )
    if newer is not None:
        raise RunStateError(f"之後已有 run {newer}，這筆刪除候選已過時；請以最新的 run 為準")
    return run


def pending_paths(s: Session, run_id: int) -> list[str]:
    return list(
        s.scalars(
            select(ScanPendingDeletion.rel_path)
            .where(ScanPendingDeletion.run_id == run_id)
            .order_by(ScanPendingDeletion.rel_path)
        )
    )


def approve_run(s: Session, run_id: int) -> int:
    """套用暫存的刪除，回傳實際刪除筆數。"""
    run = _suspicious_latest(s, run_id)
    # 依路徑前綴刪除：最上層項目可能已被配對成搬移而不在原路徑，但其底下未配對的子項仍需移除
    removed = delete_subtrees(s, run.target_id, run.id, pending_paths(s, run_id))
    recompute_aggregates(s, run.target_id)
    s.execute(delete(ScanPendingDeletion).where(ScanPendingDeletion.run_id == run_id))
    run.deleted = removed
    run.status = "succeeded"
    run.notes = (run.notes or "") + f"｜已人工核准刪除 {removed} 筆"
    s.commit()
    return removed


def reject_run(s: Session, run_id: int) -> None:
    """丟棄暫存的刪除，索引維持原狀。"""
    run = _suspicious_latest(s, run_id)
    s.execute(delete(ScanPendingDeletion).where(ScanPendingDeletion.run_id == run_id))
    run.status = "succeeded"
    run.notes = (run.notes or "") + "｜刪除候選已人工拒絕，未套用"
    s.commit()
