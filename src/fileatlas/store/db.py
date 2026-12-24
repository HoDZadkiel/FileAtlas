"""DB 連線與 migration。SQLite 與 PostgreSQL 共用同一條 Alembic migration 線。"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, event, inspect
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.platform.fs import is_network_path
from fileatlas.store.search import ensure_search_index


class UnsafeDatabaseLocation(RuntimeError):
    """SQLite 放在網路檔案系統上（D35）：檔案鎖在 SMB / NFS 上不可靠，可能損毀資料庫。"""


def create_db_engine(url: str) -> Engine:
    u = make_url(url)
    if u.get_backend_name() == "sqlite":
        if u.database and u.database != ":memory:":
            if is_network_path(u.database):
                raise UnsafeDatabaseLocation(
                    f"SQLite 資料庫不能放在網路檔案系統上（SMB / NFS 的檔案鎖不可靠）：{u.database}；"
                    "請改放本機磁碟或 Docker volume，或改用 PostgreSQL")
            Path(u.database).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, connect_args={"timeout": 30})

        @event.listens_for(engine, "connect")
        def _sqlite_setup(dbapi_conn, _record):  # noqa: ANN001
            # 內建的 lower() 只轉 ASCII，與程式中的 str.lower() 對不起來（É、Д、全形英文）；索引都不使用 lower()
            dbapi_conn.create_function("lower", 1, lambda v: None if v is None else str(v).lower(), deterministic=True)
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()

        return engine
    return create_engine(url, pool_pre_ping=True)


def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


def _migrations_dir() -> Path:
    # 安裝成 wheel 時位於套件內；開發時位於專案根目錄的 migrations/
    packaged = Path(__file__).resolve().parent.parent / "migrations"
    if packaged.is_dir():
        return packaged
    return Path(__file__).resolve().parents[3] / "migrations"


def alembic_config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(_migrations_dir()))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def upgrade(url: str, revision: str = "head") -> None:
    create_db_engine(url).dispose()  # 確保 SQLite 目錄存在
    command.upgrade(alembic_config(url), revision)
    engine = create_db_engine(url)
    try:
        with engine.begin() as conn:
            if inspect(conn).has_table("entry_text"):  # 0007 之後才有全文索引
                ensure_search_index(conn)
    finally:
        engine.dispose()


def migration_status(engine: Engine, url: str) -> tuple[str | None, str | None]:
    """回傳 (目前版本, 最新版本)。"""
    head = ScriptDirectory.from_config(alembic_config(url)).get_current_head()
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    return current, head
