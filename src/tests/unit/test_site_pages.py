"""專案頁有四種語言、各自一個靜態網頁：發行新版或改連結時漏改某一頁，該語言的訪客會看到舊版本、失效的連結或別種語言的截圖。"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SITE = ROOT / "docs" / "site"
PAGES = {"en": "index.html", "zh-Hant": "zh-Hant/index.html", "zh-Hans": "zh-Hans/index.html", "ja": "ja/index.html"}
READMES = {"en": "README.md", "zh-Hant": "README.zh-Hant.md", "zh-Hans": "README.zh-Hans.md", "ja": "README.ja.md"}


def read(lang: str) -> str:
    return (SITE / PAGES[lang]).read_text(encoding="utf-8")


def refs(html: str) -> list[str]:
    return re.findall(r'(?:src|href)="([^"]+)"', html)


def facts(html: str) -> dict[str, Counter]:
    """翻譯後也不能不同的部分：標籤結構、外部連結、版本、指令，以及複製到剪貼簿的 key 佔位字。"""
    return {
        "tags": Counter(re.findall(r"<([a-z][a-z0-9]*)", html)),
        "ids": Counter(re.findall(r'\bid="([^"]+)"', html)),
        "links": Counter(x for x in refs(html) if x.startswith(("http", "#"))),
        "versions": Counter(re.findall(r"\b\d+\.\d+\.\d+\b", html)),
        "commands": Counter(re.findall(r"(?:uv run|uv sync|git clone http|claude mcp add|fileatlas plan)[^<\n]*", html)),
        "keys": Counter(re.findall("PASTE_KEY_HERE", html)),
    }


@pytest.mark.parametrize("lang", ["zh-Hant", "zh-Hans", "ja"])
def test_every_language_has_the_same_structure_versions_links_and_commands(lang):
    source, translated = facts(read("en")), facts(read(lang))
    for kind, expected in source.items():
        assert expected, f"英文頁找不到 {kind}，檢查已失效"
        assert translated[kind] == expected, (kind, expected - translated[kind], translated[kind] - expected)


@pytest.mark.parametrize("lang", PAGES)
def test_local_files_exist_and_screenshots_are_in_the_page_language(lang):
    html = read(lang)
    base = (SITE / PAGES[lang]).parent
    local = [x for x in refs(html) if not x.startswith(("http", "#"))]
    for x in local:
        path = base / x
        assert (path / "index.html" if x.endswith("/") else path).is_file(), x
    shots = [x for x in local if x.endswith(".webp")]
    assert len(shots) == 6
    assert all(f"images/{lang}/" in x for x in shots), shots


@pytest.mark.parametrize("lang", PAGES)
def test_language_menu_reaches_every_page_and_marks_the_current_one(lang):
    html = read(lang)
    assert f'<html lang="{lang}"' in html
    menu = re.search(r'<details class="lang">.*?</details>', html, re.S)[0]
    base = (SITE / PAGES[lang]).parent
    linked = {code: (base / href / "index.html").resolve() for href, code in re.findall(r'<a href="([^"]+)" lang="([^"]+)"', menu)}
    assert linked == {code: (SITE / page).resolve() for code, page in PAGES.items()}
    assert re.findall(r'lang="([^"]+)" hreflang="[^"]+" aria-current="page"', menu) == [lang]
    assert f"{lang}: {{" in (SITE / "site.js").read_text(encoding="utf-8").replace("'", "")  # 按鈕文字


@pytest.mark.parametrize("lang", PAGES)
def test_site_matches_the_readme_version_and_agent_instructions(lang):
    html, readme = read(lang), (ROOT / READMES[lang]).read_text(encoding="utf-8")
    version = re.search(r"badge/version-(\d+\.\d+\.\d+)-", readme)[1]
    assert set(re.findall(r'cf-tag">v([\d.]+)<', html)) == {version}
    assert f"release-notes-{version}.md" in html
    assert re.search(r"```text\n(.*?)\n```", readme, re.S)[1] in html
