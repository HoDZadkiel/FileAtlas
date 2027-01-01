"""PDF：頁數、標題、作者。解析在另一個程序進行（pdf_process.py）。"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from pypdf import PdfReader, apply_configuration
from pypdf.errors import LimitReachedError
from pypdf.generic import IndirectObject, PdfObject, StreamObject

from fileatlas.extractors import pdf_process
from fileatlas.extractors.base import MIB, ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.reader import BoundedReader


MAX_CPU_S = 30  # 每檔的處理時間上限（CPU 時間）
SHARED_CPU_S = 5  # 超過這個時間的檔案一次只處理一個：記憶體用量隨處理時間增加，不能讓每個擷取執行緒同時累積
MAX_STREAM = 16 * MIB  # 單一資料流解壓後的上限；頁面內容與交叉參照表用，圖片不解壓
MAX_OBJECT_STREAM = 4 * MIB  # 物件串流會整個解析成 Python 物件；一般每個幾十 KB
MAX_INFO = 10_000  # 標題與作者從子程序傳回時保留的字數；存入資料庫時還會再縮短
_heavy = threading.Lock()


class PdfTimeout(BaseException):
    """pypdf 很多地方會吞掉 Exception 後繼續，所以繼承 BaseException；extractor 必須自己處理，不能傳出去。"""


class _Reader(PdfReader):
    """pypdf 只限制單一資料流、單一物件的大小，沒有整個檔案的上限；每處理一個物件都檢查一次時間。"""

    def __init__(self, reader: BoundedReader, check: Callable[[], None]) -> None:
        self._check = check
        super().__init__(reader, strict=False)

    def read_object_header(self, stream):  # noqa: ANN001, ANN201
        self._check()
        return super().read_object_header(stream)

    def get_object(self, indirect_reference):  # noqa: ANN001, ANN201
        self._check()
        return super().get_object(indirect_reference)

    def _get_object_from_stream(self, indirect_reference: IndirectObject) -> PdfObject:
        number = self.xref_objStm[indirect_reference.idnum][0]
        stream = None if number in self.xref_objStm else self.get_object(number)
        if isinstance(stream, StreamObject) and len(stream.get_data()) > MAX_OBJECT_STREAM:
            raise LimitReachedError("PDF 的物件串流過大")
        try:
            return super()._get_object_from_stream(indirect_reference)
        finally:
            if hasattr(stream, "decoded_self"):
                stream.decoded_self = None  # 裡面的物件都已留在快取，不必再留一份解壓後的內容


@contextmanager
def open_pdf(reader: BoundedReader, deadline: float) -> Iterator[tuple[PdfReader, Callable[..., None]]]:
    """開啟 PDF；deadline 以 time.thread_time() 計。使用期間超過時拋出 PdfTimeout。
    回傳的 check 給長時間不讀取物件的地方（例如逐一執行頁面運算子）自行呼叫。"""
    alone_after = time.thread_time() + SHARED_CPU_S
    alone = False

    def check(*_: object) -> None:
        nonlocal alone
        now = time.thread_time()
        if now > deadline:
            raise PdfTimeout("PDF 處理時間過長")
        if now > alone_after and not alone:
            alone = _heavy.acquire()

    reader.check = check
    try:
        with apply_configuration(
            zlib_maximum_output_length=MAX_STREAM, lzw_maximum_output_length=MAX_STREAM,
            run_length_maximum_output_length=MAX_STREAM, ascii85_maximum_output_length=MAX_STREAM,
            brotli_maximum_output_length=MAX_STREAM, array_based_stream_maximum_output_length=MAX_STREAM,
            stream_decoding_work_maximum_length=4 * MAX_STREAM,
        ):
            yield _Reader(reader, check), check
    finally:
        reader.check = None
        if alone:
            _heavy.release()


def _clean(v: object) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s[:MAX_INFO] or None


def _info(pdf: PdfReader) -> dict:
    encrypted = pdf.is_encrypted
    if encrypted:
        try:
            pdf.decrypt("")  # 只開放沒有使用者密碼的加密檔；不嘗試破解
        except Exception:  # noqa: BLE001
            return {"encrypted": True, "pages": None, "title": None, "author": None}
    info = pdf.metadata or {}
    return {
        "encrypted": encrypted,
        "pages": len(pdf.pages),
        "title": _clean(info.get("/Title")),
        "author": _clean(info.get("/Author")),
    }


def read_info(reader: BoundedReader) -> dict:
    try:
        with open_pdf(reader, time.thread_time() + MAX_CPU_S) as (pdf, _):
            return _info(pdf)
    except PdfTimeout as exc:
        raise ValueError(str(exc)) from None


class PdfExtractor:
    name = "pdf"
    version = 2  # 2：過長的標題與作者截短
    max_read = 64 * MIB

    def applies(self, meta: FileMeta) -> bool:
        return meta.matches(meta.mime == "application/pdf", meta.ext == "pdf")

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        return ExtractResult(data=pdf_process.parse("info", reader, read_info))
