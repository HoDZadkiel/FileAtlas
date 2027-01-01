"""名稱的顯示：核准的人只看得到畫面上的名稱，兩個不同的名稱看起來不能一樣，正常的檔名也不能被標得看不懂。"""

import json
import re
import unicodedata
from pathlib import Path

import pytest

from fileatlas.services.shaping import TEXT_EMOJI, ZWJ_SEQUENCES, cell_width, visible, wrap_cells

SRC = Path(__file__).parents[2]
CASES = json.loads((SRC / "tests/data/visible_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("group", CASES, ids=[g["why"] for g in CASES])
def test_shared_cases(group):
    """網頁的 visible.test.ts 用同一份案例：同一個名稱在 CLI、確認視窗與網頁要顯示成一樣。"""
    assert [visible(text, group["prose"]) for text, _ in group["cases"]] == [shown for _, shown in group["cases"]]


def test_marked_text_can_be_marked_again():
    """資料可能在後端與前端各處理一次，結果不能改變。"""
    for group in CASES:
        for text, shown in group["cases"]:
            assert visible(shown, group["prose"]) == shown, text


def test_emoji_tables_match_the_web():
    """字元表與組合清單各存一份：只改一邊的話，同一個名稱在網頁與確認視窗會不一樣。"""
    web = (SRC / "web/src/utils/visible.ts").read_text(encoding="utf-8")
    assert re.sub(r"'\s*\+\s*'", "", web).count(f"'{TEXT_EMOJI}'") == 1
    listed = web[web.index("const ZWJ_SEQUENCES = ["):]
    listed = listed[: listed.index("\n]")]
    assert [ln.strip().removesuffix(",").strip("'").replace("\\\\", "\\") for ln in listed.splitlines()[1:]] == ZWJ_SEQUENCES


@pytest.mark.parametrize("text", ["\u4dc0", "\u2630", "\u268a", "\U0001d300", "\U0001d360", "\U0001f000", "\U0001f6d8", "\u2764", "\u2194", "\U0001fadf"])
def test_symbols_of_uncertain_width_count_as_two_columns(text):
    """終端機可能畫成兩欄：少算的話終端機會自己折行，接續的那一行前面沒有「│」。"""
    assert cell_width(text) == 2


def test_unassigned_characters_count_as_two_columns():
    """終端機的 Unicode 可能比 Python 新，已經知道這些字元是寬的。"""
    assert all(cell_width(chr(c)) == 2 for c in range(0x20000) if unicodedata.category(chr(c)) == "Cn")


def test_letters_keep_their_real_width():
    assert cell_width("abc-1.txt") == 9 and cell_width("עברית") == 5 and cell_width("計畫") == 4 and cell_width("ｱ") == 1


@pytest.mark.parametrize(("first", "text"), [(79, "a\tb\tc"), (75, "x" * 60 + "\t" * 5 + "end"), (3, "\t\tx")])
def test_tabs_are_measured_to_the_next_stop(first, text):
    """定位字元會跳到 8 的倍數欄：以一欄計算的話，後面的字會超出右邊界。"""
    rows = wrap_cells(text, 75, first=first, edge=79)
    assert "".join(rows) == text
    for n, row in enumerate(rows):
        lead = 79 - (75 if n else first)
        assert len((" " * lead + row).expandtabs(8)) <= 79
