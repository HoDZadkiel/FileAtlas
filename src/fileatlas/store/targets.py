"""把 YAML 中的掃描目標同步進 scan_targets。YAML 移除的目標只停用，不刪除資料。"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from fileatlas.config import PROFILE_DEFAULTS, Settings, TargetConfig, default_case_sensitive
from fileatlas.platform.fs import to_os_path
from fileatlas.store.models import ScanTarget, utcnow

REAL_ROOT = "real_root"  # ScanTarget.config 裡記錄根目錄實際位置的欄位；設定檔沒有這一項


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


def real_root(root: str | Path) -> str:
    """根目錄解開連結後的實際位置，只用來比對有沒有變。不比對裝置編號與 inode：NAS 重新掛載後會變。
    Windows 的磁碟機代號對應到哪裡由使用者自己決定，重新對應到另一個伺服器名稱不算改變。"""
    path = to_os_path(str(Path(root)))
    real = os.path.normcase(os.path.realpath(path))
    if sys.platform == "win32" and (drive := os.path.normcase(os.path.splitdrive(path)[0])):
        base = os.path.normcase(os.path.realpath(drive + os.sep)).rstrip(os.sep)
        if base != drive and (real.rstrip(os.sep) + os.sep).startswith(base + os.sep):
            real = drive + real[len(base):]
    return real.rstrip(os.sep) or os.sep


def root_moved(row: ScanTarget) -> bool:
    """根目錄現在指向另一個位置嗎（例如被換成連到別處的連結）？還沒有紀錄時記下目前的位置，由呼叫端 commit。
    掃描與執行 Plan 之前都要確認：能改寫上層資料夾的其他帳號，可以把它換成使用者沒有選過的資料夾。"""
    now, seen = real_root(row.root_path), row.config.get(REAL_ROOT)
    if seen is None:
        row.config = {**row.config, REAL_ROOT: now}
    return seen not in (None, now)


ROOT_MOVED = "資料夾的實際位置和加入時不同，可能被換成了連結。確認沒有問題後，請停用再重新啟用這個資料夾"


def _known_root(t: TargetConfig, row: ScanTarget | None) -> str | None:
    """已記錄的實際位置。改了位置、或使用者重新啟用時不沿用，下次掃描或執行 Plan 時重新記錄。"""
    if row is None or row.root_path != str(t.root) or (t.enabled and not row.enabled):
        return None
    return row.config.get(REAL_ROOT)


def _values(t: TargetConfig, settings: Settings, row: ScanTarget | None, known_root: str | None) -> dict:
    case, source = resolve_case(t, settings.effective_profile, row)
    # 掃描記下的「索引符合哪一組規則」（surveyor/current_rules.py）不屬於設定，要保留
    kept = {k: v for k, v in (row.config if row is not None else {}).items() if k == "indexed"}
    if known_root:
        kept[REAL_ROOT] = known_root
    return {
        "root_path": str(t.root),
        "cron": t.cron,
        "config": {**t.model_dump(mode="json"), "ask_before_run": settings.ask_before_run, **kept},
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


def sync_targets(session: Session, settings: Settings, real_roots: dict[str, str] | None = None) -> SyncResult:
    """real_roots：{target 名稱: 使用者同意加入時的實際位置}，只有設定 App 新增資料夾時會給。"""
    existing = {t.name: t for t in session.scalars(select(ScanTarget))}
    created, updated, disabled = [], [], []
    for cfg in settings.targets:
        row = existing.pop(cfg.name, None)
        values = _values(cfg, settings, row, (real_roots or {}).get(cfg.name) or _known_root(cfg, row))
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
