"""PyInstaller 的進入點：fileatlas.exe（主控台）與 fileatlasw.exe（無視窗，給背景常駐用）共用。"""

import os
import sys

if sys.platform == "linux":
    # PyInstaller 讓 LD_LIBRARY_PATH 指向 _internal/，子行程（瀏覽器、systemctl）會誤用裡面的程式庫；
    # 還原成啟動前的值。本行程的搜尋路徑在啟動時已決定，不受影響
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is None:
        os.environ.pop("LD_LIBRARY_PATH", None)
    else:
        os.environ["LD_LIBRARY_PATH"] = original

from fileatlas.__main__ import main

main()
