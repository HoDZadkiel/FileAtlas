"""對單一檔案依序執行所有適用的 extractor。可在執行緒池中呼叫；本模組不碰 DB。"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from fileatlas.extractors.base import ENTRY_FIELDS, ExtractOptions, Extractor, ExtractResult, FileMeta
from fileatlas.extractors.reader import BoundedReader, Throttle
from fileatlas.platform.fs import clamp_ns, classify_os_error, open_readonly
from fileatlas.platform.names import storable

MAX_ERROR = 2000  # 錯誤訊息保留的字數：有些函式庫會把檔案內容放進訊息
MAX_VALUE = 2000  # 特徵中單一文字（標題、作者等）保留的字數；不小於 text_snippet_chars 的上限


@dataclass(frozen=True, slots=True)
class Job:
    entry_id: int
    os_path: str
    meta: FileMeta
    mtime_ns: int
    root: str | None = None  # 掃描的根目錄：開檔時以下不得經過連結
    follow_symlinks: bool = False
    refuse: Callable[[str], bool] | None = None  # 跟隨連結時，依檔案實際的位置決定要不要讀取


@dataclass(frozen=True, slots=True)
class FeatureOut:
    extractor: str
    version: int
    data: dict | None
    error: str | None


@dataclass(slots=True)
class JobResult:
    entry_id: int
    fields: dict = field(default_factory=dict)
    features: list[FeatureOut] = field(default_factory=list)
    unstable: bool = False  # 讀取期間檔案被改動，下一輪需重新確認
    text: str | None = None  # content extractor 擷取的內文（寫入 entry_text）
    open_error: tuple[str, str] | None = None  # (error_type, message)


def _clean(v: object) -> object:
    if isinstance(v, str):
        return storable(v, MAX_VALUE)
    if isinstance(v, dict):
        return {storable(k, MAX_VALUE) if isinstance(k, str) else k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, float) and not math.isfinite(v):
        return None  # PostgreSQL 的 JSON 不接受 NaN 與 Infinity
    return v


def _storable_result(res: ExtractResult) -> ExtractResult:
    """寫入資料庫是整批一起做的，一筆寫不進去整次掃描就失敗；所以在這裡先確認，有問題只算這個檔案的錯誤。"""
    data = _clean(res.data)
    json.dumps(data)
    return ExtractResult(data, _clean(res.fields), storable(res.text) if res.text is not None else None)


def run_job(job: Job, extractors: list[Extractor], opts: ExtractOptions,
            throttle: Throttle | None = None) -> JobResult:
    result = JobResult(job.entry_id)
    try:
        f = open_readonly(job.os_path, job.root, job.follow_symlinks, job.refuse)
    except OSError as exc:
        result.open_error = (classify_os_error(exc), str(exc))
        return result
    meta = job.meta
    with f:
        for ex in extractors:
            if not ex.applies(meta):
                continue
            limit = meta.size if ex.max_read is None else ex.max_read
            try:
                res = _storable_result(ex.extract(BoundedReader(f, meta.size, limit, throttle), meta, opts))
            except Exception as exc:  # noqa: BLE001 — 單一 extractor 失敗不影響其他
                error = storable(f"{type(exc).__name__}: {exc}", MAX_ERROR)
                result.features.append(FeatureOut(ex.name, ex.version, None, error))
                continue
            fields = {k: v for k, v in res.fields.items() if k in ENTRY_FIELDS}
            result.fields.update(fields)
            result.features.append(FeatureOut(ex.name, ex.version, res.data, None))
            if res.text is not None:
                result.text = res.text
            if "mime" in fields:
                by_content = (res.data or {}).get("source") == "magic"
                meta = replace(meta, mime=fields["mime"], mime_from_content=by_content)
        try:
            st = os.fstat(f.fileno())
        except OSError:  # 網路檔案系統上，檔案在讀取期間被別人刪掉或換掉：無法確認讀到的是不是同一份
            result.unstable = True
            return result
    result.unstable = (st.st_size, clamp_ns(st.st_mtime_ns)) != (job.meta.size, job.mtime_ns)
    return result
