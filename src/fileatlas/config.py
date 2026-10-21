"""設定載入：預設值 < YAML < 環境變數（FILEATLAS_*）。

YAML 路徑依序取：load_settings() 參數 → 環境變數 FILEATLAS_CONFIG → 使用者設定目錄下的 fileatlas.yaml。
機密（DB 密碼等）只能放環境變數，例如 FILEATLAS_DATABASE_URL。
"""

from __future__ import annotations

import os
import sys
from datetime import time
from pathlib import Path
from typing import Literal

from platformdirs import user_config_dir, user_data_dir
from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

APP_NAME = "fileatlas"
QUARANTINE_DIR = ".fileatlas-quarantine"

DEFAULT_SENSITIVE = [
    ".env*",
    "*.key",
    "*.pem",
    "id_rsa*",
    "id_ed25519*",
    "*.kdbx",
    "*.pfx",
    "*.p12",
]

OpMode = Literal["observe", "organize", "full"]
DisplayMode = Literal["clear", "masked"]


def default_case_sensitive() -> bool:
    """依平台推定檔案系統是否區分大小寫（Windows / macOS 預設不分）。"""
    return not (sys.platform == "win32" or sys.platform == "darwin")


class FullScanPolicy(BaseModel):
    """排程或 agent 觸發的全量掃描何時執行（人工 scan --full 不受限）。"""

    min_interval_hours: float = Field(default=24, ge=0)  # 距上次全量未滿：改做增量；0 = 不限制
    window: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}-\d{2}:\d{2}$")  # worker 當地時間，可跨午夜

    @field_validator("window")
    @classmethod
    def _valid_window(cls, v: str | None) -> str | None:
        if v is not None:
            start, end = (time.fromisoformat(x) for x in v.split("-"))
            if start == end:
                raise ValueError("window 的開始與結束不能相同")
        return v


class FileMatch(BaseModel):
    """依副檔名 / mime / 路徑比對檔案。欄位之間為「且」，同一欄位的多個值為「或」。"""

    ext: list[str] = Field(default_factory=list)  # 不含點，不分大小寫，例如 ["jpg", "png"]
    mime: list[str] = Field(default_factory=list)  # 可用 * 萬用字元，例如 ["image/*"]
    glob: list[str] = Field(default_factory=list)  # rel_path 樣式，語法同 include / exclude

    @field_validator("ext", "mime")
    @classmethod
    def _lower(cls, v: list[str]) -> list[str]:
        return [x.lower().lstrip(".") for x in v]

    @model_validator(mode="after")
    def _has_criterion(self) -> FileMatch:
        if not (self.ext or self.mime or self.glob):
            raise ValueError("規則至少要有 ext、mime 或 glob 其中一項")
        return self


class TagRule(FileMatch):
    """依規則產生標籤。"""

    tag: str = Field(pattern=r"^[\w.+-]{1,64}$")  # 可用中文；不可含空白與 / 等符號

    @property
    def source(self) -> str:
        # 依路徑產生的標籤會洩漏資料夾名稱，masked 模式不回傳
        return "path" if self.glob else "type"


class TargetConfig(BaseModel):
    """單一掃描目標。"""

    name: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    root: Path
    cron: str = "0 3 * * *"  # 增量掃描
    full_cron: str | None = None  # 全量掃描（重讀所有檔案內容）；None = 不排程
    full_policy: FullScanPolicy = Field(default_factory=FullScanPolicy)
    include: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)
    # 給定時取代預設清單；要沿用預設再加項目，請把預設值一併列出
    sensitive: list[str] = Field(default_factory=lambda: list(DEFAULT_SENSITIVE))
    max_depth: int | None = Field(default=None, ge=0)
    follow_symlinks: bool = False
    case_sensitive: bool | None = None  # None = 依平台推定
    inode_stable: bool = True
    delete_threshold: float = Field(default=0.30, gt=0, le=1)
    # 特徵擷取（敏感檔與雲端佔位檔一律不讀內容）
    hash_sha256: bool = False
    partial_hash_threshold_mib: int = Field(default=256, ge=1)  # 超過此大小改算部分 hash
    partial_hash_chunk_mib: int = Field(default=4, ge=1)  # 頭 / 中 / 尾各讀這麼多
    text_snippet: bool = False  # 文字檔前 N 字元摘要（會把內容交給 agent，預設關閉）
    text_snippet_chars: int = Field(default=200, ge=1, le=2000)
    content_index: bool = False  # 擷取內文供全文搜尋（內文只存在索引中，不會回傳給 agent）
    tag_rules: list[TagRule] = Field(default_factory=list)
    # 目的地取代（D25）：只有符合規則的既有檔案可以被取代（舊檔移入隔離區）；預設沒有任何檔案可被取代
    replaceable: list[FileMatch] = Field(default_factory=list)
    replace_identical: bool = False  # 內容 hash 相同的檔案一律可被取代
    max_mode: OpMode = "observe"
    min_display: DisplayMode = "clear"
    auto_approve_organize: bool = False
    quarantine_days: int = Field(default=30, ge=1)  # 隔離區保留天數；到期只提醒，不自動刪除
    history_days: int = Field(default=365, ge=0)  # 變更歷史保留天數（D10）；0 = 永久保留
    # 移除門檻（D27）：移除與取代合計的項目數（資料夾以底下的檔案數計）
    max_remove_per_plan: int = Field(default=200, ge=1)  # 超過就拒絕提出
    remove_confirm_files: int = Field(default=20, ge=0)  # 超過就要在核准時輸入確認字串
    remove_confirm_bytes: int = Field(default=1024**3, ge=0)
    enabled: bool = True

    @property
    def effective_case_sensitive(self) -> bool:
        return default_case_sensitive() if self.case_sensitive is None else self.case_sensitive


