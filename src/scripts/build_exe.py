"""建置免安裝版（M13／M14，D36）：PyInstaller onedir → 加上攜帶模式標記與設定範例 → 打包。

需要 build 依賴群組：
    uv sync --no-dev --group build --extra pg --extra app   # app：設定 App 的視窗與系統匣（M15b）
    uv run python src/scripts/build_exe.py --out <輸出資料夾>

產出：
    <out>/fileatlas/                       解壓後的樣子（執行檔、_internal/、portable、範例設定；
                                           Windows 另有無視窗版 fileatlasw.exe）
    <out>/fileatlas-<版本>-<平台>.zip      Windows
    <out>/fileatlas-<版本>-<平台>.tar.gz   macOS（保留執行權限與符號連結，zip 會弄丟）
"""

from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "deploy" / "pyinstaller" / "fileatlas.spec"
PORTABLE_MARKER = "portable"  # 與 fileatlas.config.PORTABLE_MARKER 相同


def platform_tag() -> str:
    os_name = {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform)
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(
        platform.machine().lower(), platform.machine().lower())
    return f"{os_name}-{arch}"


def version() -> str:
    sys.path.insert(0, str(ROOT / "src"))
    from fileatlas import __version__

    return __version__


def build(out: Path) -> Path:
    out = out.resolve()
    app = out / "fileatlas"
    if app.exists():
        shutil.rmtree(app)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                    "--distpath", str(out), "--workpath", str(out / "build"), str(SPEC)], check=True)
    # 有這個標記檔時，設定檔在執行檔旁、DB 與 mask_secret 在 data/（D34）
    (app / PORTABLE_MARKER).write_text("這個檔案讓 FileAtlas 以攜帶模式執行：設定與資料都放在這個資料夾。\n",
                                       encoding="utf-8")
    shutil.copy2(ROOT / "config" / "fileatlas.example.yaml", app / "fileatlas.example.yaml")
    stem = out / f"fileatlas-{version()}-{platform_tag()}"
    if sys.platform == "win32":
        path = stem.with_name(stem.name + ".zip")
        path.unlink(missing_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for f in sorted(app.rglob("*")):
                z.write(f, f.relative_to(out).as_posix())
    else:
        path = stem.with_name(stem.name + ".tar.gz")
        path.unlink(missing_ok=True)
        with tarfile.open(path, "w:gz", compresslevel=9) as t:
            t.add(app, arcname=app.name)  # 符號連結照原樣存成連結
    return path


def main() -> None:
    sys.stdout.reconfigure(errors="replace")  # CI 的 Windows runner 是 cp1252
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "dist", help="輸出資料夾（預設 <專案>/dist，已在 .gitignore）")
    zpath = build(ap.parse_args().out)
    print(f"{zpath}（{zpath.stat().st_size / 1e6:.1f} MB）")


if __name__ == "__main__":
    main()
