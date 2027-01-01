"""核心 schema（SQLite / PostgreSQL 共用）。

只使用兩個後端都支援的型別：不用陣列、不用 JSONB 語法、不用分割資料表。
PG 專屬優化（GIN、text_pattern_ops、分割）日後放在 PG 專用 migration。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    ColumnElement,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    false,
    literal_column,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# SQLite 只有 INTEGER PRIMARY KEY 會自動遞增
PK = BigInteger().with_variant(Integer, "sqlite")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class ScanTarget(Base):
    __tablename__ = "scan_targets"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    root_path: Mapped[str] = mapped_column(Text)
    cron: Mapped[str] = mapped_column(String(100))
    config: Mapped[dict] = mapped_column(JSON)
    case_sensitive: Mapped[bool] = mapped_column(Boolean)  # 生效值：設定 > profile > 掃描實測 > 平台推定
    case_source: Mapped[str | None] = mapped_column(String(10))  # target / profile / detected / platform
    inode_stable: Mapped[bool] = mapped_column(Boolean)
    max_mode: Mapped[str] = mapped_column(String(10))
    min_display: Mapped[str] = mapped_column(String(10))
    auto_approve_organize: Mapped[bool] = mapped_column(Boolean)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# entries.extract_sig 的特殊值：只列清單的掃描（mode=list，D63）看到新增或變更，內容留到之後才讀。
# 和實際的簽章不同，所以之後任何一次增量掃描都會讀它；None 是「沒有擷取結果」（例如開檔失敗），不會主動去讀
CONTENT_PENDING = "pending"


def pending_content(target_id: int) -> ColumnElement[bool]:
    """還沒讀內容的檔案。寫成固定文字而不是參數，資料庫才會使用 ix_entries_pending。"""
    return (Entry.target_id == target_id) & (Entry.extract_sig == literal_column(f"'{CONTENT_PENDING}'"))


class ScanRun(Base):
    __tablename__ = "scan_runs"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("scan_targets.id"))
    trigger: Mapped[str] = mapped_column(String(10))  # cron / manual / executor / agent（trigger_scan）/ catchup（補掃）
    # list：只列清單，不讀檔案內容（D63）；incremental：只重讀大小或 mtime 有變的檔案；full：重讀所有檔案內容（抓出 mtime 沒變的內容變更）
    mode: Mapped[str] = mapped_column(String(12), default="incremental", server_default="incremental")
    scope: Mapped[str | None] = mapped_column(Text)
    # queued / deferred（全量依策略延後）/ running / succeeded / failed / suspicious / skipped
    status: Mapped[str] = mapped_column(String(12))
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scanned: Mapped[int] = mapped_column(Integer, default=0)
    added: Mapped[int] = mapped_column(Integer, default=0)
    modified: Mapped[int] = mapped_column(Integer, default=0)
    meta_changed: Mapped[int] = mapped_column(Integer, default=0)
    deleted: Mapped[int] = mapped_column(Integer, default=0)
    moved: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    vanished: Mapped[int] = mapped_column(Integer, default=0)
    pending_deletions: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str | None] = mapped_column(Text)
    # 掃描開始時偵測的檔案系統（D35）；None = 無法判斷
    fs_type: Mapped[str | None] = mapped_column(String(32))
    fs_network: Mapped[bool | None] = mapped_column(Boolean)
    # 執行這次掃描的行程（格式同 worker_lease.holder）與最後心跳：用來判斷 running 是否已中斷（surveyor/lease.py）
    holder: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_scan_runs_target_status", "target_id", "status"),)


class ScanError(Base):
    __tablename__ = "scan_errors"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("scan_runs.id", ondelete="CASCADE"), index=True)
    rel_path: Mapped[str] = mapped_column(Text)
    # permission / encoding / vanished / io / too_long / extractor / content_changed
    error_type: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Entry(Base):
    __tablename__ = "entries"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("scan_targets.id"))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("entries.id"))
    kind: Mapped[str] = mapped_column(String(8))  # file / dir / symlink / other
    rel_path: Mapped[str] = mapped_column(Text)  # 以 / 分隔、NFC；根目錄為 ""
    name: Mapped[str] = mapped_column(Text)
    name_raw: Mapped[bytes | None] = mapped_column(LargeBinary)  # 原始名稱與 name 不同時才存
    name_encoding_ok: Mapped[bool] = mapped_column(Boolean, default=True)
    ext: Mapped[str] = mapped_column(String(32), default="")
    depth: Mapped[int] = mapped_column(Integer)
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    mtime_ns: Mapped[int] = mapped_column(BigInteger)
    ctime_ns: Mapped[int | None] = mapped_column(BigInteger)
    birthtime_ns: Mapped[int | None] = mapped_column(BigInteger)
    # Windows 檔案 ID 可能超過 signed 64-bit，以字串存
    inode: Mapped[str | None] = mapped_column(String(40))
    device: Mapped[str | None] = mapped_column(String(40))
    uid: Mapped[int | None] = mapped_column(BigInteger)
    gid: Mapped[int | None] = mapped_column(BigInteger)
    owner: Mapped[str | None] = mapped_column(String(255))  # Windows 為 NULL
    mode: Mapped[int | None] = mapped_column(Integer)
    win_attrs: Mapped[int | None] = mapped_column(BigInteger)
    mime: Mapped[str | None] = mapped_column(String(255))
    hash_xx: Mapped[str | None] = mapped_column(String(64))
    hash_sha256: Mapped[str | None] = mapped_column(String(64))
    hash_partial: Mapped[bool] = mapped_column(Boolean, default=False)
    hash_chunk: Mapped[int | None] = mapped_column(BigInteger)  # 部分 hash 每段的位元組數；NULL＝完整 hash，或舊版沒有記下
    is_sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    is_placeholder: Mapped[bool] = mapped_column(Boolean, default=False)
    needs_recheck: Mapped[bool] = mapped_column(Boolean, default=False)
    # 上次擷取時的 extractor 版本 + 選項簽章；與目前不同就重新擷取（新增 plugin、升版、改選項都適用）
    extract_sig: Mapped[str | None] = mapped_column(String(32))
    subtree_size: Mapped[int | None] = mapped_column(BigInteger)
    subtree_files: Mapped[int | None] = mapped_column(BigInteger)
    subtree_dirs: Mapped[int | None] = mapped_column(BigInteger)
    first_seen_run_id: Mapped[int | None] = mapped_column(BigInteger)
    last_changed_run_id: Mapped[int | None] = mapped_column(BigInteger)

    __table_args__ = (
        # 同一個 target 內路徑唯一。PG 的 btree 每列約 2.7 KB，放不下很長的路徑：改以 sha256 確保唯一，
        # 另外用 hash 索引依路徑查詢（migration 0021）
        UniqueConstraint("target_id", "rel_path", name="uq_entries_target_path").ddl_if(dialect="sqlite"),
        Index("uq_entries_target_path_sha", "target_id",
              text(r"sha256(replace(rel_path, '\', '\\')::bytea)"), unique=True).ddl_if(dialect="postgresql"),
        Index("ix_entries_path_hash", "rel_path", postgresql_using="hash").ddl_if(dialect="postgresql"),
        # 找資料夾底下的項目（store/paths.py 的 under）
        Index("ix_entries_path_prefix", "target_id", text('"left"(rel_path, 200) text_pattern_ops')
              ).ddl_if(dialect="postgresql"),
        Index("ix_entries_parent_target", "parent_id", "target_id"),  # parent_id 在前：外鍵檢查也用得到
        Index("ix_entries_hash_size", "hash_xx", "size"),
        Index("ix_entries_target_ext", "target_id", "ext"),
        Index("ix_entries_target_mtime", "target_id", "mtime_ns"),
        # 待讀內容（D63）：查詢與 worker 經常要知道還有沒有，大多數時候是空的
        Index("ix_entries_pending", "target_id", "last_changed_run_id", "id",
              sqlite_where=text("extract_sig = 'pending'"), postgresql_where=text("extract_sig = 'pending'")),
        Index("ix_entries_target_inode", "target_id", "device", "inode"),  # 搬移預配對
    )


class EntryHistory(Base):
    __tablename__ = "entry_history"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    entry_id: Mapped[int] = mapped_column(BigInteger, index=True)  # 不設 FK：檔案可能已刪除
    target_id: Mapped[int] = mapped_column(ForeignKey("scan_targets.id"))
    run_id: Mapped[int | None] = mapped_column(BigInteger)
    plan_id: Mapped[int | None] = mapped_column(BigInteger)
    # added / modified / deleted / moved / meta_changed / quarantined
    change_type: Mapped[str] = mapped_column(String(14))
    kind: Mapped[str] = mapped_column(String(8))
    old_rel_path: Mapped[str | None] = mapped_column(Text)
    new_rel_path: Mapped[str | None] = mapped_column(Text)
    old_size: Mapped[int | None] = mapped_column(BigInteger)
    new_size: Mapped[int | None] = mapped_column(BigInteger)
    old_mtime_ns: Mapped[int | None] = mapped_column(BigInteger)
    new_mtime_ns: Mapped[int | None] = mapped_column(BigInteger)
    old_hash: Mapped[str | None] = mapped_column(String(64))
    new_hash: Mapped[str | None] = mapped_column(String(64))
    move_method: Mapped[str | None] = mapped_column(String(10))
    via_parent_move: Mapped[bool] = mapped_column(Boolean, default=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_history_target_time", "target_id", "changed_at"),)


class Feature(Base):
    """各 extractor 對單一檔案的輸出。extractor_version 升級後會重新擷取。"""

    __tablename__ = "features"

    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True)
    extractor: Mapped[str] = mapped_column(String(40), primary_key=True)
    extractor_version: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    extracted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EntryTag(Base):
    """標籤。source：type（依副檔名 / mime，masked 也可回傳）、path（依路徑，masked 不回傳）、llm（M6b）。"""

    __tablename__ = "entry_tags"

    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True)
    tag: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(8), primary_key=True)

    __table_args__ = (Index("ix_entry_tags_tag", "tag"),)


class EntryText(Base):
    """content extractor 擷取的內文純文字。只供全文索引 / LLM / embedding 使用，任何 API / MCP 都不回傳。"""

    __tablename__ = "entry_text"

    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    chars: Mapped[int] = mapped_column(Integer)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    extracted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApiKey(Base):
    """API key：只存 prefix 與 SHA-256（key 本身為 256-bit 隨機值，不需要慢雜湊）。"""

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    key_prefix: Mapped[str] = mapped_column(String(16), index=True)
    key_hash: Mapped[str] = mapped_column(String(64))
    allowed_targets: Mapped[list | None] = mapped_column(JSON)  # NULL = 全部 target
    scope: Mapped[dict | None] = mapped_column(JSON)  # D39 目錄白名單：{target 名稱: [相對目錄, ...]}；沒列的 target＝整個
    op_mode: Mapped[str] = mapped_column(String(10))  # 權限的預設組合名稱，不是預設組合時為 custom（只供顯示）
    can_rename: Mapped[bool] = mapped_column(Boolean)  # D38：mkdir、move、rename
    remove_level: Mapped[str] = mapped_column(String(10))  # D38：none / safe / permanent
    display_mode: Mapped[str] = mapped_column(String(10))
    can_trigger_scan: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 暫時停用，可重新啟用；撤銷則不可逆
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebUser(Base):
    """網頁介面（M8）的帳號：只能登入唯讀網頁，不能呼叫 REST / MCP。密碼以 scrypt 雜湊。"""

    __tablename__ = "web_users"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    allowed_targets: Mapped[list | None] = mapped_column(JSON)  # NULL = 全部 target
    display_mode: Mapped[str] = mapped_column(String(10))
    # failed_logins 大於 0：這段時間內的失敗次數，locked_until 是這段時間的結束；等於 0：locked_until 是暫停到什麼時候
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebSession(Base):
    """網頁登入 session：cookie 只帶隨機 token，資料庫只存它的 SHA-256。"""

    __tablename__ = "web_sessions"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("web_users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ticket: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # 還沒用的一次性登入連結（D60），不能當 session


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    api_key_id: Mapped[int | None] = mapped_column(BigInteger)
    caller: Mapped[str | None] = mapped_column(String(100))
    interface: Mapped[str] = mapped_column(String(10))  # rest / mcp-stdio / mcp-http / cli / web / app / executor
    tool: Mapped[str] = mapped_column(String(50))
    params: Mapped[dict | None] = mapped_column(JSON)
    result_count: Mapped[int | None] = mapped_column(Integer)
    est_tokens: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))  # ok / unauthorized / forbidden / bad_request / not_found / error
    error: Mapped[str | None] = mapped_column(Text)


class Plan(Base):
    """agent 提交的變更計畫。

    status：suggested（observe，只能匯出腳本）/ pending_approval / approved / rejected /
            executing / succeeded / failed / partially_done / undone
    """

    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("scan_targets.id"))
    api_key_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    caller: Mapped[str | None] = mapped_column(String(100))
    mode_at_submit: Mapped[str] = mapped_column(String(10))  # 權限的預設組合名稱或 custom（只供顯示）
    rename_at_submit: Mapped[bool] = mapped_column(Boolean)  # 提交時的生效權限（D38）；執行時再與 target 上限比較
    remove_at_submit: Mapped[str] = mapped_column(String(10))
    display_at_submit: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(200))
    rationale: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(100))
    exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # Executor 執行中定期更新（中斷判定）
    holder: Mapped[str | None] = mapped_column(Text)  # 正在執行、還原或復原這份 Plan 的行程（格式同 scan_runs.holder）
    notes: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("ix_plans_target_status", "target_id", "status"),)


class PlanOp(Base):
    __tablename__ = "plan_ops"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    op: Mapped[str] = mapped_column(String(8))  # mkdir / move / rename / remove
    entry_id: Mapped[int | None] = mapped_column(BigInteger)  # mkdir 為 NULL
    kind: Mapped[str] = mapped_column(String(8))  # 操作對象的 kind（mkdir 為 dir）
    src_rel_path: Mapped[str | None] = mapped_column(Text)
    src_name_raw: Mapped[bytes | None] = mapped_column(LargeBinary)  # rename 前的原始名稱（同 entries.name_raw），undo 時用
    dst_rel_path: Mapped[str | None] = mapped_column(Text)  # remove 為 NULL（目的地是隔離區）
    rename_template: Mapped[str | None] = mapped_column(String(255))
    expect_size: Mapped[int | None] = mapped_column(BigInteger)
    expect_mtime_ns: Mapped[int | None] = mapped_column(BigInteger)
    expect_hash: Mapped[str | None] = mapped_column(String(64))  # 檔案的 hash；資料夾是內容指紋（store/tree.py）
    # 目的地取代（D25）：被取代的既有檔案與其前置條件；執行時先移入隔離區
    replace_entry_id: Mapped[int | None] = mapped_column(BigInteger)
    # D42：真正刪除（不經隔離區、不可 undo）；只有 remove 可以設定
    permanent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    replace_size: Mapped[int | None] = mapped_column(BigInteger)
    replace_mtime_ns: Mapped[int | None] = mapped_column(BigInteger)
    replace_hash: Mapped[str | None] = mapped_column(String(64))
    # 搬動前記下的參考值（executor/seal.py），復原與 undo 時確認仍是同一個項目；連結在提出與核准時就先記下。只供內部使用
    seal: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    replace_seal: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    # pending / running（正在動檔案，中斷復原依此判斷；executed_at 已有值表示正在 undo）/ done / failed / skipped / undone /
    # cancelled（使用者核准時取消這一步，D64：從來沒有執行，之後的復原、還原與 Plan 狀態都不計入）
    status: Mapped[str] = mapped_column(String(10), default="pending")
    error: Mapped[str | None] = mapped_column(Text)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class QuarantineItem(Base):
    """被 remove 的項目：搬進 <root>/<quarantine_dir>/<plan_id>/<原路徑>，到期也不會自動刪除。"""

    __tablename__ = "quarantine_items"

    id: Mapped[int] = mapped_column(PK, primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("scan_targets.id"), index=True)
    plan_id: Mapped[int] = mapped_column(BigInteger, index=True)
    plan_op_id: Mapped[int] = mapped_column(BigInteger)
    entry_id: Mapped[int | None] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(8))
    original_rel_path: Mapped[str] = mapped_column(Text)
    name_raw: Mapped[bytes | None] = mapped_column(LargeBinary)  # 原始名稱（同 entries.name_raw），還原時用
    quarantine_rel_path: Mapped[str] = mapped_column(Text)  # 相對於 target 根目錄
    size: Mapped[int | None] = mapped_column(BigInteger)  # 資料夾為整棵子樹大小
    removed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hash: Mapped[str | None] = mapped_column(String(64))  # 移入時的內容 hash；purge 前重算比對（資料夾為內容指紋，executor/paths.py；NULL＝沒有紀錄）
    hash_partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    hash_chunk: Mapped[int | None] = mapped_column(BigInteger)  # 同 entries.hash_chunk：之後改了設定也能比對
    reason: Mapped[str] = mapped_column(String(8), default="remove", server_default="remove")  # remove / replace / delete（D42）
    seal: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))  # 移入前的參考值（executor/seal.py）；還原前比對，NULL＝沒有紀錄


class ScanPendingDeletion(Base):
    """被安全閥擋下、等待 runs approve 的刪除候選（只存最上層的被刪項目）。"""

    __tablename__ = "scan_pending_deletions"

    run_id: Mapped[int] = mapped_column(ForeignKey("scan_runs.id", ondelete="CASCADE"), primary_key=True)
    entry_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    rel_path: Mapped[str] = mapped_column(Text)


class WorkerLease(Base):
    """同一個資料庫只能有一個 worker：worker 啟動時取得租約，執行中定期續約；心跳過期才能被接手。"""

    __tablename__ = "worker_lease"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 固定為 1，只有一列
    holder: Mapped[str | None] = mapped_column(String(200))  # 主機名:pid:隨機碼；NULL = 已釋放
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
