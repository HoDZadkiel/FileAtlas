"""建置免安裝版（M13／M14，D36）：PyInstaller onedir → 加上攜帶模式標記與設定範例 → 打包。

需要 build 依賴群組：
    uv sync --no-dev --group build --extra pg --extra app   # app：設定 App 的視窗與系統匣（M15b）
    uv run python src/scripts/build_exe.py --out <輸出資料夾> [--installer]

產出：
    <out>/fileatlas/                       解壓後的樣子（執行檔、_internal/、portable、範例設定、授權文件；
                                           Windows 另有無視窗版 fileatlasw.exe）
    <out>/fileatlas-<版本>-<平台>.zip      Windows
    <out>/fileatlas-<版本>-<平台>.tar.gz   macOS（保留執行權限與符號連結，zip 會弄丟）
    <out>/fileatlas-<版本>-<平台>-setup.exe  加上 --installer 時（M16，D44；只有 Windows，需要 Inno Setup 6.4 以上）
"""

from __future__ import annotations

import argparse
import importlib.metadata
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "deploy" / "pyinstaller" / "fileatlas.spec"
EXTRA_LICENSES = ROOT / "deploy" / "pyinstaller" / "third-party-extra.txt"  # 前端與原生程式庫，手動維護
NATIVE_LICENSES = ROOT / "deploy" / "pyinstaller" / "native-licenses"  # 上面列出的原生程式庫，各一個原文檔
LICENSES_NAME = "THIRD-PARTY-LICENSES.txt"
LICENSE_FILE = re.compile(r"(licen[sc]e|copying|notice)", re.IGNORECASE)
ISS = ROOT / "deploy" / "inno" / "fileatlas.iss"
PORTABLE_MARKER = "portable"  # 與 fileatlas.config.PORTABLE_MARKER 相同


# 執行檔會帶入建置用的 Python，連同它內含的 expat（解析 Office 檔）等程式庫：太舊的話，發行的就是有已知漏洞的版本。
# 新的 3.12.x 出來時更新這裡；release.py 與 build_linux.sh 用同一個值
PYTHON = "3.12.16"


def check_python(current: tuple[int, ...] = sys.version_info[:3]) -> None:
    if current < tuple(map(int, PYTHON.split("."))):
        raise SystemExit(f"打包要用 Python {PYTHON} 以上，目前是 {'.'.join(map(str, current))}："
                         f"先執行 uv self update，再執行 uv python install {PYTHON}")


def private_strings() -> list[str]:
    """不能出現在打包檔裡的本機路徑。容器裡的 /root、/b 這類一層的路徑不含個人資訊，而且會誤判。"""
    paths = [p for p in (Path.home(), ROOT, Path(sys.prefix)) if len(p.parts) > 2]
    return sorted({form for p in paths for form in (str(p), p.as_posix(), str(p).replace("\\", "\\\\"))})


def check_no_private_paths(app: Path, words: list[str]) -> None:
    """打包檔會公開：不能帶有 direct_url.json，或這台電腦的路徑與帳號名稱。壓縮在執行檔裡的 Python 模組也要看。"""
    needles = [w.lower().encode(enc) for w in words for enc in ("utf-8", "utf-16-le")]

    def leaks(data: bytes) -> bool:
        data = data.lower()
        return any(n in data for n in needles)

    bad = [str(f.relative_to(app)) for f in sorted(app.rglob("*")) if f.is_file()
           and (f.name == "direct_url.json" or leaks(f.read_bytes()))]
    exe = next((p for p in (app / "fileatlas.exe", app / "fileatlas") if p.is_file()), None)
    bad += [f"{exe.name}：{name}" for name, data in embedded_modules(exe) if leaks(data)] if exe else []
    if bad:
        raise SystemExit("打包檔含有本機的路徑或帳號名稱：\n" + "\n".join(bad))


def embedded_modules(exe: Path) -> Iterator[tuple[str, bytes]]:
    import marshal

    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(str(exe))
    for name, entry in archive.toc.items():
        if entry[4] == "z":
            pyz = archive.open_embedded_archive(name)
            yield from ((n, marshal.dumps(code)) for n in pyz.toc if (code := pyz.extract(n)) is not None)
        else:
            yield name, archive.extract(name)


def platform_tag() -> str:
    os_name = {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform)
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(
        platform.machine().lower(), platform.machine().lower())
    return f"{os_name}-{arch}"


def version() -> str:
    sys.path.insert(0, str(ROOT / "src"))
    from fileatlas import __version__

    return __version__


