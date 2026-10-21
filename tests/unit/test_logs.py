"""日誌格式：純文字與 JSON。"""

from __future__ import annotations

import io
import json
import logging

import pytest

from fileatlas.config import LogConfig, Settings
from fileatlas.logs import JsonFormatter, configure_logging, uvicorn_kwargs


@pytest.fixture
def restore_logging():
    root = logging.getLogger()
    saved = (list(root.handlers), root.level)
    named = {n: (list(logging.getLogger(n).handlers), logging.getLogger(n).propagate, logging.getLogger(n).level)
             for n in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastmcp")}
    yield
    root.handlers[:] = saved[0]
    root.setLevel(saved[1])
    for n, (handlers, propagate, level) in named.items():
        logging.getLogger(n).handlers[:] = handlers
        logging.getLogger(n).propagate = propagate
        logging.getLogger(n).setLevel(level)


def _record(msg="掃描 %s 失敗", args=("t",), exc_info=None, **extra) -> logging.LogRecord:
    r = logging.LogRecord("fileatlas.worker", logging.WARNING, __file__, 1, msg, args, exc_info)
    for k, v in extra.items():
        setattr(r, k, v)
    return r


def test_json_line_has_core_fields_and_extras():
    out = json.loads(JsonFormatter().format(_record(target="t", run_id=7)))
    assert out["level"] == "WARNING" and out["logger"] == "fileatlas.worker"
    assert out["msg"] == "掃描 t 失敗"
    assert out["target"] == "t" and out["run_id"] == 7
    assert out["ts"].endswith("+00:00")
    assert "args" not in out and "exc" not in out


def test_json_keeps_chinese_and_one_line_with_exception():
    try:
        raise ValueError("壞掉\n第二行")
    except ValueError:
        import sys

        line = JsonFormatter().format(_record(exc_info=sys.exc_info()))
    assert "\n" not in line and "掃描" in line  # 不跳脫中文、一筆一行
    assert "ValueError: 壞掉" in json.loads(line)["exc"]


def test_json_extra_cannot_override_core_fields_and_unserializable_values_become_str():
    out = json.loads(JsonFormatter().format(_record(msg="x", args=(), level="偽造", obj=object())))
    assert out["level"] == "WARNING" and out["obj"].startswith("<object")


def test_uvicorn_access_fields_and_no_color_message():
    r = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                          ("127.0.0.1:5000", "GET", "/healthz", "1.1", 200), None)
    r.color_message = "\x1b[36m彩色\x1b[0m"
    out = json.loads(JsonFormatter().format(r))
    assert (out["client"], out["method"], out["path"], out["status"]) == ("127.0.0.1:5000", "GET", "/healthz", 200)
    assert "color_message" not in out


def test_configure_json_routes_everything_through_root(restore_logging, monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr("sys.stderr", buf)
    logging.getLogger("uvicorn.access").addHandler(logging.StreamHandler(io.StringIO()))  # uvicorn 自帶的 handler
    logging.getLogger("fastmcp").setLevel(logging.INFO)  # import fastmcp 時會自行設定層級
    configure_logging(LogConfig(format="json", level="debug"))
    logging.getLogger("uvicorn.access").info("GET /healthz 200")
    logging.getLogger("fastmcp.server").debug("mcp")
    logging.getLogger("apscheduler.scheduler").info("tick")  # 被調成 WARNING
    lines = [json.loads(x) for x in buf.getvalue().splitlines()]
    assert [x["logger"] for x in lines] == ["uvicorn.access", "fastmcp.server"]
    assert uvicorn_kwargs(LogConfig(format="json")) == {"log_config": None}


def test_configure_text_is_default(restore_logging, monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr("sys.stderr", buf)
    configure_logging(Settings().log)
    configure_logging(Settings().log)  # 重複呼叫不會重複輸出
    logging.getLogger("fileatlas.x").info("哈囉")
    logging.getLogger("fileatlas.x").debug("看不到")
    assert buf.getvalue().count("INFO fileatlas.x: 哈囉") == 1 and "看不到" not in buf.getvalue()
    assert uvicorn_kwargs(LogConfig()) == {}


def test_log_settings_from_env(monkeypatch):
    monkeypatch.setenv("FILEATLAS_LOG__FORMAT", "json")
    monkeypatch.setenv("FILEATLAS_LOG__LEVEL", "warning")
    assert Settings().log == LogConfig(format="json", level="WARNING")
    with pytest.raises(ValueError):
        LogConfig(format="xml")
