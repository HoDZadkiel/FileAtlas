"""把 YAML 中的掃描目標同步進 scan_targets。YAML 移除的目標只停用，不刪除資料。"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from fileatlas.config import PROFILE_DEFAULTS, Settings, TargetConfig, default_case_sensitive
from fileatlas.store.models import ScanTarget, utcnow


@dataclass(frozen=True, slots=True)
class SyncResult:
    created: list[str]
    updated: list[str]
    disabled: list[str]


def resolve_case(t: TargetConfig, profile: str | None, row: ScanTarget | None) -> tuple[bool, str]:
    """大小寫的生效值與來源：target 設定 > profile > 掃描實測（保留在 DB）> 平台推定。"""
    if t.case_sensitive is not None:
        return t.case_sensitive, "target"
    by_profile = PROFILE_DEFAULTS.get(profile or "", {}).get("case_sensitive")
    if by_profile is not None:
        return by_profile, "profile"
    if row is not None and row.case_source == "detected":
        return row.case_sensitive, "detected"
    return default_case_sensitive(), "platform"


def _values(t: TargetConfig, settings: Settings, row: ScanTarget | None) -> dict:
    case, source = resolve_case(t, settings.effective_profile, row)
    return {
        "root_path": str(t.root),
        "cron": t.cron,
        "config": {**t.model_dump(mode="json"), "ask_before_run": settings.ask_before_run},
        "case_sensitive": case,
        "case_source": source,
        "inode_stable": t.inode_stable,
        "max_mode": t.max_mode,
        "min_display": t.min_display,
        "auto_approve_organize": t.auto_approve_organize,
        "enabled": t.enabled,
    }


def target_config(row: ScanTarget) -> TargetConfig:
    """DB 中 target 的設定（同步自 YAML 的完整內容）。"""
    return TargetConfig.model_validate(row.config)


def asks_before_run(row: ScanTarget) -> bool:
    """執行計畫前是否要使用者核准（D55）。全域設定，隨 target 同步：所有行程（含 stdio MCP）不用重新啟動就生效。"""
    return row.config.get("ask_before_run") is not False


def sync_targets(session: Session, settings: Settings) -> SyncResult:
    existing = {t.name: t for t in session.scalars(select(ScanTarget))}
    created, updated, disabled = [], [], []
    for cfg in settings.targets:
        row = existing.pop(cfg.name, None)
        values = _values(cfg, settings, row)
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
