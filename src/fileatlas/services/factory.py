"""由設定組出 session factory 與 AtlasService（REST、MCP、worker、CLI 共用）。"""

from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from fileatlas.config import Settings, default_config_path, default_database_url
from fileatlas.services.atlas import AtlasService
from fileatlas.services.masking import Masker, load_mask_secret
from fileatlas.store.db import create_db_engine, migration_status, restrict_to_owner, session_factory


class DatabaseNotReady(RuntimeError):
    pass


def build_sessions(settings: Settings) -> sessionmaker[Session]:
    if settings.database_url == default_database_url():  # 自訂位置的安裝（例如 Docker 掛載的設定檔）由使用者管理
        restrict_to_owner(default_config_path())
    engine = create_db_engine(settings.database_url)
    current, head = migration_status(engine, settings.database_url)
    if current != head:
        raise DatabaseNotReady(f"資料庫版本 {current or '(未初始化)'} 落後於 {head}，請先執行：fileatlas db migrate")
    return session_factory(engine)


def build_service(settings: Settings, sf: sessionmaker[Session] | None = None) -> AtlasService:
    secret = settings.mask_secret.get_secret_value() if settings.mask_secret else None
    return AtlasService(sf or build_sessions(settings), Masker(load_mask_secret(secret)), settings.web)
