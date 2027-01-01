"""日誌設定：純文字（預設）或 JSON（一行一筆，方便 Loki、ELK 等收集）。

只用標準庫 logging；log 呼叫帶的 extra（例如 target、run_id）在 JSON 模式下成為獨立欄位。
日誌一律寫到 stderr（MCP stdio 的 stdout 留給協定使用）；JSON 模式固定為 UTF-8。
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

from fileatlas.config import LogConfig

TEXT_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

# LogRecord 本身的屬性；其餘屬性都是 extra 帶進來的。color_message 是 uvicorn 附帶的 ANSI 彩色版本
_RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime", "taskName", "color_message"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.name == "uvicorn.access" and isinstance(record.args, tuple) and len(record.args) == 5:
            out["client"], out["method"], out["path"], _, out["status"] = record.args
        for k, v in vars(record).items():
            if k not in _RESERVED and not k.startswith("_") and k not in out:
                out[k] = v
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        if record.stack_info:
            out["stack"] = self.formatStack(record.stack_info)
        return json.dumps(out, ensure_ascii=False, default=str)


def configure_logging(cfg: LogConfig) -> None:
    """設定 root logger；重複呼叫會取代先前的 handler。"""
    if cfg.format == "json":
        # Windows 把 stderr 導向檔案時預設用系統編碼（例如 cp950）；日誌收集器預期 UTF-8
        enc = (getattr(sys.stderr, "encoding", None) or "").lower().replace("-", "")
        if enc != "utf8" and hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter() if cfg.format == "json" else logging.Formatter(TEXT_FORMAT))
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    root.addHandler(handler)
    root.setLevel(cfg.level)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)  # 每次 tick 都記 INFO 會淹沒其他訊息
    logging.getLogger("mcp.server.streamable_http").setLevel(logging.WARNING)  # 每個請求都記一次連線結束
    if cfg.format == "json":
        # uvicorn 與 FastMCP 預設自帶純文字 handler 與自己的層級；改成交給 root，格式與 log.level 才會一致
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastmcp"):
            lg = logging.getLogger(name)
            lg.handlers.clear()
            lg.setLevel(logging.NOTSET)
            lg.propagate = True


def uvicorn_kwargs(cfg: LogConfig) -> dict:
    """傳給 uvicorn 的額外參數：JSON 模式不讓 uvicorn 另外設定日誌（交給 root）；純文字維持 uvicorn 預設。"""
    return {"log_config": None} if cfg.format == "json" else {}
