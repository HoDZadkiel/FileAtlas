"""README 有四種語言：發行新版或改連結時只改了英文版（首頁顯示的 README.md），其他語言的使用者會下載到舊檔名或點到失效的連結。"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
TRANSLATIONS = ["README.zh-Hant.md", "README.zh-Hans.md", "README.ja.md"]


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def links(text: str) -> list[str]:
    return re.findall(r"\]\(([^)\s]+)\)", text)


def facts(text: str) -> dict[str, Counter]:
    """翻譯後也不能不同的部分：版本、下載檔名、連結、網址、指令名稱與標題層級。"""
    return {
        # 架構圖與流程圖每種語言各有一張，由 test_architecture_images.py 檢查
        "links": Counter(x for x in links(text) if not x.startswith(("README", "docs/images/"))),
        "versions": Counter(re.findall(r"\b\d+\.\d+\.\d+\b", text)),
        "files": Counter(re.findall(r"`(fileatlas-[^`]+)`", text)),
        "commands": Counter(re.findall(r"^(?:uv run|uv sync|copy|\$env:)\S*(?: [\w-]+){0,2}", text, re.M)),
        "roadmap": Counter(re.findall(r"^- \[[ x]\]", text, re.M)),
        "headings": Counter(re.findall(r"^#+(?= )", text, re.M)),
    }


@pytest.mark.parametrize("name", TRANSLATIONS)
def test_translated_readme_has_the_same_downloads_links_and_commands(name):
    source, translated = facts(read("README.md")), facts(read(name))
    for kind, expected in source.items():
        assert expected, f"README.md 找不到 {kind}，檢查已失效"
        assert translated[kind] == expected, (kind, expected - translated[kind], translated[kind] - expected)


@pytest.mark.parametrize("name", ["README.md", *TRANSLATIONS])
def test_every_language_links_to_existing_files_and_the_other_languages(name):
    text = read(name)
    local = {x.split("#")[0] for x in links(text) if not x.startswith("http")}
    assert not [x for x in local if not (ROOT / x).exists()]
    assert {"README.md", *TRANSLATIONS} - {name} <= local
