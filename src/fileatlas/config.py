"""設定載入：預設值 < YAML < 環境變數（FILEATLAS_*）。

YAML 路徑依序取：load_settings() 參數 → 環境變數 FILEATLAS_CONFIG → 使用者設定目錄下的 fileatlas.yaml。
機密（DB 密碼等）只能放環境變數，例如 FILEATLAS_DATABASE_URL。
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import unicodedata
from datetime import time
from pathlib import Path
from time import time_ns
from typing import Literal, get_args

import yaml
from apscheduler.triggers.cron import CronTrigger
from platformdirs import user_config_dir, user_data_dir
from pydantic import BaseModel, Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)
from yaml import YAMLError

from fileatlas.perms import PRESETS, Perms

APP_NAME = "fileatlas"
QUARANTINE_DIR = ".fileatlasdelete"  # 安全移除的位置（D41）
# M15 以前的預設位置：其中的項目照舊記錄路徑、照舊可還原與 purge，不搬移；掃描時永遠排除
LEGACY_QUARANTINE_DIRS = (".fileatlas-quarantine",)
PORTABLE_MARKER = "portable"  # 打包版（M13）執行檔旁有這個檔案時，設定與資料放在執行檔旁（D34）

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
# 後來新增的內建樣式（見 TargetConfig._with_new_defaults）
_LATER_SENSITIVE = [
    "id_ecdsa*", "id_dsa*", "*.ppk", "*.jks", "*.keystore",
    ".netrc", "_netrc", ".pgpass", ".git-credentials", ".npmrc", ".pypirc", "credentials.json",
    "**/.aws/credentials", "**/.kube/config", "**/.docker/config.json",
]
_FIRST_SENSITIVE, DEFAULT_SENSITIVE = DEFAULT_SENSITIVE, DEFAULT_SENSITIVE + _LATER_SENSITIVE

# 內建排除（D34）：NAS 的回收桶、快照、縮圖，以及作業系統與 Office 產生的暫存檔。
# 快照目錄若沒排除，同一批檔案會被索引好幾次。target 設 builtin_exclude: false 可關閉
BUILTIN_EXCLUDE = [
    # 回收桶
    "#recycle", "@Recycle", ".recycle", "$RECYCLE.BIN", ".Trashes",
    # 快照
    "#snapshot", "@Recently-Snapshot", ".snapshot", ".zfs",
    # NAS 縮圖與中繼資料
    "@eaDir", ".@__thumb", "@SynoResource", "@SynoEAStream",
    # macOS
    "._*", ".AppleDouble", ".DS_Store", ".Spotlight-V100", ".fseventsd", ".TemporaryItems",
    # Windows
    "Thumbs.db", "desktop.ini", "System Volume Information",
    # Office 開檔時的鎖定檔
    "~$*",
    # 開發工具自動產生、可重建的資料夾：檔案極多又不是使用者的內容。build、dist 這類也可能是一般資料夾，不列入
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
    ".tox", ".nox", ".mypy_cache", ".pytest_cache", ".ruff_cache",
]

OpMode = Literal["observe", "organize", "full"]
DisplayMode = Literal["clear", "masked"]
RemoveLevel = Literal["none", "safe", "permanent"]
Profile = Literal["nas", "linux-docker", "macos", "windows-portable"]
# 各 profile 的預設值（D34）；未列出的項目沿用一般預設。target 或頂層設定明確寫出時以設定為準
PROFILE_DEFAULTS: dict[str, dict] = {
    "nas": {"case_sensitive": False, "extract_workers": 2},  # NAS 使用者經 SMB 存取，一律不分大小寫
    "linux-docker": {},
    "macos": {},
    "windows-portable": {},
}


def default_case_sensitive() -> bool:
    """依平台推定檔案系統是否區分大小寫（Windows / macOS 預設不分）。實際值由掃描時實測（D34）。"""
    return not (sys.platform == "win32" or sys.platform == "darwin")


def portable_dir() -> Path | None:
    """攜帶模式：打包後的執行檔旁有 portable 標記檔時，回傳執行檔所在的資料夾。"""
    if not getattr(sys, "frozen", False):
        return None
    d = Path(sys.executable).resolve().parent
    return d if (d / PORTABLE_MARKER).is_file() else None


def data_dir() -> Path:
    """DB、mask_secret 的預設位置：攜帶模式為執行檔旁的 data/，否則為使用者資料目錄。"""
    p = portable_dir()
    return p / "data" if p else Path(user_data_dir(APP_NAME, appauthor=False))


def config_dir() -> Path:
    p = portable_dir()
    return p if p else Path(user_config_dir(APP_NAME, appauthor=False))


def default_profile() -> str | None:
    """未設定 profile 時：攜帶模式 → windows-portable；macOS → macos；其他不套用 profile。"""
    if portable_dir():
        return "windows-portable"
    if sys.platform == "darwin":
        return "macos"
    return None


# 樣式拆成 [..] 字元集合、跳脫（\\x）、其他字元
_PATTERN_TOKEN = re.compile(r"\[[!^]?\]?(?:\\.|[^\]\\])*\]|\\.|.", re.DOTALL)


def clean_pattern(pattern: str, everywhere: bool = True) -> str:
    """把路徑樣式整理成索引路徑的寫法：NFC、以 / 分隔、開頭與結尾沒有斜線；否則樣式永遠比對不到，規則等於沒有設。
    原本就比對得到的樣式不變，重複整理的結果相同。

    - 反斜線在樣式中是跳脫（例如 \\[ 與 \\*）。後面接文字或數字時跳脫沒有意義，一定是 Windows 的路徑：整個樣式都當成分隔。
    - 只有一層名稱的樣式會比對任何一層，所以 /private 整理後和 private 相同。everywhere=False 用在符合了就會
      放寬的規則：去掉斜線後會變成這種樣式的，保留原樣（比對不到）。"""
    tokens = _PATTERN_TOKEN.findall(unicodedata.normalize("NFC", pattern))
    if any(len(t) == 2 and t[0] == "\\" and t[1].isalnum() for t in tokens):
        # 資料夾名稱中的 [ 要維持跳脫，否則會變成字元集合
        path = "".join(t if t[0] != "\\" else "/" + (t if t == "\\[" else t[1:].strip("\\")) for t in tokens)
        tokens = _PATTERN_TOKEN.findall(path)
    whole = "".join(tokens)
    slashes = False
    while tokens and tokens[-1] in ("/", "\\", "\\/"):  # 結尾單獨的 \\ 沒有跳脫任何字元
        slashes |= tokens.pop() != "\\"
    out = "".join(tokens)
    while out.startswith(("/", "./")):
        out = out.removeprefix(".").lstrip("/")
        slashes = True
    return whole if not out or (slashes and not everywhere and "/" not in out) else out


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

    @field_validator("glob")
    @classmethod
    def _clean_glob(cls, v: list[str]) -> list[str]:
        return [clean_pattern(x, everywhere=False) for x in v]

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
    # 讀寫分離（D33）：Executor 只用 exec_root 讀寫（未設定時等於 root）。Docker 部署時 root 為唯讀掛載、
    # exec_root 是同一份資料的可寫掛載；Surveyor 永遠只用 root
    exec_root: Path | None = None
    cron: str = "0 3 * * *"  # 增量掃描
    full_cron: str | None = None  # 全量掃描（重讀所有檔案內容）；None = 不排程
    full_policy: FullScanPolicy = Field(default_factory=FullScanPolicy)
    include: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)
    builtin_exclude: bool = True  # 套用 BUILTIN_EXCLUDE（回收桶、快照、縮圖、暫存檔、開發工具產生的資料夾），再加上 exclude
    # 給定時取代預設清單；要沿用預設再加項目，請把預設值一併列出
    sensitive: list[str] = Field(default_factory=lambda: list(DEFAULT_SENSITIVE))
    max_depth: int | None = Field(default=None, ge=0)  # None = 內建上限（surveyor/runner.py 的 DEFAULT_MAX_DEPTH）
    follow_symlinks: bool = False
    case_sensitive: bool | None = None  # None = 依 profile，否則掃描時實測，尚未實測前依平台推定
    inode_stable: bool = True
    delete_threshold: float = Field(default=0.30, gt=0, le=1)
    # 網路檔案系統（D35）
    network_error_limit: int = Field(default=20, ge=1)  # 網路錯誤連續達此次數就中止 run，不做刪除
    list_timeout_seconds: float = Field(default=120, gt=0)  # 單一目錄列舉多久沒有進展就中止；只在網路檔案系統上生效
    clock_skew_seconds: float = Field(default=0, ge=0)  # 伺服器與本機的時鐘誤差，加進 needs_recheck 的時間窗口
    read_limit_mib_s: float | None = Field(default=None, gt=0)  # 擷取特徵的讀取速度上限；None = 不限
    # 最近 N 分鐘內被修改的項目不能成為 Plan 的操作對象（資料夾看整棵子樹），避免動到別人正在上傳或編輯的檔案；0 = 不檢查
    min_idle_minutes: int = Field(default=0, ge=0)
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
    max_mode: OpMode = "observe"  # 權限上限的預設組合；max_rename／max_remove 可個別覆寫（D38）
    max_rename: bool | None = None
    max_remove: RemoveLevel | None = None
    allow_permanent_remove: bool = False  # 永久移除（D42）的前提；max_remove: permanent 必須同時開啟
    min_display: DisplayMode = "clear"
    auto_approve_organize: bool = False
    quarantine_days: int = Field(default=30, ge=1)  # 隔離區保留天數；到期只提醒，不自動刪除
    # 隔離區位置：相對於根目錄的路徑（必須在同一個共享內，搬移不跨裝置）；Surveyor 不掃描這個資料夾
    quarantine_dir: str = QUARANTINE_DIR
    history_days: int = Field(default=365, ge=0)  # 變更歷史保留天數（D10）；0 = 永久保留
    # 移除門檻（D27）：移除與取代合計的項目數（資料夾以底下的檔案數計）
    max_remove_per_plan: int = Field(default=200, ge=1)  # 超過就拒絕提出
    remove_confirm_files: int = Field(default=20, ge=0)  # 超過就要在核准時輸入確認字串
    remove_confirm_bytes: int = Field(default=1024**3, ge=0)
    enabled: bool = True

    @property
    def effective_case_sensitive(self) -> bool:
        """不經 DB 時的推定值（設定或平台）；實際生效的值在 scan_targets.case_sensitive（含 profile 與實測）。"""
        return default_case_sensitive() if self.case_sensitive is None else self.case_sensitive

    @property
    def max_perms(self) -> Perms:
        """target 的權限上限：max_mode 的預設組合，再以 max_rename／max_remove 覆寫。"""
        base = PRESETS[self.max_mode]
        return Perms(base.rename if self.max_rename is None else self.max_rename,
                     base.remove if self.max_remove is None else self.max_remove)

    @model_validator(mode="after")
    def _permanent_needs_opt_in(self) -> TargetConfig:
        if self.max_remove == "permanent" and not self.allow_permanent_remove:
            raise ValueError("max_remove: permanent 需要同時設定 allow_permanent_remove: true（永久移除無法復原）")
        return self

    @field_validator("include")
    @classmethod
    def _clean_include(cls, v: list[str]) -> list[str]:
        return [clean_pattern(x, everywhere=False) for x in v]

    @field_validator("exclude", "sensitive")
    @classmethod
    def _clean_protective(cls, v: list[str]) -> list[str]:
        return [clean_pattern(x) for x in v]

    @field_validator("sensitive")
    @classmethod
    def _with_new_defaults(cls, v: list[str]) -> list[str]:
        """設定 App 加自訂樣式時，會把當時的內建清單一起寫進 YAML。清單含有原本全部的內建樣式、又沒有任何
        後來新增的，就是沿用內建清單：補上新增的，否則升級後這些 target 不會受到保護。"""
        if set(_FIRST_SENSITIVE) <= set(v) and not set(_LATER_SENSITIVE) & set(v):
            return [*v, *_LATER_SENSITIVE]
        return v

    @field_validator("quarantine_dir")
    @classmethod
    def _relative_dir(cls, v: str) -> str:
        parts = unicodedata.normalize("NFC", v).replace("\\", "/").strip("/").split("/")
        if v.startswith(("/", "\\")) or ":" in v or any(p in ("", ".", "..") for p in parts):
            raise ValueError("quarantine_dir 必須是根目錄底下的相對路徑，不能含 .. 或磁碟代號")
        return "/".join(parts)

    def idle_cutoff_ns(self) -> int | None:
        """mtime 晚於此時間（epoch ns）的項目視為仍在使用（min_idle_minutes，含 clock_skew_seconds）；
        未設定時回傳 None。"""
        if not self.min_idle_minutes:
            return None
        return time_ns() - int((self.min_idle_minutes * 60 + self.clock_skew_seconds) * 1e9)

    @property
    def write_root(self) -> str:
        """Executor 讀寫用的根目錄（D33）。"""
        return str(self.exec_root if self.exec_root is not None else self.root)


def default_database_url() -> str:
    path = data_dir() / "fileatlas.db"
    return f"sqlite:///{path.as_posix()}"


def default_config_path() -> Path:
    return config_dir() / "fileatlas.yaml"


class WebConfig(BaseModel):
    """唯讀網頁介面（M8）的登入設定。帳號只能用 CLI `fileatlas user` 建立。"""

    idle_minutes: int = Field(default=30, ge=1)  # 閒置多久自動登出
    max_session_hours: int = Field(default=12, ge=1)  # 不論是否活動，登入多久後強制重新登入
    max_failed_logins: int = Field(default=5, ge=1)  # 同一個來源在 lockout_minutes 內可以失敗幾次（見 webauth.LoginLimiter）
    lockout_minutes: int = Field(default=15, ge=1)  # 也是帳號暫停多久
    # cookie 是否加 Secure（只走 HTTPS）。auto = 依請求是否為 HTTPS 決定；放在反向代理後面請設 true
    secure_cookie: Literal["auto"] | bool = "auto"
    # 除了 IP、localhost 與這台電腦的名稱以外，還接受哪些 Host 名稱（反向代理的網域、容器與區域網路的名稱）；見 web.HostGuard
    allowed_hosts: list[str] = Field(default_factory=list)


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
    profile: Profile | None = None  # 部署 profile（D34）；None = 依平台推定（default_profile）
    targets: list[TargetConfig] = Field(default_factory=list)
    batch_dirs: int = Field(default=50, ge=1)
    mtime_granularity_s: float = Field(default=2.0, ge=0)
    extract_workers: int = Field(default=4, ge=1)  # 特徵擷取執行緒數；nas profile 預設 2
    extract_batch: int = Field(default=64, ge=1)  # 累積多少個待擷取檔案送一次執行緒池
    # masked 模式的假名密鑰；只從環境變數 FILEATLAS_MASK_SECRET 設定，未設定時自動產生並存於使用者資料目錄
    mask_secret: SecretStr | None = None
    port: int = Field(default=8765, ge=1, le=65535)  # serve、設定 App 與常駐服務使用的埠；--port 可覆寫
    # 開放區域網路的其他電腦連線（D48）：serve 改聽 0.0.0.0，但其他電腦只能用 /mcp；明確指定 --host 時不套用
    lan_access: bool = False
    # 執行計畫前先由使用者核准（D55）；false＝權限內的計畫提出後直接執行，永久移除與 masked 的自訂名稱仍要核准
    ask_before_run: bool = True
    run_mode: Literal["resident", "ephemeral"] = "resident"  # D37；serve --run-mode 可覆寫
    ephemeral_idle_minutes: float = Field(default=5, gt=0)  # 臨時模式的閒置結束時間
    audit_days: int = Field(default=365, ge=0)  # agent 行為紀錄（audit_log）保留天數，worker 每天清除；0 = 永久保留（D40）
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

    @model_validator(mode="after")
    def _apply_profile(self) -> Settings:
        defaults = PROFILE_DEFAULTS.get(self.effective_profile or "", {})
        if "extract_workers" in defaults and "extract_workers" not in self.model_fields_set:
            self.extract_workers = defaults["extract_workers"]
        return self

    @property
    def effective_profile(self) -> str | None:
        return self.profile if self.profile is not None else default_profile()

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


def used_config_path(config_path: Path | str | None = None) -> Path:
    return Path(config_path or os.environ.get("FILEATLAS_CONFIG") or default_config_path())


def load_settings(config_path: Path | str | None = None) -> Settings:
    path = used_config_path(config_path)

    class _Settings(Settings):
        model_config = SettingsConfigDict(**{**Settings.model_config, "yaml_file": path, "yaml_file_encoding": "utf-8"})

    return _Settings()


def unknown_keys(path: Path) -> list[str]:
    """設定檔中不認得的欄位（例如把 database_url 寫成 database）。載入時會略過、改用預設值，所以一定要讓使用者知道；
    只提示而不當成錯誤，舊設定檔留下的欄位才不會讓升級後的服務無法啟動。只回傳欄位名稱，不含設定值。"""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, YAMLError):
        return []  # 讀不到或格式錯誤，由 load_settings 回報
    return _unknown(Settings, data, "")


def _unknown(model: type[BaseModel], data: object, prefix: str) -> list[str]:
    out: list[str] = []
    for key, value in data.items() if isinstance(data, dict) else ():
        name = str(key)
        # 最外層不分大小寫（pydantic-settings），其他要完全相同
        field = model.model_fields.get(name.lower() if model is Settings else name)
        if field is None:
            out.append(prefix + (name if re.fullmatch(r"[\w.-]{1,40}", name) else "?"))  # 寫錯格式時，值可能變成名稱
            continue
        for sub in (field.annotation, *get_args(field.annotation)):
            if isinstance(sub, type) and issubclass(sub, BaseModel):
                if isinstance(value, list):
                    for i, item in enumerate(value, 1):
                        out += _unknown(sub, item, f"{prefix}{name}[{i}].")
                else:
                    out += _unknown(sub, value, f"{prefix}{name}.")
    return out


def config_digest(path: Path) -> str | None:
    """設定檔內容的雜湊，用來判斷有沒有被改過；檔案不存在時為 None。"""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def check_crons(targets: list[TargetConfig]) -> None:
    for t in targets:
        for expr in (t.cron, t.full_cron):
            if expr:
                try:
                    CronTrigger.from_crontab(expr)
                except ValueError as exc:
                    raise ValueError(f"{t.name} 的排程「{expr}」不正確：{exc}") from exc


def load_checked(path: Path) -> Settings:
    """載入並檢查排程；有任何錯誤都引發 ValueError，訊息不含設定值。"""
    try:
        settings = load_settings(path)
        check_crons(settings.targets)
    except (ValidationError, YAMLError) as exc:
        raise ValueError(config_error(exc)) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError("讀不到設定檔，或不是 UTF-8 編碼") from exc
    return settings


def config_error(exc: ValidationError | YAMLError) -> str:
    """一行說明，不含設定值（可能有資料庫密碼）。"""
    if isinstance(exc, ValidationError):
        return "；".join(f"{'.'.join(map(str, e['loc'])) or '設定'}：{e['msg'].removeprefix('Value error, ')}"
                        for e in exc.errors())
    mark = getattr(exc, "problem_mark", None)
    return f"YAML 格式不正確{f'（第 {mark.line + 1} 行）' if mark else ''}"