def python_license() -> str:
    base = Path(sys.base_prefix)
    candidates = (base / "LICENSE.txt",  # Windows
                  base / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt")
    path = next((p for p in candidates if p.is_file()), None)
    if path is None:
        raise SystemExit(f"找不到 Python 的授權文件：{base}")
    return path.read_text(encoding="utf-8", errors="replace")


def distribution_license(dist: importlib.metadata.Distribution) -> str:
    """一個套件的授權：名稱、版本、授權名稱與原文。沒附原文時列出授權名稱與作者；連名稱都沒有就中止打包。"""
    meta = dist.metadata
    names = [c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    name = meta.get("License-Expression") or "、".join(names) or (meta.get("License") or "").split("\n")[0]
    texts = [Path(dist.locate_file(f)).read_text(encoding="utf-8", errors="replace").strip()
             for f in dist.files or [] if LICENSE_FILE.match(f.name) and f.suffix not in (".py", ".pyc")]
    if not name and not texts:
        raise SystemExit(f"套件 {meta['Name']} 沒有授權資訊，請查明後補上")
    if not texts:
        texts = [f"（套件沒有附授權原文；作者：{meta.get('Author') or meta.get('Author-email') or '未註明'}）"]
    return "\n\n".join([f"#### {meta['Name']} {dist.version}（{name or '見原文'}）", *texts])


def third_party_licenses() -> str:
    """打包環境裡所有套件的授權。包含 PyInstaller（它的啟動程式在打包檔裡）等建置工具，寧可多列。"""
    dists = {d.metadata["Name"].lower(): d for d in importlib.metadata.distributions()}
    dists.pop("fileatlas", None)  # 本專案的授權是另外的 LICENSE
    return "\n\n".join([
        "FileAtlas 打包檔包含的第三方軟體與授權\nFileAtlas 本身的授權見 LICENSE。",
        EXTRA_LICENSES.read_text(encoding="utf-8").strip(),
        "三、Python 與套件\n" + "-" * 72,
        f"#### Python {platform.python_version()}", python_license().strip(),
        *(distribution_license(dists[n]) for n in sorted(dists)),
        "四、原生程式庫授權原文\n" + "-" * 72,
        *(f"#### [{p.stem}]\n\n{p.read_text(encoding='utf-8').strip()}" for p in sorted(NATIVE_LICENSES.glob("*.txt")))]) + "\n"


def build(out: Path) -> Path:
    check_python()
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
    shutil.copy2(ROOT / "LICENSE", app / "LICENSE")
    (app / LICENSES_NAME).write_text(third_party_licenses(), encoding="utf-8")
    check_no_private_paths(app, private_strings())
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


def find_iscc() -> Path | None:
    found = shutil.which("ISCC")
    if found:
        return Path(found)
    bases = (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
             os.environ.get("LOCALAPPDATA", "") + r"\Programs")
    return next((p for b in bases if b and (p := Path(b) / "Inno Setup 6" / "ISCC.exe").is_file()), None)


def numeric_version(v: str) -> str:
    """檔案版本資訊只接受數字：0.2.0rc1 → 0.2.0。"""
    return re.match(r"\d+(\.\d+){0,3}", v)[0]


def build_installer(out: Path, iscc: Path) -> Path:
    """把 build() 產出的資料夾包成安裝程式。"""
    out = out.resolve()
    name = f"fileatlas-{version()}-{platform_tag()}-setup"
    defines = {"AppVersion": version(), "NumericVersion": numeric_version(version()),
               "SourceDir": out / "fileatlas", "OutputDir": out, "OutputName": name}
    subprocess.run([str(iscc), "/Qp", *(f"/D{k}={v}" for k, v in defines.items()), str(ISS)], check=True)
    return out / f"{name}.exe"


def main() -> None:
    sys.stdout.reconfigure(errors="replace")  # CI 的 Windows runner 是 cp1252
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "dist", help="輸出資料夾（預設 <專案>/dist，已在 .gitignore）")
    ap.add_argument("--installer", action="store_true", help="另外產出 Windows 安裝程式（需要 Inno Setup）")
    ap.add_argument("--installer-only", action="store_true", help="沿用 <out>/fileatlas，只重建安裝程式")
    args = ap.parse_args()
    iscc = None
    if args.installer or args.installer_only:
        iscc = find_iscc() if sys.platform == "win32" else None
        if iscc is None:  # 先檢查，不要等 PyInstaller 跑完才失敗
            raise SystemExit("--installer 需要 Windows 與 Inno Setup 6（找不到 ISCC.exe）")
    paths = [] if args.installer_only else [build(args.out)]
    if iscc:
        paths.append(build_installer(args.out, iscc))
    for p in paths:
        print(f"{p}（{p.stat().st_size / 1e6:.1f} MB）")


if __name__ == "__main__":
    main()
