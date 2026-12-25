"""介面文字與程式分開放（D49）：缺翻譯、變數對不上、key 打錯時，畫面只會顯示 key 或空白，不會有任何錯誤。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from fileatlas.i18n import LOCALES, SOURCE, Message, languages, localize, match_language, request_language

SRC = Path(__file__).resolve().parents[2]
WEB = SRC / "web" / "src"
NAMESPACES = ("common", "ui", "app", "server")
PLURAL = re.compile(r"\s\|\s")
KEY = re.compile(r"""(['"`])((?:common|ui|app|server)\.[\w.$\{\}\-]+)\1""")

PY_KEY = re.compile(r"""(?:Message\(|text\(\w+, )f?"((?:app|server)\.[\w.{}]+)""")


def _flat(node: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in node.items():
        out |= _flat(v, f"{prefix}{k}.") if isinstance(v, dict) else {prefix + k: v}
    return out


def _texts(lang: str) -> dict[str, str]:
    return {k: v for ns in NAMESPACES
            for k, v in _flat(json.loads((LOCALES / lang / f"{ns}.json").read_text(encoding="utf-8")), f"{ns}.").items()}


def _sources() -> dict[Path, str]:
    web = [p for p in WEB.rglob("*") if p.suffix in (".vue", ".ts") and not p.name.endswith(".test.ts")]
    return {p: p.read_text(encoding="utf-8") for p in [*web, *(SRC / "fileatlas").rglob("*.py")]}


def _used() -> set[str]:
    # Python 的 audit 動作名稱也以 app. 開頭，所以只看傳給 Message／text 的字串
    return {m if isinstance(m, str) else m[1] for path, text in _sources().items() for m in (PY_KEY if path.suffix == ".py" else KEY).findall(text)}


@pytest.mark.parametrize("lang", [x for x in languages() if x != SOURCE])
def test_every_language_has_the_same_texts_and_variables(lang: str) -> None:
    source, other = _texts(SOURCE), _texts(lang)
    assert sorted(source.keys() - other.keys()) == [], "缺少翻譯"
    assert sorted(other.keys() - source.keys()) == [], "原文已經沒有的 key"
    marks = re.compile(r"\{\w+\}|`[^`]+`|\]\(\w+\)|\*\*")
    for key, text in source.items():
        assert other[key].strip(), key
        for form in PLURAL.split(other[key]):  # 單複數的每一種寫法都要有變數；{n} 在單數可以寫成 one
            assert set(marks.findall(form)) - {"{n}"} == set(marks.findall(PLURAL.split(text)[0])) - {"{n}"}, (key, form)
        assert ("{n}" in other[key]) == ("{n}" in text), key


@pytest.mark.parametrize("lang", list(languages()))
def test_texts_have_no_characters_with_special_meaning(lang: str) -> None:
    """vue-i18n 把 @ 當成引用、| 當成單複數；Python 端不支援單複數。"""
    for key, text in _texts(lang).items():
        assert "@" not in text, key
        assert "|" not in PLURAL.sub("", text), key
        assert not re.sub(r"\{\w+\}", "", text).count("{"), key
        assert not (key.startswith("server.") and "|" in text), key


@pytest.mark.parametrize("lang", list(languages()))
def test_every_language_has_the_agent_skill(lang: str) -> None:
    """網頁在使用者要複製 skill 時才讀這個檔；開頭的 name 與 description 是 agent 判斷何時使用的依據。"""
    head = (LOCALES / lang / "skill.md").read_text(encoding="utf-8").split("---")[1]
    assert "name: fileatlas\n" in head and "description: " in head


def test_keys_in_the_code_exist_and_none_is_left_over() -> None:
    texts, used = set(_texts(SOURCE)), _used()
    patterns = [re.compile(re.sub(r"(\\\$)?\\\{.*?\\\}", ".+", re.escape(k))) for k in used if "${" in k or "{" in k]
    exact = {k for k in used if "{" not in k}
    assert sorted(exact - texts) == [], "程式用到、語言檔沒有的 key"
    assert sorted(k for k in texts - exact if not any(p.fullmatch(k) for p in patterns)) == [], "沒有用到的 key"


def test_no_chinese_text_left_in_the_frontend() -> None:
    """寫死在畫面裡的文字切換語言時不會變。"""
    left = []
    for path, text in _sources().items():
        if path.suffix == ".py":
            continue
        text = re.sub(r"<!--.*?-->|/\*.*?\*/", "", text, flags=re.S)
        left += [f"{path.relative_to(WEB)}: {line.strip()[:80]}" for line in text.splitlines()
                 if re.search(r"[\u3400-\u9fff]", re.sub(r"(^|\s)//.*", "", line))]
    assert left == []


@pytest.mark.parametrize(("tags", "expected"), [
    (["zh-TW"], "zh-Hant"), (["zh-Hant-HK"], "zh-Hant"), (["zh-CN"], "zh-Hans"), (["zh"], "zh-Hans"),
    (["ja_JP"], "ja"), (["fr", "ja"], "ja"), (["fr"], "en"), ([], "en"),
])
def test_match_language(tags: list[str], expected: str) -> None:
    assert match_language(tags) == expected


def test_messages_stay_chinese_for_cli_and_mcp_and_are_translated_only_on_request() -> None:
    message = Message("server.missing_header", header="X-Test")
    assert message == "缺少 X-Test 標頭"
    assert localize(ValueError(message), "en") != message and "X-Test" in str(localize(ValueError(message), "en"))
    assert localize("其他來源的文字", "en") == "其他來源的文字"
    assert request_language(None) == SOURCE and request_language("ja,en;q=0.8") == "ja"
