"""發行腳本（src/scripts/release.py）的把關：上傳的必須是驗收過、而且和 main 一致的檔案。"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.fixture
def release(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import release

    return release


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
                   cwd=root, check=True, capture_output=True)


def test_packages_carry_a_patched_python(release):
    """發行的執行檔內含 Python 與 expat；用建置電腦上剛好有的舊版，就會把已知的漏洞一起發行。"""
    import build_exe

    with pytest.raises(SystemExit, match=re.escape(build_exe.PYTHON)):
        build_exe.check_python((3, 12, 11))
    build_exe.check_python(tuple(map(int, build_exe.PYTHON.split("."))))
    assert release.PYTHON == build_exe.PYTHON
    assert "src/scripts/build_exe.py" in (SCRIPTS / "build_linux.sh").read_text(encoding="utf-8")


def test_packages_do_not_reveal_the_build_computer(release, tmp_path, monkeypatch):
    """打包檔是公開的：路徑裡有建置者的帳號名稱。"""
    import build_exe

    monkeypatch.setattr(build_exe, "embedded_modules", lambda _exe: [("mod", br"C:\Users\somebody\x.py")])
    app = tmp_path / "fileatlas"
    app.mkdir()
    (app / "a.dll").write_bytes(b"ok")
    build_exe.check_no_private_paths(app, [r"C:\Users\somebody"])
    (app / "b.dll").write_bytes(r"c:\users\SOMEBODY".encode("utf-16-le"))
    (app / "direct_url.json").write_text("{}")
    (app / "fileatlas.exe").touch()
    with pytest.raises(SystemExit) as exc:
        build_exe.check_no_private_paths(app, [r"C:\Users\somebody"])
    assert all(n in str(exc.value) for n in ("b.dll", "direct_url.json", "mod")) and "a.dll" not in str(exc.value)
    spec = (SCRIPTS.parents[1] / "deploy/pyinstaller/fileatlas.spec").read_text(encoding="utf-8")
    assert "direct_url.json" in spec


@pytest.fixture
def repo(tmp_path):
    """有 origin/main 的 repo，內容已 push。"""
    origin, root = tmp_path / "origin.git", tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    (root / "src" / "fileatlas").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "src/fileatlas/a.py").write_text("1\n")
    (root / "docs/a.md").write_text("1\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "1")
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "-q", "origin", "main")
    return root


def _commit(root: Path, path: str) -> None:
    (root / path).write_text("2\n")
    _git(root, "commit", "-qam", "2")


def test_refuses_content_that_is_not_on_github(release, repo):
    """標籤指向 GitHub 上的 commit：本機多出的內容不能混進發行。"""
    assert release.check_repo(repo) == release.git("rev-parse", "HEAD", root=repo)
    (repo / "docs/a.md").write_text("改到一半\n")
    with pytest.raises(SystemExit, match="還沒 commit"):
        release.check_repo(repo)
    _git(repo, "commit", "-qam", "2")
    with pytest.raises(SystemExit, match="origin/main"):
        release.check_repo(repo)


def test_accepted_packages_stay_valid_until_packaged_code_changes(release, repo):
    """驗收後改文件不用重新驗收；改了程式就不能再上傳舊的打包檔。"""
    built = release.git("rev-parse", "HEAD", root=repo)
    _commit(repo, "docs/a.md")
    release.check_unchanged(built, "HEAD", root=repo)
    _commit(repo, "src/fileatlas/a.py")
    with pytest.raises(SystemExit, match=r"src/fileatlas/a\.py"):
        release.check_unchanged(built, "HEAD", root=repo)


def test_detects_packages_replaced_after_acceptance(release, tmp_path):
    (tmp_path / "a.zip").write_bytes(b"accepted")
    release.write_or_verify_sums(tmp_path, ["a.zip"])
    release.write_or_verify_sums(tmp_path, ["a.zip"])
    (tmp_path / "a.zip").write_bytes(b"replaced")
    with pytest.raises(SystemExit, match="被換過"):
        release.write_or_verify_sums(tmp_path, ["a.zip"])


def test_names_match_what_the_build_scripts_produce(release, monkeypatch):
    """檔名對不上的話，每次都會重新打包，或上傳時找不到檔案。"""
    import build_exe

    names = release.package_names("0.1.0")
    for platform, key, suffix in (("win32", "windows", ".zip"), ("linux", "linux", ".tar.gz")):
        monkeypatch.setattr(sys, "platform", platform)
        monkeypatch.setattr(build_exe.platform, "machine", lambda: "x86_64")
        assert f"fileatlas-0.1.0-{build_exe.platform_tag()}{suffix}" in names[key]


def test_every_packaged_path_exists(release):
    """清單裡的路徑打錯或改名時，git diff 不會報錯，只會漏掉那個檔案的變更。"""
    assert [p for p in release.PACKAGED if not (release.ROOT / p).exists()] == []


def test_interrupted_copy_is_not_reused_as_a_finished_package(release, repo, tmp_path, monkeypatch):
    """複製到一半中斷：下次要重新打包，不能沿用半個檔案並替它寫檢查碼。"""
    out, dist = tmp_path / "out", tmp_path / "dist"
    out.mkdir()
    dist.mkdir()
    names = {"linux": ["a.tar.gz"]}
    (dist / "a.tar.gz").write_bytes(b"complete")
    builds = []
    monkeypatch.setattr(release, "package_names", lambda _: names)
    monkeypatch.setattr(release, "build_linux", lambda *_: builds.append(1) or dist)
    monkeypatch.setattr(release, "git", lambda *a, **_: _git(repo, *a))
    real = release.shutil.copy2

    def interrupted(src, dst):
        Path(dst).write_bytes(b"comp")
        raise KeyboardInterrupt

    monkeypatch.setattr(release.shutil, "copy2", interrupted)
    with pytest.raises(KeyboardInterrupt):
        release.build_missing(out, "0.1.0", "HEAD")
    monkeypatch.setattr(release.shutil, "copy2", real)
    release.build_missing(out, "0.1.0", "HEAD")
    assert len(builds) == 2 and (out / "a.tar.gz").read_bytes() == b"complete"
    assert [p.name for p in out.iterdir()] == ["a.tar.gz"]
