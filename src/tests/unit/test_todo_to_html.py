"""src/scripts/todo_to_html.py：docs/todo-history.md 轉成 HTML。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("todo_to_html", ROOT / "src" / "scripts" / "todo_to_html.py")
todo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(todo)

SAMPLE = """# 測試清單
> 給 agent 的說明
更新日期：2026-12-12

## 分類 A
- [ ] 未完成 `x<y>`（來源：DEVLOG 2026-10-24）
- [x] 已完成
- 一般項目
"""


def test_counts_only_checkbox_items_so_progress_is_not_inflated():
    doc = todo.parse(SAMPLE)
    out = todo.render(doc)
    # 一般項目不是待辦，不能算進分母
    assert "完成 1 / 2（50%）" in out
    assert "<small>1 / 2</small>" in out


def test_source_suffix_is_split_out_of_item_text():
    item = todo.parse(SAMPLE)["sections"][0]["items"][0]
    assert item == {"done": False, "text": "未完成 `x<y>`", "source": "DEVLOG 2026-10-24", "level": 0}


def test_open_tab_gathers_every_unfinished_item_and_only_those():
    """「未完成」分頁是自動彙整的：漏掉一項，使用者就會以為已經做完。"""
    out = todo.render(todo.parse("## 甲\n### 一\n- [x] 做完的\n- [ ] 還沒一\n  - [ ] 子項\n### 二\n- [x] 也做完\n## 乙\n- [ ] 還沒二\n"))
    first = out.split('<div class="panel p0">')[1].split('<div class="panel p1">')[0]
    assert "未完成（3）" in out and [t in first for t in ("還沒一", "子項", "還沒二")] == [True] * 3
    assert "做完的" not in first and "也做完" not in first
    assert out.count('type="radio"') == 3 and out.count(" checked>") == 1  # 未完成、甲、乙；預設開第一頁
    assert 'class="sub"' in first


def test_markdown_text_cannot_inject_html_or_script_links():
    out = todo.render(todo.parse("## s\n- [ ] <script>alert(1)</script> [x](javascript:alert(1)) `<b>`\n"))
    assert "<script>" not in out
    assert 'href="javascript' not in out
    assert "<code>&lt;b&gt;</code>" in out


def test_page_loads_no_external_resources():
    out = todo.render(todo.parse(SAMPLE))
    assert "default-src 'none'" in out
    assert "<link" not in out and "src=" not in out


def test_unknown_line_inside_section_fails_loudly_instead_of_being_dropped():
    with pytest.raises(ValueError, match="無法辨識"):
        todo.parse("## s\n* 用星號的清單\n")


def test_real_history_converts():
    doc = todo.parse((ROOT / "docs" / "todo-history.md").read_text(encoding="utf-8"))
    assert doc["sections"], "進度紀錄至少要有一個分類"
