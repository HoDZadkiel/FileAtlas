"""由 SVG 產生程式、安裝程式與系統匣用的圖示檔；改了圖示才需要執行，產物一起 commit。

    python src/scripts/make_icons.py

來源：src/web/src/assets/icon.svg（128px 以上）與 icon-small.svg（64px 以下：沒有格線、路線與定位點較大、有淺色外框，
在深色工作列上也看得清楚）。用 Playwright 的 Chromium 轉成點陣圖（dev 相依）。
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image
from playwright.sync_api import Browser, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "src" / "web" / "src" / "assets"
SMALL, LARGE = (16, 20, 24, 32, 40, 48, 64), (128, 256)


def render(browser: Browser, name: str, size: int) -> Image.Image:
    page = browser.new_page(viewport={"width": size, "height": size})
    svg = (ASSETS / name).read_text(encoding="utf-8")
    page.set_content(f"<style>*{{margin:0}}svg{{display:block;width:{size}px;height:{size}px}}</style>{svg}")
    png = page.screenshot(omit_background=True)
    page.close()
    return Image.open(io.BytesIO(png)).convert("RGBA")


def on_white(icon: Image.Image, width: int, height: int) -> Image.Image:
    """安裝精靈的圖片：Inno Setup 用不透明的 BMP。"""
    img = Image.new("RGB", (width, height), "white")
    img.paste(icon, ((width - icon.width) // 2, (height - icon.height) // 2), icon)
    return img


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        images = [render(browser, "icon-small.svg", s) for s in SMALL] + [render(browser, "icon.svg", s) for s in LARGE]
        side = render(browser, "icon.svg", 280)
        corner = render(browser, "icon-small.svg", 104)
        tray = render(browser, "icon-small.svg", 64)
        browser.close()
    images[-1].save(ROOT / "deploy" / "pyinstaller" / "fileatlas.ico", sizes=[i.size for i in images], append_images=images[:-1])
    on_white(side, 328, 628).save(ROOT / "deploy" / "inno" / "wizard.bmp")
    on_white(corner, 110, 116).save(ROOT / "deploy" / "inno" / "wizard-small.bmp")
    tray.save(ROOT / "src" / "fileatlas" / "app" / "tray.png")


if __name__ == "__main__":
    main()
