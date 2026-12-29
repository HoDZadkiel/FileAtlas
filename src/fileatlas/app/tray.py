"""系統匣圖示（M15b，D43）：獨立的小行程，選單點擊以一行文字寫到 stdout（show / web / quit）。

pywebview 與 pystray 都要在主執行緒執行（macOS 一定要），所以系統匣放在另一個行程，
由 launcher 讀它的 stdout。這個行程不碰資料庫、不開網路埠。
"""

from __future__ import annotations

import sys
from pathlib import Path

from fileatlas.i18n import text

SHOW, WEB, QUIT = "show", "web", "quit"


def icon_image():  # noqa: ANN201 — PIL.Image
    """圖檔由 src/scripts/make_icons.py 產生。"""
    from PIL import Image

    return Image.open(Path(__file__).with_name("tray.png"))


def _emit(word: str) -> None:
    sys.stdout.write(word + "\n")
    sys.stdout.flush()


def _open_web() -> None:
    """使用者點的是這個行程，瀏覽器卻由另一個行程開啟：先讓出帶到最前面的權利，網頁才不會開在其他視窗後面。"""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    _emit(WEB)


def main(lang: str) -> None:
    import pystray

    def quit_(icon, _item) -> None:  # noqa: ANN001
        _emit(QUIT)
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(text(lang, "app.tray.open"), lambda _i, _m: _emit(SHOW), default=True),
        pystray.MenuItem(text(lang, "app.tray.web"), lambda _i, _m: _open_web()),
        pystray.MenuItem(text(lang, "app.tray.quit"), quit_),
    )
    pystray.Icon("fileatlas", icon_image(), text(lang, "app.title"), menu).run()
