"""資料庫連線與版本檢查。"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from typer.testing import CliRunner

from fileatlas.cli import app
from fileatlas.config import Settings
from fileatlas.services.factory import DatabaseNotReady, build_sessions
from fileatlas.store.db import CACHE_MIB, WAL_LIMIT


@pytest.fixture
def run(tree, make_atlas, tmp_path, monkeypatch):
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)
    atlas = make_atlas(tree)
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\n", encoding="utf-8")

    def version(value: str) -> None:
        with atlas.engine.begin() as c:
            c.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": value})

    return atlas, version, lambda *args: CliRunner().invoke(app, ["-c", str(cfg), *args])


def test_older_program_says_the_program_is_too_old(run):
    """資料庫已由較新的版本升級過：再執行一次 db migrate 沒有用，要更新的是程式。"""
    atlas, version, cli = run
    version("9999")
    for args in (("plan", "list"), ("db", "migrate")):
        out = cli(*args)
        assert out.exit_code == 2 and "較新" in out.output and "請先執行" not in out.output, out.output
    with pytest.raises(DatabaseNotReady, match="較新"):
        build_sessions(Settings(database_url=atlas.db_url))


def test_older_database_says_to_migrate(run):
    _atlas, version, cli = run
    version("0021")
    out = cli("plan", "list")
    assert out.exit_code == 2 and "0021 落後於" in out.output and "fileatlas db migrate" in out.output


def test_cache_is_large_enough_and_released_after_use(tree, make_atlas):
    """預設的 2 MiB 裝不下大型索引；連線池會留著連線，用完不釋放的話常駐行程一直占用幾百 MB。"""
    atlas = make_atlas(tree)
    if atlas.engine.dialect.name != "sqlite":
        pytest.skip("只有 SQLite 的快取由程式設定")
    ran = []
    with atlas.engine.connect() as c:
        assert c.exec_driver_sql("PRAGMA cache_size").scalar() == -CACHE_MIB * 1024
        c.connection.driver_connection.set_trace_callback(ran.append)
        c.exec_driver_sql("SELECT count(*) FROM entries").all()
    assert ran[-1] == "PRAGMA shrink_memory"


def test_wal_file_shrinks_after_a_busy_period(tree, make_atlas):
    """大量寫入且一直有人在查詢時，WAL 檔會長到幾百 MB；之後要縮回來，不能一直占著磁碟。"""
    atlas = make_atlas(tree)
    if atlas.engine.dialect.name != "sqlite":
        pytest.skip("只有 SQLite 有 WAL 檔")
    wal = Path(f"{make_url(atlas.db_url).database}-wal")
    with atlas.engine.connect() as reader, atlas.engine.connect() as writer:
        writer.execute(text("CREATE TABLE filler (x BLOB)"))
        writer.commit()
        reader.exec_driver_sql("BEGIN")
        reader.execute(text("SELECT count(*) FROM filler")).all()  # 還在讀：WAL 不能重複使用
        for _ in range(WAL_LIMIT // 2**20 + 8):
            writer.execute(text("INSERT INTO filler VALUES (zeroblob(1048576))"))
            writer.commit()
        assert wal.stat().st_size > WAL_LIMIT
        reader.rollback()
        for _ in range(3):  # 之後一般的寫入就會讓它縮小
            writer.execute(text("INSERT INTO filler VALUES (1)"))
            writer.commit()
        assert wal.stat().st_size <= WAL_LIMIT
