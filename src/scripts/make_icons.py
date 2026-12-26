"""由品牌圖檔產生程式、安裝程式與系統匣用的圖示檔；改了圖示才需要執行，產物一起 commit。

    python src/scripts/make_icons.py

來源：docs/assets/branding/png/transparent/icon-1024.png（128px 以上，裁掉四周留白）與 src/web/src/assets/icon-small.svg
（64px 以下：色塊較少、路線與定位點較大、有淺色外框，在深色工作列上也看得清楚；用 Playwright 的 Chromium 轉成點陣圖，dev 相依）。
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image
from playwright.sync_api import Browser, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "src" / "web" / "src" / "assets"
BRAND = ROOT / "docs" / "assets" / "branding" / "png" / "transparent" / "icon-1024.png"
SMALL, LARGE = (16, 20, 24, 32, 40, 48, 64), (128, 256)


def large(size: int) -> Image.Image:
    icon = Image.open(BRAND).convert("RGBA")
    icon = icon.crop(icon.getchannel("A").getbbox())
    icon.thumbnail((size, size), Image.Resampling.LANCZOS)
    img = Image.new("RGBA", (size, size))
    img.paste(icon, ((size - icon.width) // 2, (size - icon.height) // 2))
    return img


def small(browser: Browser, size: int) -> Image.Image:
    page = browser.new_page(viewport={"width": size, "height": size})
    svg = (ASSETS / "icon-small.svg").read_text(encoding="utf-8")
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
        images = [small(browser, s) for s in SMALL] + [large(s) for s in LARGE]
        corner, tray = small(browser, 104), small(browser, 64)
        browser.close()
    for path in (ROOT / "deploy" / "pyinstaller", ROOT / "src" / "fileatlas" / "app"):  # 執行檔；視窗
        images[-1].save(path / "fileatlas.ico", sizes=[i.size for i in images], append_images=images[:-1])
    on_white(large(280), 328, 628).save(ROOT / "deploy" / "inno" / "wizard.bmp")
    on_white(corner, 110, 116).save(ROOT / "deploy" / "inno" / "wizard-small.bmp")
    tray.save(ROOT / "src" / "fileatlas" / "app" / "tray.png")


if __name__ == "__main__":
    main()
