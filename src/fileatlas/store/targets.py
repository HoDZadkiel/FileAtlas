"""把 YAML 中的掃描目標同步進 scan_targets。YAML 移除的目標只停用，不刪除資料。"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from fileatlas.config import Settings, TargetConfig
from fileatlas.store.models import ScanTarget, utcnow


@dataclass(frozen=True, slots=True)
class SyncResult:
    created: list[str]
    updated: list[str]
    disabled: list[str]


def _values(t: TargetConfig) -> dict:
    return {
        "root_path": str(t.root),
        "cron": t.cron,
        "config": t.model_dump(mode="json"),
        "case_sensitive": t.effective_case_sensitive,
        "inode_stable": t.inode_stable,
        "max_mode": t.max_mode,
        "min_display": t.min_display,
        "auto_approve_organize": t.auto_approve_organize,
        "enabled": t.enabled,
    }


def target_config(row: ScanTarget) -> TargetConfig:
    """DB 中 target 的設定（同步自 YAML 的完整內容）。"""
    return TargetConfig.model_validate(row.config)


def sync_targets(session: Session, settings: Settings) -> SyncResult:
    existing = {t.name: t for t in session.scalars(select(ScanTarget))}
    created, updated, disabled = [], [], []
    for cfg in settings.targets:
        values = _values(cfg)
        row = existing.pop(cfg.name, None)
        if row is None:
            session.add(ScanTarget(name=cfg.name, **values))
            created.append(cfg.name)
        elif any(getattr(row, k) != v for k, v in values.items()):
            for k, v in values.items():
                setattr(row, k, v)
            row.updated_at = utcnow()
            updated.append(cfg.name)
    for row in existing.values():
        if row.enabled:
            row.enabled = False
            row.updated_at = utcnow()
            disabled.append(row.name)
    session.commit()
    return SyncResult(created, updated, disabled)