def default_database_url() -> str:
    path = Path(user_data_dir(APP_NAME, appauthor=False)) / "fileatlas.db"
    return f"sqlite:///{path.as_posix()}"


def default_config_path() -> Path:
    return Path(user_config_dir(APP_NAME, appauthor=False)) / "fileatlas.yaml"


class WebConfig(BaseModel):
    """唯讀網頁介面（M8）的登入設定。帳號只能用 CLI `fileatlas user` 建立。"""

    idle_minutes: int = Field(default=30, ge=1)  # 閒置多久自動登出
    max_session_hours: int = Field(default=12, ge=1)  # 不論是否活動，登入多久後強制重新登入
    max_failed_logins: int = Field(default=5, ge=1)  # 連續失敗幾次就暫停登入
    lockout_minutes: int = Field(default=15, ge=1)
    # cookie 是否加 Secure（只走 HTTPS）。auto = 依請求是否為 HTTPS 決定；放在反向代理後面請設 true
    secure_cookie: Literal["auto"] | bool = "auto"


class LogConfig(BaseModel):
    """serve / api / mcp 的日誌（寫到 stderr）。"""

    format: Literal["text", "json"] = "text"  # json = 一行一筆 JSON，方便 Loki、ELK 等收集
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("level", mode="before")
    @classmethod
    def _upper(cls, v: object) -> object:
        return v.upper() if isinstance(v, str) else v


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FILEATLAS_",
        env_nested_delimiter="__",
        extra="ignore",
    )

    database_url: str = Field(default_factory=default_database_url)
    targets: list[TargetConfig] = Field(default_factory=list)
    batch_dirs: int = Field(default=50, ge=1)
    mtime_granularity_s: float = Field(default=2.0, ge=0)
    extract_workers: int = Field(default=4, ge=1)  # 特徵擷取執行緒數；NAS 建議調低
    extract_batch: int = Field(default=64, ge=1)  # 累積多少個待擷取檔案送一次執行緒池
    # masked 模式的假名密鑰；只從環境變數 FILEATLAS_MASK_SECRET 設定，未設定時自動產生並存於使用者資料目錄
    mask_secret: SecretStr | None = None
    web: WebConfig = Field(default_factory=WebConfig)
    log: LogConfig = Field(default_factory=LogConfig)

    @field_validator("targets")
    @classmethod
    def _unique_names(cls, v: list[TargetConfig]) -> list[TargetConfig]:
        names = [t.name for t in v]
        dup = {n for n in names if names.count(n) > 1}
        if dup:
            raise ValueError(f"target 名稱重複：{sorted(dup)}")
        return v

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # 排在前面的優先：init > 環境變數 > YAML > 預設值
        return (init_settings, env_settings, YamlConfigSettingsSource(settings_cls))

    def target(self, name: str) -> TargetConfig:
        for t in self.targets:
            if t.name == name:
                return t
        raise KeyError(f"找不到 target：{name}")


def load_settings(config_path: Path | str | None = None) -> Settings:
    path = Path(config_path or os.environ.get("FILEATLAS_CONFIG") or default_config_path())

    class _Settings(Settings):
        model_config = SettingsConfigDict(**{**Settings.model_config, "yaml_file": path, "yaml_file_encoding": "utf-8"})

    return _Settings()
