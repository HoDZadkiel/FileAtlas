"""建置免安裝版（M13，D36）：PyInstaller onedir → 加上攜帶模式標記與設定範例 → 打包成 zip。

需要 build 依賴群組：
    uv sync --no-dev --group build --extra pg
    uv run python src/scripts/build_exe.py --out <輸出資料夾>

產出：
    <out>/fileatlas/                       解壓後的樣子（fileatlas.exe、fileatlasw.exe、_internal/、portable、範例設定）
    <out>/fileatlas-<版本>-<平台>.zip
"""

from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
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
    zpath = out / f"fileatlas-{version()}-{platform_tag()}.zip"
    zpath.unlink(missing_ok=True)
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(app.rglob("*")):
            z.write(f, f.relative_to(out).as_posix())
    return zpath


def main() -> None:
    sys.stdout.reconfigure(errors="replace")  # CI 的 Windows runner 是 cp1252
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "dist", help="輸出資料夾（預設 <專案>/dist，已在 .gitignore）")
    zpath = build(ap.parse_args().out)
    print(f"{zpath}（{zpath.stat().st_size / 1e6:.1f} MB）")


if __name__ == "__main__":
    main()
