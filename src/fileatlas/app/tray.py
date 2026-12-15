"""系統匣圖示（M15b，D43）：獨立的小行程，選單點擊以一行文字寫到 stdout（show / quit）。

pywebview 與 pystray 都要在主執行緒執行（macOS 一定要），所以系統匣放在另一個行程，
由 launcher 讀它的 stdout。這個行程不碰資料庫、不開網路埠。
"""

from __future__ import annotations

import sys

SHOW, QUIT = "show", "quit"


def icon_image(size: int = 64):  # noqa: ANN201 — PIL.Image
    """品牌色方塊＋地圖線條（與網頁的 brand-mark 一致；不載入圖檔）。"""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=(79, 70, 229, 255))
    s = size / 24
    pts = [(3, 6), (9, 3), (15, 6), (21, 3), (21, 18), (15, 21), (9, 18), (3, 21), (3, 6)]
    w = max(2, size // 16)
    d.line([(x * s, y * s) for x, y in pts], fill="white", width=w, joint="curve")
    d.line([(9 * s, 3 * s), (9 * s, 18 * s)], fill="white", width=w)
    d.line([(15 * s, 6 * s), (15 * s, 21 * s)], fill="white", width=w)
    return img


def _emit(word: str) -> None:
    sys.stdout.write(word + "\n")
    sys.stdout.flush()


def main() -> None:
    import pystray

    def quit_(icon, _item) -> None:  # noqa: ANN001
        _emit(QUIT)
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("開啟設定", lambda _i, _m: _emit(SHOW), default=True),
        pystray.MenuItem("結束 FileAtlas 設定", quit_),
    )
    pystray.Icon("fileatlas", icon_image(), "FileAtlas 設定", menu).run()
