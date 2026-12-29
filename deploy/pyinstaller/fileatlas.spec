# PyInstaller onedir（D36）：由 src/scripts/build_exe.py 呼叫，不要直接執行。
# Windows 上一次 Analysis 產生兩個執行檔，共用 _internal/ 裡的程式庫（macOS 只有 fileatlas）：
#   fileatlas.exe   主控台版：CLI、Claude Desktop 的 `fileatlas.exe mcp`
#   fileatlasw.exe  無視窗版：工作排程器在登入時啟動 serve，不會跳出主控台視窗
import importlib.util
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parents[1]  # noqa: F821 — PyInstaller 提供 SPECPATH

datas = [(str(ROOT / "migrations"), "fileatlas/migrations")]  # alembic 執行時讀 .py 原始檔
datas += collect_data_files("fileatlas", excludes=["**/__pycache__"])  # 網頁靜態檔（ui/static、app/static）
datas += collect_data_files("puremagic")
hiddenimports = collect_submodules("fileatlas") + collect_submodules("uvicorn") + collect_submodules("alembic")
binaries = []
for pkg in ("psycopg", "psycopg_binary", "fastmcp", "mcp"):  # psycopg：選用 PG；fastmcp／mcp 會讀自己的套件資訊
    d, b, h = collect_all(pkg)
    datas, binaries, hiddenimports = datas + d, binaries + b, hiddenimports + h
# 設定 App（M15b）：pywebview（Windows 經 pythonnet 用 WebView2、macOS 用 WKWebView）與 pystray；
# 沒裝 app extra 時略過，`fileatlas app` 改用瀏覽器開啟
for pkg in ("webview", "pystray", "clr_loader", "pythonnet"):
    if importlib.util.find_spec(pkg) is not None:
        d, b, h = collect_all(pkg)
        datas, binaries, hiddenimports = datas + d, binaries + b, hiddenimports + h
for dist in ("fileatlas", "fastmcp", "mcp", "pydantic", "uvicorn", "fastapi"):
    datas += copy_metadata(dist)

a = Analysis(  # noqa: F821
    [str(Path(SPECPATH) / "entry.py")],  # noqa: F821
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest", "playwright", "hypothesis"],
    noarchive=False,
)
# 從本機資料夾安裝時，direct_url.json 記著那個資料夾的完整路徑（含使用者的帳號名稱）；執行時用不到
a.datas = [d for d in a.datas if Path(d[0]).name != "direct_url.json"]
pyz = PYZ(a.pure)  # noqa: F821


# UTF-8 模式：輸出導向檔案或管線時一律 UTF-8。否則英文版 Windows（cp1252）印中文訊息會出錯；
# 直接輸出到主控台時 Python 本來就用 Unicode API，不受影響
OPTIONS = [("X utf8=1", None, "OPTION")]


def _exe(name, console):
    return EXE(  # noqa: F821
        pyz, a.scripts, OPTIONS, exclude_binaries=True, name=name, console=console,
        icon=str(Path(SPECPATH) / "fileatlas.ico") if sys.platform == "win32" else None,  # noqa: F821
        upx=False,  # UPX 壓縮過的執行檔容易被防毒誤判
    )


# 無視窗版只有 Windows 需要（工作排程器啟動時才不會跳出主控台）；macOS 的 launchd 本來就沒有視窗
exes = [_exe("fileatlas", True)] + ([_exe("fileatlasw", False)] if sys.platform == "win32" else [])

coll = COLLECT(  # noqa: F821
    *exes, a.binaries, a.datas,
    name="fileatlas", upx=False,
)
