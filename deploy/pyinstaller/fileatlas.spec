# PyInstaller onedir（D36）：由 src/scripts/build_exe.py 呼叫，不要直接執行。
# 一次 Analysis 產生兩個執行檔，共用 _internal/ 裡的程式庫：
#   fileatlas.exe   主控台版：CLI、Claude Desktop 的 `fileatlas.exe mcp`
#   fileatlasw.exe  無視窗版：工作排程器在登入時啟動 serve，不會跳出主控台視窗
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parents[1]  # noqa: F821 — PyInstaller 提供 SPECPATH

datas = [(str(ROOT / "migrations"), "fileatlas/migrations")]  # alembic 執行時讀 .py 原始檔
datas += collect_data_files("fileatlas", excludes=["**/__pycache__"])  # 網頁靜態檔（ui/static）
datas += collect_data_files("puremagic")
hiddenimports = collect_submodules("fileatlas") + collect_submodules("uvicorn") + collect_submodules("alembic")
binaries = []
for pkg in ("psycopg", "psycopg_binary", "fastmcp", "mcp"):  # psycopg：選用 PG；fastmcp／mcp 會讀自己的套件資訊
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
pyz = PYZ(a.pure)  # noqa: F821


def _exe(name, console):
    return EXE(  # noqa: F821
        pyz, a.scripts, [], exclude_binaries=True, name=name, console=console,
        upx=False,  # UPX 壓縮過的執行檔容易被防毒誤判
    )


coll = COLLECT(  # noqa: F821
    _exe("fileatlas", True), _exe("fileatlasw", False), a.binaries, a.datas,
    name="fileatlas", upx=False,
)
