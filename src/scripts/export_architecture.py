"""把 docs/architecture.drawio 的四頁匯出成四種語言的 docs/images/*.svg。

繁體中文直接用 drawio 的文字；其他語言依頁面與元件 id 套用 docs/architecture.i18n.json。
改了圖或翻譯後執行：python src/scripts/export_architecture.py（需要 draw.io 桌面版）
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs"
PAGES = {"arch": "architecture", "scan": "scan-flow", "query": "query-flow", "plan": "plan-flow"}
LANGUAGES = ["zh-Hant", "en", "ja", "zh-Hans"]
# 圖會跟著系統切換深淺色；背景透明時，深色系統配淺色網頁會看不到連線，所以背景要一起切換
TRANSPARENT = "background: transparent; background-color: transparent;"
BACKGROUND = "background-color: light-dark(#ffffff, #121212);"
# 每段文字附的 PNG 備援圖只給不支援 foreignObject 的程式用；占檔案約 95%，內容還會碰巧像 API key 而擋下推送前檢查
FALLBACK = re.compile(r'<image [^>]*xlink:href="data:image/png;base64,[^>]*/>')


def image_name(page: str, language: str) -> str:
    return f"{PAGES[page]}.svg" if language == "zh-Hant" else f"{PAGES[page]}.{language}.svg"


def localized(page: str, language: str) -> ET.ElementTree:
    """只留指定的頁面，並換成指定語言的文字。"""
    tree = ET.parse(DOCS / "architecture.drawio")
    root = tree.getroot()
    for diagram in root.findall("diagram"):
        if diagram.get("id") != page:
            root.remove(diagram)
    if language != "zh-Hant":
        texts = json.loads((DOCS / "architecture.i18n.json").read_text(encoding="utf-8"))[PAGES[page]]
        for cell in root.iter():
            if cell.get("id") in texts and cell.tag in ("mxCell", "UserObject"):
                text = texts[cell.get("id")][language]
                if cell.tag == "mxCell":
                    cell.set("value", text)
                else:  # 流程圖由 Mermaid 匯入，文字在外層的 UserObject
                    cell.set("label", text)
                    cell.set("mermaidBaseValue", text)
    return tree


def main() -> None:
    drawio = shutil.which("draw.io") or shutil.which("drawio")
    if not drawio:
        sys.exit("找不到 draw.io 桌面版，請先安裝並加入 PATH")
    with tempfile.TemporaryDirectory() as tmp:
        for page in PAGES:
            for language in LANGUAGES:
                name = image_name(page, language)
                source, exported = Path(tmp) / f"{name}.drawio", Path(tmp) / name
                localized(page, language).write(source, encoding="utf-8")
                subprocess.run([drawio, "-x", "-f", "svg", "-o", str(exported), str(source)], check=True, timeout=120)
                svg = exported.read_text(encoding="utf-8")  # draw.io 失敗時也可能回傳 0；沒有檔案就會在這裡出錯
                if svg.count(TRANSPARENT) != 1:
                    sys.exit("draw.io 輸出的背景寫法改變了，請更新 TRANSPARENT")
                target = DOCS / "images" / name
                svg = FALLBACK.sub("", svg.replace(TRANSPARENT, BACKGROUND))
                target.write_text(svg, encoding="utf-8", newline="\n")
                print(f"{name}  {target.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
