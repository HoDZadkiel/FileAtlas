"""打包檔要附上第三方授權（build_exe.py）：散布時多數授權都要求附原文，漏掉不會有任何錯誤訊息。"""

from __future__ import annotations

import importlib.metadata
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def build_exe(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src" / "scripts"))
    import build_exe

    return build_exe


def _dist(tmp_path: Path, metadata: str, license_text: str | None = None) -> importlib.metadata.Distribution:
    info = tmp_path / "demo-1.0.dist-info"
    (info / "licenses").mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: demo\nVersion: 1.0\n{metadata}", encoding="utf-8")
    record = ["demo-1.0.dist-info/METADATA,,"]
    if license_text:
        (info / "licenses" / "LICENSE").write_text(license_text, encoding="utf-8")
        record.append("demo-1.0.dist-info/licenses/LICENSE,,")
    (info / "RECORD").write_text("\n".join(record), encoding="utf-8")
    return importlib.metadata.Distribution.at(info)


def test_includes_the_license_text_not_just_its_name(build_exe, tmp_path):
    out = build_exe.distribution_license(_dist(tmp_path, "License-Expression: MIT\n", "Copyright (c) Someone"))
    assert "demo 1.0（MIT）" in out and "Copyright (c) Someone" in out


def test_package_without_text_is_reported_and_without_any_license_stops_the_build(build_exe, tmp_path):
    named = build_exe.distribution_license(_dist(tmp_path / "a", "License-Expression: MIT\nAuthor: Someone\n"))
    assert "沒有附授權原文" in named and "Someone" in named
    with pytest.raises(SystemExit, match="沒有授權資訊"):
        build_exe.distribution_license(_dist(tmp_path / "b", ""))


def test_every_listed_native_library_has_its_license_text(build_exe):
    """清單寫了「原文見後」，少了檔案時讀者找不到，打包也不會有錯誤。"""
    listed = re.findall(r"^\[([^\]]+)\]", build_exe.EXTRA_LICENSES.read_text(encoding="utf-8"), re.MULTILINE)
    files = {p.stem: p.read_text(encoding="utf-8") for p in build_exe.NATIVE_LICENSES.glob("*.txt")}
    assert sorted(listed) == sorted(files)
    assert all(len(text) > 500 for text in files.values())


def test_every_frontend_dependency_is_listed(build_exe):
    """前端打包成 JS 後看不出用了哪些套件；新增相依時要一起補授權原文。"""
    extra = build_exe.EXTRA_LICENSES.read_text(encoding="utf-8")
    deps = json.loads((ROOT / "src/web/package.json").read_text(encoding="utf-8"))["dependencies"]
    assert set(re.findall(r"^#### (\S+)$", extra, re.MULTILINE)) == set(deps)
    assert extra.count("Permission is hereby granted") == len(deps)
