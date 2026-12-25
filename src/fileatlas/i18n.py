"""介面文字的多語言（D49）：文字放在 locales/<語言>/*.json，程式只寫 key。

網頁與設定 App 的前端在開啟時載入同一批檔案，所以改文字或新增語言都不必重新建置前端。
CLI、MCP、REST 與日誌維持繁體中文：`Message` 本身就是繁體中文字串，只有網頁端點才用 `localize` 換語言。
"""

from __future__ import annotations

import json
import locale
import re
import sys
from functools import cache
from pathlib import Path

LOCALES = Path(__file__).parent / "locales"
SOURCE = "zh-Hant"  # 原文；沒有指定語言時也用它
FALLBACK = "en"  # 使用者的語言不在清單內
_FIELD = re.compile(r"\{(\w+)\}")


@cache
def languages() -> dict[str, dict]:
    return json.loads((LOCALES / "languages.json").read_text(encoding="utf-8"))


@cache
def _texts(lang: str, namespace: str) -> dict:
    return json.loads((LOCALES / lang / f"{namespace}.json").read_text(encoding="utf-8"))


def match_language(tags: list[str]) -> str:
    """依序比對使用者的語言（例如 zh-HK、en-GB），取對應最精確的支援語言。"""
    for tag in tags:
        tag = tag.strip().lower().replace("_", "-")
        hits = [(len(m), code) for code, info in languages().items() for m in info["match"]
                if tag == m or tag.startswith(m + "-")]
        if hits:
            return max(hits)[1]
    return FALLBACK


def request_language(accept_language: str | None) -> str:
    """HTTP 的 Accept-Language；前端送的是目前選用的語言。"""
    if not accept_language:
        return SOURCE
    return match_language([part.split(";")[0] for part in accept_language.split(",")])


def system_language() -> str:
    if sys.platform == "win32":
        import ctypes

        tag = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    else:
        tag = locale.getlocale()[0]
    return match_language([tag] if tag else [])


def text(lang: str, key: str, **params: object) -> str:
    """key 的第一段是檔名，例如 server.port_in_use。"""
    namespace, *path = key.split(".")
    node = _texts(lang, namespace)
    for part in path:
        node = node[part]
    return _FIELD.sub(lambda m: str(localize(params[m[1]], lang)), node)


class Message(str):
    """可以換語言的訊息：當一般字串用時就是繁體中文。"""

    key: str
    params: dict[str, object]

    def __new__(cls, key: str, **params: object) -> Message:
        self = super().__new__(cls, text(SOURCE, key, **params))
        self.key, self.params = key, params
        return self


def localize(value: object, lang: str) -> object:
    """Message，或以 Message 建立的例外，換成指定的語言；其他原樣傳回。"""
    if isinstance(value, Exception):
        value = value.args[0] if value.args and isinstance(value.args[0], Message) else str(value)
    return text(lang, value.key, **value.params) if isinstance(value, Message) else value
