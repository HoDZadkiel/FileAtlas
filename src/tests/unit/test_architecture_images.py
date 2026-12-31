"""架構圖與流程圖有四種語言：改了 drawio 卻沒補翻譯或沒重新匯出，讀者會看到過時或混雜中文的圖（2026-12-25 之後發生過）。"""

from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parents[3] / "docs"
PAGES = {"arch": "architecture", "scan": "scan-flow", "query": "query-flow", "plan": "plan-flow"}
LANGUAGES = ["zh-Hant", "en", "ja", "zh-Hans"]
CJK = re.compile(r"[\u3000-\u30ff\u4e00-\u9fff\uff00-\uffef]")


def image(page: str, language: str) -> str:
    return PAGES[page] + ("" if language == "zh-Hant" else f".{language}") + ".svg"


def drawio_texts(page: str) -> dict[str, str]:
    diagram = ET.parse(DOCS / "architecture.drawio").getroot().find(f"diagram[@id='{page}']")
    texts = {c.get("id"): c.get("value") or c.get("label") for c in diagram.iter() if c.tag in ("mxCell", "UserObject")}
    return {cid: text for cid, text in texts.items() if cid and text}


def translations(page: str) -> dict[str, dict[str, str]]:
    return json.loads((DOCS / "architecture.i18n.json").read_text(encoding="utf-8"))[PAGES[page]]


def lines(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"\n|<[^>]+>", text) if x.strip()]


@pytest.mark.parametrize("page", PAGES)
def test_every_chinese_label_is_translated(page):
    chinese = {cid for cid, text in drawio_texts(page).items() if CJK.search(text)}
    assert chinese, "找不到圖中的文字，檢查已失效"
    assert set(translations(page)) == chinese
    for cid, texts in translations(page).items():
        assert set(texts) == set(LANGUAGES) - {"zh-Hant"}, cid
        assert not CJK.search(texts["en"]), cid


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("page", PAGES)
def test_exported_image_has_the_current_labels(page, language):
    svg = html.unescape((DOCS / "images" / image(page, language)).read_text(encoding="utf-8"))
    for cid, text in drawio_texts(page).items():
        text = text if language == "zh-Hant" else translations(page).get(cid, {}).get(language, text)
        assert not [x for x in lines(text) if x not in svg], f"{cid}：請執行 src/scripts/export_architecture.py"


@pytest.mark.parametrize("language", LANGUAGES)
def test_readme_shows_the_images_in_its_own_language(language):
    name = "README.md" if language == "en" else f"README.{language}.md"
    text = (DOCS.parent / name).read_text(encoding="utf-8")
    assert re.findall(r"\(docs/images/([^)]*)\)", text) == [image(page, language) for page in PAGES]
