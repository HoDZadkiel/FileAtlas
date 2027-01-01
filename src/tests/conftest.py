from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import select

from fileatlas.config import Settings, TargetConfig
from fileatlas.store.db import create_db_engine, session_factory, upgrade
from fileatlas.store.models import Base, Entry, ScanRun
from fileatlas.store.targets import sync_targets
from fileatlas.surveyor.runner import ScanRunner

# 固定在過去的時間，避免被當成「掃描當下才改過」而觸發 needs_recheck
OLD_NS = 1_600_000_000 * 1_000_000_000


def write_file(path: Path, content: str = "x", mtime_ns: int = OLD_NS) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    os.utime(path, ns=(mtime_ns, mtime_ns))
    return path


def link_dir(link: Path, target: Path) -> None:
    """建立指向資料夾的連結：Windows 用 junction（不需要特殊權限），其他平台用 symlink。"""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """一個小型假檔案樹：
    root/
      docs/a.txt (5B)  docs/b.md (3B)  docs/deep/c.txt (1B)
      photos/p1.jpg (4B)  photos/p2.jpg (4B)
      node_modules/pkg/index.js   ← 會被 exclude
      .env                        ← 敏感檔
      readme.txt (2B)
    """
    root = tmp_path / "root"
    write_file(root / "docs" / "a.txt", "hello")
    write_file(root / "docs" / "b.md", "abc")
    write_file(root / "docs" / "deep" / "c.txt", "c")
    write_file(root / "photos" / "p1.jpg", "jpg1")
    write_file(root / "photos" / "p2.jpg", "jpg2")
    write_file(root / "node_modules" / "pkg" / "index.js", "js")
    write_file(root / ".env", "SECRET=1")
    write_file(root / "readme.txt", "hi")
    return root


@pytest.fixture(autouse=True)
def _test_client_host(monkeypatch):
    """TestClient 預設的主機名稱是 testserver：當成這台電腦的名稱。"""
    from fileatlas import web

    real = web.own_names
    monkeypatch.setattr(web, "own_names", lambda: real() | {"testserver"})


def _pg_url() -> str | None:
    return os.environ.get("FILEATLAS_TEST_PG_URL")


@pytest.fixture(params=["sqlite", pytest.param("pg", marks=pytest.mark.pg)])
def db_url(request: pytest.FixtureRequest, tmp_path: Path) -> str:
    if request.param == "sqlite":
        return f"sqlite:///{(tmp_path / 'atlas.db').as_posix()}"
    url = _pg_url()
    if not url:
        pytest.skip("未設定 FILEATLAS_TEST_PG_URL")
    engine = create_db_engine(url)
    with engine.begin() as conn:  # 每個測試從乾淨的 schema 開始
        Base.metadata.drop_all(conn)
        conn.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    engine.dispose()
    return url


class Atlas:
    """測試用的便利包裝：設定 + 已升級的 DB + 掃描器。"""

    def __init__(self, db_url: str, root: Path, **target_kw) -> None:
        self.root = root
        self.target_kw = target_kw
        self.db_url = db_url
        upgrade(db_url)
        self.engine = create_db_engine(db_url)
        self.sf = session_factory(self.engine)
        self.reconfigure(**target_kw)

    def reconfigure(self, **target_kw) -> None:
        self.settings = Settings(
            database_url=self.db_url,
            targets=[TargetConfig(name="t", root=self.root, **{"exclude": ["**/node_modules"], **target_kw})],
        )
        with self.sf() as s:
            sync_targets(s, self.settings)

    def scan(self, full: bool = False) -> ScanRun:
        run_id = ScanRunner(self.sf, self.settings).run("t", full=full)
        with self.sf() as s:
            return s.get(ScanRun, run_id)

    def paths(self) -> set[str]:
        with self.sf() as s:
            return set(s.scalars(select(Entry.rel_path).where(Entry.rel_path != "")))

    def entry(self, rel: str) -> Entry | None:
        with self.sf() as s:
            return s.scalar(select(Entry).where(Entry.rel_path == rel))


@pytest.fixture
def make_atlas(db_url: str) -> Callable[..., Atlas]:
    created: list[Atlas] = []

    def _make(root: Path, **kw) -> Atlas:
        a = Atlas(db_url, root, **kw)
        created.append(a)
        return a

    yield _make
    for a in created:
        a.engine.dispose()


@pytest.fixture
def restore_logging():
    """在測試程序內執行服務指令會換掉 root handler；不還原的話，之後的測試會把日誌寫到已關閉的輸出。"""
    root = logging.getLogger()
    saved = (list(root.handlers), root.level)
    named = {n: (list(logging.getLogger(n).handlers), logging.getLogger(n).propagate, logging.getLogger(n).level)
             for n in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastmcp")}
    yield
    root.handlers[:] = saved[0]
    root.setLevel(saved[1])
    for n, (handlers, propagate, level) in named.items():
        logging.getLogger(n).handlers[:] = handlers
        logging.getLogger(n).propagate = propagate
        logging.getLogger(n).setLevel(level)
