"""Prometheus metrics。

- 狀態類（檔案數、最近掃描、Plan 與隔離區數量）每次 scrape 時從 DB 讀取，拆分部署時每個行程都看得到一致的數字
- 事件類（tool 呼叫次數、掃描耗時）由發生的行程自行累計
"""

from __future__ import annotations

import threading
import time
from datetime import UTC

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.store.models import Entry, Plan, QuarantineItem, ScanRun, ScanTarget, utcnow

REGISTRY = CollectorRegistry()

TOOL_CALLS = Counter(
    "fileatlas_tool_calls", "API / MCP tool 呼叫次數", ["tool", "interface", "status"], registry=REGISTRY
)
SCAN_DURATION = Histogram(
    "fileatlas_scan_duration_seconds", "掃描耗時", ["target"],
    buckets=(1, 5, 15, 60, 300, 900, 3600, 10800, 43200), registry=REGISTRY,
)
HISTORY_PRUNED = Counter("fileatlas_history_pruned", "依保留天數清除的變更歷史筆數", ["target"], registry=REGISTRY)
PLAN_EXECUTIONS = Counter("fileatlas_plan_executions", "Executor 執行結果", ["status"], registry=REGISTRY)


CACHE_SECONDS = 5


class DbCollector:
    def __init__(self, sf: sessionmaker[Session]) -> None:
        self._sf = sf
        self._lock = threading.Lock()
        self._cache: dict[bool, tuple[float, list[GaugeMetricFamily]]] = {}

    def collect(self, targets: bool) -> list[GaugeMetricFamily]:
        """targets：是否包含每個 target 的統計。沒有 key 也能要求，所以幾秒內重複的要求不再查詢資料庫。"""
        with self._lock:
            at, found = self._cache.get(targets, (0.0, []))
            if not found or time.monotonic() - at > CACHE_SECONDS:
                found = self._query(targets)
                self._cache[targets] = time.monotonic(), found
            return found

    def _query(self, targets: bool) -> list[GaugeMetricFamily]:
        files = GaugeMetricFamily("fileatlas_target_files", "索引中的檔案數", labels=["target"])
        size = GaugeMetricFamily("fileatlas_target_bytes", "索引中的檔案總大小", labels=["target"])
        last_ts = GaugeMetricFamily("fileatlas_last_scan_timestamp_seconds", "最近一次掃描結束時間", labels=["target"])
        last_ok = GaugeMetricFamily("fileatlas_last_scan_succeeded", "最近一次掃描是否成功（1/0）", labels=["target", "status"])
        last_err = GaugeMetricFamily("fileatlas_last_scan_errors", "最近一次掃描的錯誤數", labels=["target"])
        plans = GaugeMetricFamily("fileatlas_plans", "各狀態的 Plan 數", labels=["status"])
        quarantine = GaugeMetricFamily("fileatlas_quarantine_items", "隔離區項目數", labels=["state"])
        with self._sf() as s:
            for t in s.scalars(select(ScanTarget).where(ScanTarget.enabled.is_(True))) if targets else ():
                root = s.scalar(select(Entry).where(Entry.target_id == t.id, Entry.rel_path == ""))
                files.add_metric([t.name], (root.subtree_files or 0) if root else 0)
                size.add_metric([t.name], (root.subtree_size or 0) if root else 0)
                last = s.scalar(select(ScanRun).where(
                    ScanRun.target_id == t.id, ScanRun.finished_at.is_not(None)).order_by(ScanRun.id.desc()).limit(1))
                if last is not None:
                    fin = last.finished_at if last.finished_at.tzinfo else last.finished_at.replace(tzinfo=UTC)
                    last_ts.add_metric([t.name], fin.timestamp())
                    last_ok.add_metric([t.name, last.status], 1 if last.status == "succeeded" else 0)
                    last_err.add_metric([t.name], last.errors)
            for status, n in s.execute(select(Plan.status, func.count()).group_by(Plan.status)):
                plans.add_metric([status], n)
            active, expired = s.execute(select(
                func.count(), func.count(case((QuarantineItem.expires_at <= utcnow(), 1)))).where(
                QuarantineItem.restored_at.is_(None), QuarantineItem.purged_at.is_(None))).one()
            quarantine.add_metric(["active"], active - expired)
            quarantine.add_metric(["expired"], expired)
        return [*([files, size, last_ts, last_ok, last_err] if targets else []), plans, quarantine]


_db: dict[int, DbCollector] = {}


def register_db_collector(sf: sessionmaker[Session]) -> None:
    if id(sf) not in _db:
        _db[id(sf)] = DbCollector(sf)


class _Collector:
    def __init__(self, targets: bool) -> None:
        self._targets = targets

    def collect(self):  # noqa: ANN201
        yield from (m for m in REGISTRY.collect()
                    if self._targets or not any("target" in x.labels for x in m.samples))
        for db in _db.values():
            yield from db.collect(self._targets)


def render(targets: bool) -> bytes:
    """targets：是否包含每個 target 的名稱與統計（只給能看全部 target 的呼叫者）。"""
    return generate_latest(_Collector(targets))
