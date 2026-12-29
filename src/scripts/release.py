"""本機一鍵發行：打包 → 冒煙測試 → SHA-256 → GitHub 草稿 Release。在 Windows 執行（Linux 版經 WSL 的 Docker 建置）。

    python src/scripts/release.py <資料夾>            # 檢查、打包並測試，不上傳
    python src/scripts/release.py <資料夾> --upload   # 同上，最後建立草稿 Release

- 資料夾裡已有的打包檔不會重新打包，直接沿用：先執行一次、驗收那些檔案，再加 --upload 上傳同一份
- commit.txt 記錄打包檔出自哪個 commit；之後改過會影響打包內容的檔案時拒絕上傳
- 只建立草稿（只有 repo 協作者看得到）；v<版本> 標籤在 GitHub 上按 Publish 時才會建立
- 需要 git、gh（已登入）、uv、Inno Setup 6，以及裝有 Docker 的 WSL
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

from build_exe import PYTHON

ROOT = Path(__file__).resolve().parents[2]
SUMS, COMMIT = "SHA256SUMS.txt", "commit.txt"
# 改了這些，打包檔的內容就可能不同
PACKAGED = ("src/fileatlas", "migrations", "config", "deploy/pyinstaller", "deploy/inno", "pyproject.toml", "uv.lock",
            "LICENSE", "src/scripts/build_exe.py", "src/scripts/build_linux.sh")


def step(msg: str) -> None:
    print(f"== {msg}", flush=True)


def git(*args: str, root: Path = ROOT) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout.strip()


def package_names(version: str) -> dict[str, list[str]]:
    stem = f"fileatlas-{version}"
    return {"windows": [f"{stem}-windows-x64-setup.exe", f"{stem}-windows-x64.zip"],
            "linux": [f"{stem}-linux-x64.tar.gz"]}


def check_repo(root: Path = ROOT) -> str:
    """發行的內容必須就是 GitHub 上的 main；回傳它的 commit。"""
    git("fetch", "-q", "origin", "main", root=root)
    if git("status", "--porcelain", root=root):
        raise SystemExit("有還沒 commit 的變更")
    head = git("rev-parse", "HEAD", root=root)
    if head != git("rev-parse", "origin/main", root=root):
        raise SystemExit("本機的 HEAD 與 origin/main 不同：先 push 或 pull")
    return head


def check_unchanged(built: str, head: str, root: Path = ROOT) -> None:
    changed = git("diff", "--name-only", built, head, "--", *PACKAGED, root=root)
    if changed:
        raise SystemExit(f"打包檔出自 {built[:7]}，之後又改了會影響內容的檔案，要換新資料夾重新打包並驗收：\n{changed}")


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_or_verify_sums(out: Path, names: list[str]) -> None:
    """第一次寫入檢查碼；之後每次都比對，驗收過的檔案被換掉就會發現。"""
    actual = "".join(f"{sha256(out / n)}  {n}\n" for n in sorted(names))
    path = out / SUMS
    if not path.exists():
        path.write_text(actual, encoding="utf-8", newline="\n")
    elif path.read_text(encoding="utf-8") != actual:
        raise SystemExit(f"打包檔與 {path} 記錄的不同：檔案在產生後被換過或損壞")


def build_windows(src: Path, work: Path) -> Path:
    env_dir, dist = work / "venv", work / "dist"
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(env_dir)}
    subprocess.run(["uv", "sync", "-q", "--locked", "--managed-python", "--python", PYTHON, "--no-dev", "--group", "build",
                    "--extra", "pg", "--extra", "app"], cwd=src, env=env, check=True)
    subprocess.run([str(env_dir / "Scripts" / "python.exe"), "src/scripts/build_exe.py", "--out", str(dist),
                    "--installer"], cwd=src, check=True)
    with zipfile.ZipFile(next(dist.glob("*.zip"))) as z:
        z.extractall(work / "unpacked")
    subprocess.run([sys.executable, "src/scripts/smoke_exe.py", str(work / "unpacked" / "fileatlas")],
                   cwd=src, check=True)
    return dist


def build_linux(src: Path, work: Path) -> Path:
    dist = work / "linux"
    dist.mkdir()
    # 在 WSL 自己的檔案系統建置再複製出來：/mnt/c 上不能改擁有者。build_linux.sh 會自己做冒煙測試
    script = ('set -e; s=$(wslpath -a "$1"); d=$(wslpath -a "$2"); t=$(mktemp -d); trap \'rm -rf "$t"\' EXIT; '
              'bash "$s/src/scripts/build_linux.sh" "$t"; cp "$t"/*.tar.gz "$d"/')
    subprocess.run(["wsl", "-e", "bash", "-lc", script, "release", src.as_posix(), dist.as_posix()], check=True)
    return dist


def build_missing(out: Path, version: str, commit: str) -> None:
    for platform, names in package_names(version).items():
        if all((out / n).is_file() for n in names):
            step(f"{platform}：沿用已有的打包檔")
            continue
        step(f"{platform}：從 {commit[:7]} 打包並做冒煙測試（需要幾分鐘）")
        with tempfile.TemporaryDirectory(prefix="fileatlas-release-", ignore_cleanup_errors=True) as tmp:
            work = Path(tmp)
            archive, src = work / "src.tar", work / "src"
            # 取 commit 裡的內容，不用工作目錄：不會帶進未追蹤的檔案，換行也不受 autocrlf 影響
            git("-c", "core.autocrlf=false", "archive", "--format=tar", "-o", str(archive), commit)
            with tarfile.open(archive) as t:
                t.extractall(src, filter="data")
            dist = (build_windows if platform == "windows" else build_linux)(src, work)
            for n in names:
                part = out / f"{n}.part"  # 複製中斷時不會留下檔名正確、內容不完整的打包檔
                shutil.copy2(dist / n, part)
                os.replace(part, out / n)


def main() -> None:
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path, help="放打包檔的資料夾（不要放在專案裡）")
    ap.add_argument("--upload", action="store_true", help="檢查都通過後，在 GitHub 建立草稿 Release")
    args = ap.parse_args()
    if sys.platform != "win32":
        raise SystemExit("要在 Windows 執行：安裝程式只能在 Windows 建置")
    out = args.out.resolve()
    if out.is_relative_to(ROOT):
        raise SystemExit("資料夾不能放在專案裡")

    step("檢查版本與 repo")
    head = check_repo()
    version = re.search(r'__version__ = "(.+?)"', (ROOT / "src/fileatlas/__init__.py").read_text(encoding="utf-8"))[1]
    tag, notes = f"v{version}", ROOT / "docs" / f"release-notes-{version}.md"
    if not notes.is_file():
        raise SystemExit(f"沒有發行說明：{notes}")
    if git("ls-remote", "--tags", "origin", tag):
        raise SystemExit(f"{tag} 已經發行過：先更新 __version__")
    releases = json.loads(subprocess.run(["gh", "release", "list", "--limit", "100", "--json", "tagName"], cwd=ROOT,
                                         check=True, capture_output=True, text=True, encoding="utf-8").stdout)
    if any(r["tagName"] == tag for r in releases):
        raise SystemExit(f"{tag} 已經有 Release 或草稿：要重做的話，先在 GitHub 刪除那份草稿")

    names = sorted(n for group in package_names(version).values() for n in group)
    out.mkdir(parents=True, exist_ok=True)
    commit_file = out / COMMIT
    if not commit_file.exists():
        if any((out / n).exists() for n in names):
            raise SystemExit(f"{out} 有打包檔但沒有 {COMMIT}，不知道出自哪個 commit")
        commit_file.write_text(head + "\n", encoding="utf-8")
    built = git("rev-parse", "--verify", commit_file.read_text(encoding="utf-8").strip() + "^{commit}")
    check_unchanged(built, head)
    build_missing(out, version, built)
    write_or_verify_sums(out, names)

    step(f"{tag} 準備完成（打包檔出自 {built[:7]}，標籤會指向 {head[:7]}）")
    print((out / SUMS).read_text(encoding="utf-8"), end="")
    if not args.upload:
        step("沒有上傳。驗收這些檔案後，加上 --upload 再執行一次")
        return
    step("建立草稿 Release")
    subprocess.run(["gh", "release", "create", tag, "--draft", "--target", head, "--title", f"FileAtlas {tag}",
                    "--notes-file", str(notes), *(str(out / n) for n in [*names, SUMS])], cwd=ROOT, check=True)
    step("草稿已建立。到 GitHub 的 Releases 確認內容，再按 Publish release")


if __name__ == "__main__":
    main()
