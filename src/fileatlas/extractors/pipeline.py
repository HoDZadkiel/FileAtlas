"""對單一檔案依序執行所有適用的 extractor。可在執行緒池中呼叫；本模組不碰 DB。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace

from fileatlas.extractors.base import ENTRY_FIELDS, ExtractOptions, Extractor, FileMeta
from fileatlas.extractors.reader import BoundedReader, Throttle
from fileatlas.platform.fs import classify_os_error, open_readonly


@dataclass(frozen=True, slots=True)
class Job:
    entry_id: int
    os_path: str
    meta: FileMeta
    mtime_ns: int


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


def run_job(job: Job, extractors: list[Extractor], opts: ExtractOptions,
            throttle: Throttle | None = None) -> JobResult:
    result = JobResult(job.entry_id)
    try:
        f = open_readonly(job.os_path)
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
                res = ex.extract(BoundedReader(f, meta.size, limit, throttle), meta, opts)
            except Exception as exc:  # noqa: BLE001 — 單一 extractor 失敗不影響其他
                result.features.append(FeatureOut(ex.name, ex.version, None, f"{type(exc).__name__}: {exc}"))
                continue
            fields = {k: v for k, v in res.fields.items() if k in ENTRY_FIELDS}
            result.fields.update(fields)
            result.features.append(FeatureOut(ex.name, ex.version, res.data, None))
            if res.text is not None:
                result.text = res.text
            if "mime" in fields:
                by_content = (res.data or {}).get("source") == "magic"
                meta = replace(meta, mime=fields["mime"], mime_from_content=by_content)
        st = os.fstat(f.fileno())
    result.unstable = (st.st_size, st.st_mtime_ns) != (job.meta.size, job.mtime_ns)
    return result
