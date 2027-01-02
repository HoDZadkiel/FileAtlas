"""fileatlas 指令列：db、targets、scan、runs、history、apikey、user（網頁帳號）、api（REST）、mcp、service（背景常駐）。"""

from __future__ import annotations

import functools
import os
import shutil
import socket
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import click
import typer
from pydantic import ValidationError
from sqlalchemy import func, select
from yaml import YAMLError

from fileatlas import connect
from fileatlas.config import Settings, config_error, load_settings, unknown_keys, used_config_path
from fileatlas.store.db import create_db_engine, newer_database, not_ready, session_factory, upgrade
from fileatlas.executor.export import export_script
from fileatlas.executor.paths import own_paths
from fileatlas.i18n import SOURCE
from fileatlas.platform.user import current_user
from fileatlas.services import plan_admin, webauth
from fileatlas.services.auth import (
    capped_targets,
    create_key,
    edit_key,
    key_perms,
    parse_scope,
    revoke_key,
    rotate_key,
    set_key_disabled,
)
from fileatlas.services.errors import ServiceError
from fileatlas.services.factory import DatabaseNotReady, build_service
from fileatlas.services.shaping import visible as _clean
from fileatlas.services.shaping import cell_width, wrap_cells
from fileatlas.store.history import count_prunable, prune_history
from fileatlas.store.models import (
    ApiKey,
    AuditLog,
    Plan,
    PlanOp,
    ScanError,
    ScanRun,
    ScanTarget,
    WebUser,
    utcnow,
)
from fileatlas.store.search import rebuild_search_index
from fileatlas.store.targets import sync_targets, target_config
from fileatlas.surveyor.runner import ScanRunner
from fileatlas.surveyor.runs import RunStateError, approve_run, pending_paths, reject_run
from fileatlas.surveyor.tags import recompute_rule_tags

if TYPE_CHECKING:
    from starlette.types import ASGIApp

app = typer.Typer(no_args_is_help=True, help="FileAtlas：目錄測繪與索引系統")
db_app = typer.Typer(no_args_is_help=True, help="資料庫管理")
targets_app = typer.Typer(no_args_is_help=True, help="掃描目標")
runs_app = typer.Typer(no_args_is_help=True, help="掃描紀錄")
apikey_app = typer.Typer(no_args_is_help=True, help="API key 管理（只在本機 CLI 執行）")
plan_app = typer.Typer(no_args_is_help=True, help="變更計畫（核准只能在這裡執行）")
app.add_typer(plan_app, name="plan")
quarantine_app = typer.Typer(no_args_is_help=True, help="隔離區（purge 會真正刪除檔案，無法復原）")
app.add_typer(quarantine_app, name="quarantine")
app.add_typer(db_app, name="db")
app.add_typer(targets_app, name="targets")
index_app = typer.Typer(no_args_is_help=True, help="標籤與全文索引")
app.add_typer(index_app, name="index")
app.add_typer(runs_app, name="runs")
history_app = typer.Typer(no_args_is_help=True, help="變更歷史保留（D10）")
app.add_typer(history_app, name="history")
audit_app = typer.Typer(no_args_is_help=True, help="agent 行為紀錄（D40）：每次 REST／MCP 呼叫、CLI 操作與 Executor 的每一步")
app.add_typer(audit_app, name="audit")
app.add_typer(apikey_app, name="apikey")
user_app = typer.Typer(no_args_is_help=True, help="唯讀網頁介面的帳號（只在本機 CLI 管理）")
app.add_typer(user_app, name="user")
service_app = typer.Typer(no_args_is_help=True, help="背景常駐：登入時自動啟動 serve（Windows 工作排程器、macOS launchd、Linux systemd --user）")
app.add_typer(service_app, name="service")


class _Refused(typer.Exit):
    """印出原因後結束；原因也寫入 audit_log，所以不可含使用者輸入的內容。masked 的 Plan 不記原因（可能含真實路徑）。"""

    def __init__(self, reason: str, code: int = 1, plan: Plan | None = None) -> None:
        for line in reason.split("\n"):
            _echo_rows("", _clean(line, prose=True), err=True, fg="red")
        super().__init__(code)
        self.reason = "(masked)" if plan is not None and plan.display_at_submit == "masked" else reason


@dataclass
class _State:
    config: Path | None
    _settings: Settings | None = None
    invalid: bool = False

    @property
    def settings(self) -> Settings:
        if self._settings is None:
            try:
                self._settings = load_settings(self.config)
            except (ValidationError, YAMLError) as exc:
                self.invalid = True
                raise _Refused(f"設定檔有錯誤：{config_error(exc)}", code=2) from exc
            if unknown := unknown_keys(used_config_path(self.config)):
                typer.secho(f"注意：設定檔有不認得的欄位，已略過並使用預設值：{'、'.join(unknown)}", fg="yellow", err=True)
        return self._settings


@app.callback()
def _main(
    ctx: typer.Context,
    config: Annotated[Path | None, typer.Option("--config", "-c", help="YAML 設定檔路徑")] = None,
) -> None:
    ctx.obj = _State(config)


def _audit(action: str):  # noqa: ANN202
    """人工 CLI 操作寫入 audit_log（interface=cli，caller=作業系統使用者），成功、失敗、取消都記（D29）。"""

    def deco(fn):  # noqa: ANN001, ANN202
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            state = kwargs["ctx"].obj
            params = {k: (v if isinstance(v, (int, float, bool, type(None))) else str(v))
                      for k, v in kwargs.items() if k != "ctx"}
            t0, status, error = time.perf_counter(), "ok", None
            try:
                return fn(*args, **kwargs)
            except (click.exceptions.Exit, typer.Exit) as exc:
                if exc.exit_code:
                    status, error = "error", getattr(exc, "reason", None) or f"exit {exc.exit_code}"
                raise
            except (click.exceptions.Abort, typer.Abort):
                status = "cancelled"
                raise
            except Exception as exc:
                status, error = "error", f"{type(exc).__name__}: {exc}"
                raise
            finally:
                if not state.invalid:  # 設定檔有錯就不知道資料庫在哪裡，錯誤已經印出
                    _write_audit(state, action, params, status, error, t0)

        return wrapper

    return deco


def _write_audit(state: _State, action: str, params: dict, status: str, error: str | None, t0: float) -> None:
    try:
        engine = create_db_engine(state.settings.database_url)
        with session_factory(engine)() as s:
            s.add(AuditLog(api_key_id=None, caller=current_user(), interface="cli", tool=action, params=params,
                           duration_ms=int((time.perf_counter() - t0) * 1000), status=status, error=error))
            s.commit()
        engine.dispose()
    except Exception as exc:  # noqa: BLE001 — 稽核失敗不能吞掉原本的結果，但要讓使用者知道
        typer.echo(f"警告：無法寫入 audit_log：{exc}", err=True)


def _sessions(state: _State):
    url = state.settings.database_url
    engine = create_db_engine(url)
    if problem := not_ready(engine, url):
        typer.echo(problem, err=True)
        raise typer.Exit(2)
    return session_factory(engine)


# ---- db ----------------------------------------------------------------


@db_app.command("migrate")
def db_migrate(ctx: typer.Context) -> None:
    """把資料庫升級到最新版本。"""
    url = ctx.obj.settings.database_url
    engine = create_db_engine(url)
    try:
        problem = newer_database(engine, url)
    finally:
        engine.dispose()
    if problem:
        typer.echo(problem, err=True)
        raise typer.Exit(2)
    upgrade(url)
    typer.echo(f"已升級到最新版本：{url.split('@')[-1]}")


# ---- index -------------------------------------------------------------


@index_app.command("rebuild")
def index_rebuild(
    ctx: typer.Context,
    target: Annotated[str | None, typer.Argument(help="只重算這個 target 的標籤；省略 = 全部")] = None,
) -> None:
    """依目前的 tag_rules 重算標籤，並重建全文索引（不會重讀檔案；要重新擷取內文請用 scan --full）。"""
    try:
        cfgs = [ctx.obj.settings.target(target)] if target else [t for t in ctx.obj.settings.targets if t.enabled]
    except KeyError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    with _sessions(ctx.obj)() as s:
        sync_targets(s, ctx.obj.settings)
        for cfg in cfgs:
            t = s.scalar(select(ScanTarget).where(ScanTarget.name == cfg.name))
            n = recompute_rule_tags(s, t.id, cfg)
            typer.echo(f"{cfg.name}：標籤變動 {n} 筆")
        ok = rebuild_search_index(s.connection())
        s.commit()
    typer.echo("全文索引已重建" if ok else "全文索引無法建立（SQLite 不支援 FTS5 trigram 或 PG 無法建立 pg_trgm），搜尋將退回 LIKE")


# ---- history -----------------------------------------------------------


@audit_app.command("list")
def audit_list(
    ctx: typer.Context,
    since: Annotated[str | None, typer.Option(help="起始時間（ISO 8601，例如 2026-12-01 或 2026-12-01T08:00:00Z）")] = None,
    until: Annotated[str | None, typer.Option(help="結束時間（不含）")] = None,
    key: Annotated[str | None, typer.Option(help="API key 名稱（Executor 的紀錄也算在提出 Plan 的 key）")] = None,
    tool: Annotated[str | None, typer.Option(help="tool 或動作名稱的開頭，例如 search、propose_plan、execute")] = None,
    status: Annotated[str | None, typer.Option(help="ok / unauthorized / forbidden / bad_request / not_found / error")] = None,
    interface: Annotated[str | None, typer.Option(help="rest / mcp-stdio / mcp-http / web / cli / app / executor")] = None,
    limit: Annotated[int, typer.Option(min=1, max=10000)] = 100,
    params: Annotated[bool, typer.Option("--params", help="也顯示呼叫參數")] = False,
) -> None:
    """列出 audit_log（新的在前）。欄位：時間、來源、API key、操作者（網頁帳號或作業系統使用者）、動作、結果。"""
    import json

    from fileatlas.services.errors import BadRequest
    from fileatlas.services.shaping import parse_iso
    from fileatlas.store.audit import key_name, list_audit

    try:
        since_dt, until_dt = parse_iso(since, "since"), parse_iso(until, "until")
    except BadRequest as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    with _sessions(ctx.obj)() as s:
        rows = list_audit(s, since_dt, until_dt, key, tool, status, interface, limit)
        for r in rows:
            count = "" if r.result_count is None else f"\t{r.result_count} 筆"
            err = f"\t{_clean(r.error[:200], prose=True)}" if r.error else ""
            key_text = key_name(r)
            who = f"{_clean(key_text or '-')}\t{_clean('-' if key_text else r.caller or '-')}"
            _echo_rows("", f"{r.ts:%Y-%m-%d %H:%M:%S}\t{r.interface}\t{who}\t{_clean(r.tool)}\t{r.status}{count}{err}", tsv=True)
            if params and r.params:
                _echo_rows("    ", _clean(json.dumps(r.params, ensure_ascii=False), prose=True), tsv=True)
    if not rows:
        typer.echo("沒有符合的紀錄")


@history_app.command("prune")
@_audit("history.prune")
def history_prune(
    ctx: typer.Context,
    target: Annotated[str | None, typer.Argument(help="只處理這個 target；省略 = 全部")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="只列出會清除的筆數，不刪除")] = False,
) -> None:
    """立即依 history_days 清除過期的變更歷史（worker 每天也會自動執行）。只動索引，不碰檔案。"""
    try:
        cfgs = [ctx.obj.settings.target(target)] if target else list(ctx.obj.settings.targets)
    except KeyError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    with _sessions(ctx.obj)() as s:
        ids = dict(s.execute(select(ScanTarget.name, ScanTarget.id)).all())
        for cfg in cfgs:
            if cfg.name not in ids:
                typer.echo(f"{cfg.name}：尚未同步進資料庫，略過")
            elif cfg.history_days == 0:
                typer.echo(f"{cfg.name}：history_days = 0，永久保留")
            elif dry_run:
                n = count_prunable(s, ids[cfg.name], cfg.history_days)
                typer.echo(f"{cfg.name}：會清除 {n} 筆超過 {cfg.history_days} 天的變更歷史")
            else:
                n = prune_history(s, ids[cfg.name], cfg.history_days)
                typer.echo(f"{cfg.name}：已清除 {n} 筆超過 {cfg.history_days} 天的變更歷史")


# ---- targets -----------------------------------------------------------


@targets_app.command("sync")
def targets_sync(ctx: typer.Context) -> None:
    """把 YAML 的掃描目標同步進資料庫。"""
    with _sessions(ctx.obj)() as s:
        r = sync_targets(s, ctx.obj.settings)
    typer.echo(f"新增 {r.created or '-'}｜更新 {r.updated or '-'}｜停用 {r.disabled or '-'}")


@targets_app.command("list")
def targets_list(ctx: typer.Context) -> None:
    """列出資料庫中的掃描目標，以及生效的部署相關設定與來源（D33、D34）。"""
    sources = {"target": "設定", "profile": "profile", "detected": "實測", "platform": "平台推定", None: "平台推定"}
    typer.echo(f"profile：{ctx.obj.settings.effective_profile or '（未套用）'}")
    with _sessions(ctx.obj)() as s:
        for t in s.scalars(select(ScanTarget).order_by(ScanTarget.name)):
            flag = "" if t.enabled else "（停用）"
            typer.echo(f"{t.name}{flag}\t{t.root_path}\tcron={t.cron}\tmode≤{target_config(t).max_perms.describe()}\tdisplay≥{t.min_display}")
            cfg = target_config(t)
            case = "區分" if t.case_sensitive else "不分"
            typer.echo(f"  大小寫={case}（{sources.get(t.case_source, t.case_source)}）"
                       f"\texec_root={cfg.exec_root or '（同 root）'}"
                       f"\t內建排除={'開' if cfg.builtin_exclude else '關'}")


# ---- scan --------------------------------------------------------------


@app.command("scan")
def scan(
    ctx: typer.Context,
    target: Annotated[str, typer.Argument(help="target 名稱")],
    full: Annotated[bool, typer.Option("--full", help="全量：重讀所有檔案內容（預設為增量，只重讀有變的檔案）")] = False,
) -> None:
    """立即掃描一個 target（同步執行；會先同步 YAML 中的目標設定）。"""
    sf = _sessions(ctx.obj)
    with sf() as s:
        sync_targets(s, ctx.obj.settings)
    try:
        run_id = ScanRunner(sf, ctx.obj.settings).run(target, trigger="manual", full=full)
    except (KeyError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    with sf() as s:
        _print_run(s.get(ScanRun, run_id))


# ---- runs --------------------------------------------------------------


def _print_run(r: ScanRun) -> None:
    typer.echo(
        f"run {r.id} [{r.status}]{'（全量）' if r.mode == 'full' else ''} 掃描 {r.scanned}｜新增 {r.added}｜修改 {r.modified}｜metadata {r.meta_changed}"
        f"｜刪除 {r.deleted}｜待核准刪除 {r.pending_deletions}｜錯誤 {r.errors}｜途中消失 {r.vanished}"
    )
    if r.notes:
        _echo_rows("  ", _clean(r.notes, prose=True))


@runs_app.command("list")
def runs_list(
    ctx: typer.Context,
    target: Annotated[str | None, typer.Option(help="只列出這個 target")] = None,
    limit: int = 20,
) -> None:
    """列出最近的掃描紀錄。"""
    with _sessions(ctx.obj)() as s:
        q = select(ScanRun, ScanTarget.name).join(ScanTarget).order_by(ScanRun.id.desc()).limit(limit)
        if target:
            q = q.where(ScanTarget.name == target)
        for r, name in s.execute(q):
            typer.echo(f"{name}\t", nl=False)
            _print_run(r)


@runs_app.command("show")
def runs_show(ctx: typer.Context, run_id: int, limit: int = 20) -> None:
    """顯示單次 run 的錯誤與待核准刪除。"""
    with _sessions(ctx.obj)() as s:
        r = s.get(ScanRun, run_id)
        if r is None:
            typer.echo(f"找不到 run {run_id}", err=True)
            raise typer.Exit(1)
        _print_run(r)
        if r.fs_network is not None or r.fs_type:
            net = {True: "網路", False: "本機", None: "無法判斷"}[r.fs_network]
            typer.echo(f"檔案系統：{r.fs_type or '未知'}（{net}）")
        n_err = s.scalar(select(func.count()).select_from(ScanError).where(ScanError.run_id == run_id))
        if n_err:
            typer.echo(f"錯誤（前 {limit} 筆，共 {n_err}）：")
            for e in s.scalars(select(ScanError).where(ScanError.run_id == run_id).limit(limit)):
                _echo_rows(f"  [{e.error_type}] ", f"{_clean(e.rel_path)}：{_clean(e.message, prose=True)}")
        pending = pending_paths(s, run_id)
        if pending:
            typer.echo(f"待核准刪除（最上層 {len(pending)} 項，前 {limit} 項）：")
            for p in pending[:limit]:
                _echo_rows("  ", _clean(p))


@runs_app.command("approve")
@_audit("runs.approve")
def runs_approve(
    ctx: typer.Context, run_id: int, yes: Annotated[bool, typer.Option("--yes", "-y", help="略過確認")] = False
) -> None:
    """核准被安全閥擋下的刪除（只影響索引，不會動到實際檔案）。"""
    if not yes:
        typer.confirm(f"確認 run {run_id} 的刪除候選都是真的被刪除了，要從索引移除？", abort=True)
    with _sessions(ctx.obj)() as s:
        try:
            n = approve_run(s, run_id)
        except RunStateError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo(f"已從索引移除 {n} 筆")


@apikey_app.command("create")
@_audit("apikey.create")
def apikey_create(
    ctx: typer.Context,
    name: Annotated[str, typer.Option(help="識別名稱，會出現在 audit_log")],
    targets: Annotated[str | None, typer.Option(help="可存取的 target，逗號分隔；省略 = 全部")] = None,
    mode: Annotated[str, typer.Option(help="權限的預設組合：observe / organize / full")] = "observe",
    rename: Annotated[bool | None, typer.Option("--rename/--no-rename", help="覆寫：可否 mkdir、move、rename")] = None,
    remove: Annotated[str | None, typer.Option(help="覆寫：none / safe（移入隔離區）/ permanent（真正刪除）")] = None,
    display: Annotated[str, typer.Option(help="clear / masked")] = "clear",
    can_trigger_scan: Annotated[bool, typer.Option("--can-trigger-scan", help="允許觸發掃描")] = False,
    scope: Annotated[str | None, typer.Option(help="目錄白名單：target:相對目錄，逗號分隔（key 只有一個 target 時可省略 target:）；白名單外的項目對這把 key 不存在")] = None,
) -> None:
    """發行 API key。明文只顯示這一次，請立即保存。"""
    target_list = _optional_targets(targets)
    with _sessions(ctx.obj)() as s:
        try:
            scope_map = _optional_scope(scope, target_list)
            row, plaintext = create_key(s, name, target_list, mode, display, can_trigger_scan, rename, remove,
                                        scope_map)
        except ServiceError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        _warn_downgrade(s, row)
    typer.echo(plaintext)


@apikey_app.command("connect")
@_audit("apikey.connect")
def apikey_connect(
    ctx: typer.Context,
    agent: Annotated[str, typer.Argument(help="claude-code（只限 Windows）/ codex")],
    targets: Annotated[str, typer.Option(help="可存取的 target，逗號分隔；必填")],
    name: Annotated[str | None, typer.Option(help="識別名稱；預設與 agent 相同")] = None,
) -> None:
    """建立只能查詢與提建議的 API key，直接寫進 agent 的 MCP 設定；key 不會顯示（D61）。"""
    target_list = _split(targets)
    if not target_list:  # 空的會變成「全部 target」
        raise _Refused("請用 --targets 指定至少一個 target")
    from fileatlas.app.control import Controller, port_free

    name, port = name or agent, ctx.obj.settings.port
    try:
        connect.check(agent)
        version, foreign = Controller(_config_path(ctx.obj), port, sf=_sessions(ctx.obj)).holder()
        # 沒有回應時 holder 可能當成自己的服務還在啟動；也可能是它搶不到埠而一直重新啟動，所以埠上有程式就不建立
        if foreign or version is None and not port_free(port):
            raise connect.ConnectError(f"埠 {port} 正由另一個程式使用，而且無法確認它是你的 FileAtlas，沒有建立 API key；"
                                       "agent 會把 key 送到這個埠。服務剛啟動或正忙時請稍後再試；否則請先停止那個程式，"
                                       "或在設定 App 換一個埠")
        with _sessions(ctx.obj)() as s:
            row, plaintext = create_key(s, name, target_list, "observe", "clear", False)
            try:
                connect.write(agent, f"http://127.0.0.1:{port}/mcp", plaintext)
            except BaseException:  # 沒寫成功的 key 沒有人能用，留著只會佔用名稱
                s.delete(row)
                s.commit()
                raise
    except (connect.ConnectError, ServiceError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"已建立 API key「{name}」（observe，範圍：{', '.join(target_list)}）並寫入 {agent} 的 MCP 設定。"
               "請重新開啟 agent。")


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _optional_targets(value: str | None) -> list[str] | None:
    """省略 = 全部 target（None）；有寫但沒有內容（例如腳本的變數沒有值）就拒絕，不能當成全部。"""
    if value is None:
        return None
    names = _split(value)
    if not names:
        raise _Refused("--targets 沒有內容；要開放全部 target 時請省略 --targets")
    return names


def _optional_scope(value: str | None, targets: list[str] | None) -> dict[str, list[str]] | None:
    """省略 = 不限制；有寫但沒有指定資料夾（例如腳本的變數沒有值）就拒絕，不能當成整個 target。"""
    if value is None:
        return None
    scope = parse_scope(_split(value), targets)
    if not scope or any("" in paths for paths in scope.values()):
        raise _Refused("--scope 沒有指定資料夾；要開放整個 target 時請不要把它列在 --scope")
    return scope


def _scope_text(row: ApiKey) -> str:
    if not row.scope:
        return ""
    return "｜白名單 " + "; ".join(f"{t}: {', '.join(_clean(p or '/') for p in paths)}" for t, paths in sorted(row.scope.items()))


def _warn_downgrade(s, row: ApiKey) -> None:  # noqa: ANN001
    """target 上限較嚴格時，key 在該處的權限或顯示會被降級：提醒使用者。"""
    for t, actual, display in capped_targets(s, row):
        typer.echo(f"注意：target {t.name} 的上限為 {target_config(t).max_perms.describe()} / display≥{t.min_display}，"
                   f"這把 key 在該處會被降級，實際為 {actual.describe()} display={display}", err=True)


@apikey_app.command("edit")
@_audit("apikey.edit")
def apikey_edit(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="key 名稱")],
    mode: Annotated[str | None, typer.Option(help="改成預設組合：observe / organize / full")] = None,
    rename: Annotated[bool | None, typer.Option("--rename/--no-rename", help="可否 mkdir、move、rename")] = None,
    remove: Annotated[str | None, typer.Option(help="none / safe / permanent")] = None,
    display: Annotated[str | None, typer.Option(help="clear / masked")] = None,
    scope: Annotated[str | None, typer.Option(help="以新的目錄白名單取代整份（格式同 create --scope）")] = None,
    clear_scope: Annotated[bool, typer.Option("--clear-scope", help="取消目錄白名單（恢復整個 target）")] = False,
) -> None:
    """修改 API key 的權限（key 明文不變）。未指定的項目維持原值。"""
    with _sessions(ctx.obj)() as s:
        try:
            existing = s.scalar(select(ApiKey).where(ApiKey.name == name))
            scope_map = _optional_scope(scope, existing.allowed_targets if existing else None)
            row = edit_key(s, name, mode, rename, remove, display, scope_map, clear_scope)
        except ServiceError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        _echo_rows("", f"{_clean(row.name)}：{key_perms(row).describe()} display={row.display_mode}{_scope_text(row)}")
        _warn_downgrade(s, row)


@apikey_app.command("list")
def apikey_list(ctx: typer.Context) -> None:
    """列出 API key（不含明文）。"""
    with _sessions(ctx.obj)() as s:
        for k in s.scalars(select(ApiKey).order_by(ApiKey.name)):
            state = "已撤銷" if k.revoked_at else "已停用" if k.disabled_at else "有效"
            targets = ",".join(k.allowed_targets) if k.allowed_targets else "全部"
            scan = "｜可觸發掃描" if k.can_trigger_scan else ""
            _echo_rows("", f"{_clean(k.name)}\t{k.key_prefix}…\t{state}\ttargets={targets}\t{key_perms(k).describe()}/{k.display_mode}{scan}{_scope_text(k)}", tsv=True)
            if not k.revoked_at:
                _warn_downgrade(s, k)


@apikey_app.command("revoke")
@_audit("apikey.revoke")
def apikey_revoke(ctx: typer.Context, name: str) -> None:
    """撤銷 API key（立即生效）。"""
    with _sessions(ctx.obj)() as s:
        if not revoke_key(s, name):
            typer.echo(f"找不到有效的 key：{name}", err=True)
            raise typer.Exit(1)
    typer.echo(f"已撤銷 {name}")


@apikey_app.command("rotate")
@_audit("apikey.rotate")
def apikey_rotate(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="key 名稱")],
    yes: Annotated[bool, typer.Option("--yes", help="不詢問，直接執行")] = False,
) -> None:
    """重新產生 API key：設定不變，舊的明文立即失效。新的明文只顯示這一次。"""
    if not yes:
        typer.confirm(f"重新產生 {name}？舊的 key 會立即失效，要更新 agent 的設定", abort=True, err=True)
    with _sessions(ctx.obj)() as s:
        try:
            _, plaintext = rotate_key(s, name)
        except ServiceError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo(plaintext)


def _switch_key(ctx: typer.Context, name: str, disabled: bool) -> None:
    with _sessions(ctx.obj)() as s:
        try:
            set_key_disabled(s, name, disabled)
        except ServiceError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo(f"已{'停用' if disabled else '啟用'} {name}")


@apikey_app.command("disable")
@_audit("apikey.disable")
def apikey_disable(ctx: typer.Context, name: str) -> None:
    """暫時停用 API key（立即生效，可用 enable 恢復）。已核准的 Plan 照常執行。"""
    _switch_key(ctx, name, True)


@apikey_app.command("enable")
@_audit("apikey.enable")
def apikey_enable(ctx: typer.Context, name: str) -> None:
    """重新啟用停用中的 API key；原本的明文與設定可繼續使用。"""
    _switch_key(ctx, name, False)


# ---- user（網頁帳號，D30）------------------------------------------------


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    return typer.prompt("密碼", hide_input=True, confirmation_prompt="再輸入一次")


@user_app.command("add")
@_audit("user.add")
def user_add(
    ctx: typer.Context,
    name: str,
    targets: Annotated[str | None, typer.Option(help="可瀏覽的 target，逗號分隔；省略 = 全部")] = None,
    display: Annotated[str, typer.Option(help="clear / masked")] = "clear",
    password_stdin: Annotated[bool, typer.Option("--password-stdin", help="從標準輸入讀密碼（給腳本用）")] = False,
) -> None:
    """建立網頁帳號。網頁只能唯讀瀏覽，不能提出、核准或還原 Plan。"""
    target_list = _optional_targets(targets)
    password = _read_password(password_stdin)
    with _sessions(ctx.obj)() as s:
        try:
            webauth.create_user(s, name, password, target_list, display)
        except ServiceError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo(f"已建立帳號 {name}")


@user_app.command("list")
def user_list(ctx: typer.Context) -> None:
    """列出網頁帳號。"""
    with _sessions(ctx.obj)() as s:
        for u in s.scalars(select(WebUser).order_by(WebUser.name)):
            if u.disabled_at:
                state = "已停用"
            elif webauth.is_locked(u):
                state = "暫停登入中"
            else:
                state = "有效"
            targets = ",".join(u.allowed_targets) if u.allowed_targets else "全部"
            last = u.last_login_at.isoformat(timespec="seconds") if u.last_login_at else "-"
            typer.echo(f"{u.name}\t{state}\ttargets={targets}\t{u.display_mode}\t上次登入 {last}")


@user_app.command("passwd")
@_audit("user.passwd")
def user_passwd(
    ctx: typer.Context,
    name: str,
    password_stdin: Annotated[bool, typer.Option("--password-stdin", help="從標準輸入讀密碼（給腳本用）")] = False,
) -> None:
    """重設密碼（同時登出這個帳號所有的 session、解除暫停）。"""
    password = _read_password(password_stdin)
    with _sessions(ctx.obj)() as s:
        try:
            webauth.set_password(s, name, password)
        except ServiceError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo(f"已重設 {name} 的密碼")


def _user_state(ctx: typer.Context, name: str, fn, done: str) -> None:  # noqa: ANN001
    with _sessions(ctx.obj)() as s:
        try:
            fn(s, name)
        except ServiceError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo(done)


@user_app.command("disable")
@_audit("user.disable")
def user_disable(ctx: typer.Context, name: str) -> None:
    """停用帳號並立即登出。"""
    _user_state(ctx, name, lambda s, n: webauth.set_disabled(s, n, True), f"已停用 {name}")


@user_app.command("enable")
@_audit("user.enable")
def user_enable(ctx: typer.Context, name: str) -> None:
    """重新啟用帳號。"""
    _user_state(ctx, name, lambda s, n: webauth.set_disabled(s, n, False), f"已啟用 {name}")


@user_app.command("unlock")
@_audit("user.unlock")
def user_unlock(ctx: typer.Context, name: str) -> None:
    """解除登入失敗造成的暫停。"""
    _user_state(ctx, name, webauth.unlock, f"已解除 {name} 的暫停")


# ---- plan --------------------------------------------------------------


@plan_app.command("list")
def plan_list(
    ctx: typer.Context,
    target: Annotated[str | None, typer.Option(help="只列出這個 target")] = None,
    status: Annotated[str | None, typer.Option(help="例如 pending_approval / suggested")] = None,
    limit: int = 20,
) -> None:
    """列出變更計畫。"""
    with _sessions(ctx.obj)() as s:
        q = select(Plan, ScanTarget.name).join(ScanTarget).order_by(Plan.id.desc()).limit(limit)
        if target:
            q = q.where(ScanTarget.name == target)
        if status:
            q = q.where(Plan.status == status)
        for p, name in s.execute(q):
            n = s.scalar(select(func.count()).select_from(PlanOp).where(PlanOp.plan_id == p.id))
            _echo_rows(f"plan {p.id} ", f"[{p.status}] {name}｜{n} 個操作｜{_clean(p.caller or '-')}｜{_clean(p.title, prose=True)}")


@plan_app.command("show")
def plan_show(ctx: typer.Context, plan_id: int) -> None:
    """以真實路徑顯示 Plan，並與目前索引比對是否仍適用。"""
    with _sessions(ctx.obj)() as s:
        try:
            plan, target, ops = plan_admin.get_plan(s, plan_id)
        except plan_admin.PlanStateError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        _echo_plan(plan, target, ops)
        if plan.status not in OPEN_STATUSES:
            return
        _echo_impact(s, ops)
        problems = plan_admin.check_preconditions(s, target, ops)
        if problems:
            typer.secho("與目前索引的差異：", fg="red", bold=True)
            for p in problems:
                _echo_rows("  ! ", _clean(p))
        else:
            typer.secho("與目前索引一致", fg="green")


# 核准畫面（plan show／approve、quarantine purge）：紅＝永久刪除、黃底黑字＝移入隔離區（黃字在淺色終端機
# 看不清楚），並一律有文字說明，沒有顏色（NO_COLOR、輸出到檔案）時也看得懂。只用 cp950 有的字元，舊的 Windows 主控台才印得出來。
PLAN_STATUS = {
    "suggested": "建議，僅匯出", "pending_approval": "待核准", "approved": "已核准", "rejected": "已拒絕",
    "executing": "執行中", "succeeded": "已執行", "failed": "失敗", "partially_done": "部分完成", "undone": "已還原",
}
OPEN_STATUSES = ("suggested", "pending_approval", "approved")


def _echo_rows(head: str, text: str, mark: str = "  │ ", err: bool = False, tsv: bool = False, **style) -> None:  # noqa: ANN003
    """印出 head 與含有 agent 文字或檔名的 text；依終端機寬度折行，接續的每一行都以「│」開頭。
    讓終端機自己折行的話，下一行從最左邊開始，可以排成 FileAtlas 自己的訊息或假的操作清單。
    tsv：以定位字元分欄、可能交給其他程式處理的清單。它與錯誤訊息（可能寫進服務紀錄）導向檔案或管線時
    維持一筆一行，除非以 COLUMNS 指定寬度。"""
    if (tsv or err) and not (sys.stderr if err else sys.stdout).isatty() and "COLUMNS" not in os.environ:
        typer.echo(head + typer.style(text, **style), err=err)
        return
    columns = max(shutil.get_terminal_size().columns - 1, 20)
    first, *rest = wrap_cells(text, columns - cell_width(mark), first=columns - cell_width(head), edge=columns)
    typer.echo(head + typer.style(first, **style), err=err)
    for row in rest:
        typer.echo(mark + typer.style(row, **style), err=err)


def _echo_plan(plan: Plan, target: ScanTarget, ops: list[PlanOp], limit: int | None = None) -> None:
    """標題列、Plan 資訊與操作清單。limit：最多列幾個操作。"""
    typer.echo()
    if plan.status in OPEN_STATUSES:
        if any(o.permanent for o in ops):
            typer.secho("【永久刪除｜無法復原】", fg="white", bg="red", bold=True)
        elif any(o.op == "remove" or o.replace_entry_id for o in ops):
            typer.secho("【移入隔離區｜可以還原】", fg="black", bg="yellow", bold=True)
    _echo_rows("", f"Plan {plan.id}　{_clean(plan.title, prose=True)}", bold=True)
    typer.echo(f"  狀態　{PLAN_STATUS.get(plan.status, plan.status)}（{plan.status}）")
    typer.echo(f"  位置　{target.name}｜{_clean(target.root_path)}")
    _echo_rows("  提出　", f"{_clean(plan.caller or '-')}（{plan.mode_at_submit}）")
    if plan.rationale:
        typer.echo("  AI 的說明")
        for line in plan.rationale.replace("\r\n", "\n").strip().split("\n"):  # 每行都有「│」：不能偽裝成 FileAtlas 的訊息
            _echo_rows("  │ ", _clean(line, prose=True))
    _echo_plan_notes(plan)
    typer.echo()
    typer.secho(f"操作（{len(ops)} 個）", bold=True)
    for o in ops[:limit]:
        tpl = f"（樣板 {_clean(o.rename_template)}）" if o.rename_template else ""
        state = "" if o.status == "pending" and plan.status in OPEN_STATUSES else f"[{o.status}] "
        error = f"｜{_clean(o.error, prose=True)}" if o.error else ""
        _echo_rows(f"  #{o.seq} {state}", _describe_op(o) + tpl + error,
                   fg="red" if o.permanent or o.error else None)
    if limit is not None and len(ops) > limit:
        typer.echo(f"  …還有 {len(ops) - limit} 個，完整清單：fileatlas plan show {plan.id}")
    typer.echo()


def _echo_plan_notes(plan: Plan) -> None:
    """Plan 層級的說明：沒有執行的原因、拒絕理由、中斷與還原的紀錄。"""
    if plan.notes:
        _echo_rows("說明：", _clean(plan.notes.lstrip("｜"), prose=True))


def _echo_impact(s, ops: list[PlanOp]) -> None:  # noqa: ANN001
    """會移走或刪除哪些檔案。放在操作清單之後、輸入確認之前，清單再長也看得到。"""
    _echo_links(s, ops)
    summary = plan_admin.removal_summary(s, ops)
    if summary.files:
        typer.secho(f"會移入隔離區 {summary.files} 個檔案，共 {_size(summary.bytes)}", fg="black", bg="yellow",
                    bold=True)
        typer.echo("  不會直接刪除，執行後可以用 plan undo 還原。")
        _echo_files(plan_admin.removal_files(s, ops), summary.files)
    if any(o.permanent for o in ops):
        summary = plan_admin.permanent_summary(s, ops)
        typer.secho(f"會永久刪除 {summary.files} 個檔案，共 {_size(summary.bytes)}", fg="red", bold=True)
        typer.secho("  不經過隔離區，刪除後無法復原，也不能 undo。", fg="red")
        _echo_files(plan_admin.removal_files(s, ops, permanent=True), summary.files)
    unindexed, complete = plan_admin.unindexed_files(s, s.get(ScanTarget, s.get(Plan, ops[0].plan_id).target_id), ops)
    if unindexed or not complete:
        amount = f"{unindexed} 個" if complete else f"至少 {unindexed} 個（沒有數完）"
        typer.secho(f"資料夾內另有 {amount}檔案不在索引中（被排除、讀不到或掃描後才出現），上面的數量沒有計入，"
                    "會跟著資料夾一起移走", fg="yellow", bold=True)


def _echo_links(s, ops: list[PlanOp]) -> None:  # noqa: ANN001
    """要操作的連結指向哪裡：核准的是這個連結，執行前改指向別處就不會執行。"""
    if not ops:
        return
    target = s.get(ScanTarget, s.get(Plan, ops[0].plan_id).target_id)
    sources = {o.seq: o.src_rel_path for o in ops}
    for seq, to in plan_admin.link_targets(s, target, ops).items():
        _echo_rows(f"  #{seq} 是連結　", _clean(f"{sources[seq]} ⇢ {to}"))


def _echo_files(files: list[tuple[str, int]], total: int) -> None:
    for rel, size in files:
        _echo_rows(f"  {_size(size):>10}  ", _clean(rel))
    if total > len(files):
        typer.echo(f"  …還有 {total - len(files)} 個較小的檔案")
    typer.echo()


def _ask_phrase(phrase: str, what: str) -> bool:
    """要求輸入確認字串。字串獨立一行、提示本身不上色：有顏色的提示會讓終端機算錯游標位置。"""
    typer.echo(f"{what}，請輸入  " + typer.style(phrase, fg="red", bold=True))
    return typer.prompt("輸入", default="", show_default=False).strip() == phrase


def _size(n: int) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


@plan_app.command("approve")
@_audit("plan.approve")
def plan_approve(
    ctx: typer.Context, plan_id: int,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="略過確認（超過移除門檻時仍必須輸入確認字串）")] = False,
    skip: Annotated[list[int] | None, typer.Option("--skip", help="不執行這一步（清單中的 #序號），可以重複指定")] = None,
) -> None:
    """核准 Plan（organize / full 模式），之後由 Executor 執行。請先用 plan show 檢查。
    --skip 可以只執行一部分；需要那一步的其他步驟會一起取消。"""
    with _sessions(ctx.obj)() as s:
        try:
            plan, target, ops = plan_admin.get_plan(s, plan_id)
        except plan_admin.PlanStateError as exc:
            raise _Refused(str(exc), plan=s.get(Plan, plan_id)) from exc
        if plan.status != "pending_approval":  # 先檢查再列出移除摘要，免得看起來像要動檔案了
            raise _Refused(f"plan {plan_id} 狀態為 {plan.status}，不能核准")
        _echo_plan(plan, target, ops, limit=20)
        off = set(skip or [])
        locked, _ = plan_admin.locked_steps(s, target, ops) if off else (set(), False)
        ops, blocked = plan_admin.without(target, ops, off)
        off |= blocked.keys()
        if off:
            typer.secho("不會執行：" + "、".join(f"#{n}" + (f"（需要 #{blocked[n]}）" if n in blocked else "")
                                              for n in sorted(off)), fg="yellow", bold=True)
            if not ops:
                raise _Refused(f"所有步驟都取消了，請改用 fileatlas plan reject {plan_id}", plan=plan)
            if problem := plan_admin.locked_problem(locked, off):
                raise _Refused(problem, plan=plan)
        problems = plan_admin.check_preconditions(s, target, ops)
        if problems:  # 先檢查，免得輸入確認字串之後才說不能核准；approve() 會再檢查一次
            raise _Refused("索引與 Plan 不符，不能核准（請拒絕後讓 agent 重新提出）：\n"
                           + "\n".join(map(_clean, problems)), plan=plan)
        _echo_impact(s, ops)
        try:
            cfg = ctx.obj.settings.target(target.name)  # 門檻以 YAML 為準（D4），不用 DB 中可能過時的副本
        except KeyError:
            cfg = target_config(target)
        phrase = plan_admin.required_phrase(s, ops, cfg)
        if phrase:  # 不受 --yes 影響
            what = "要核准永久刪除" if any(o.permanent for o in ops) else "移除量超過門檻，要核准"
            if not _ask_phrase(phrase, what):
                raise _Refused("輸入不符，未核准")
        elif not yes:
            typer.confirm(f"要核准 plan {plan_id} 嗎？核准後 Executor 會實際改動檔案", abort=True)
        try:
            plan_admin.approve(s, plan_id, phrase, cfg, off)
        except plan_admin.PlanStateError as exc:
            raise _Refused(str(exc), plan=s.get(Plan, plan_id)) from exc
    typer.secho(f"plan {plan_id} 已核准", fg="green", bold=True)
    typer.echo(f"之後由 worker 執行；要立即執行：fileatlas plan execute {plan_id}")


WATCH_SECONDS = 2.0


@plan_app.command("watch")
def plan_watch(ctx: typer.Context) -> None:
    """在終端機等待 agent 提出的計畫，逐份顯示說明與清單，由你輸入 y／n 決定。按 Ctrl+C 離開。"""
    from fileatlas.app.approvals import pending_ids

    if not _interactive():  # 用管線餵入 y 等於沒有人看過
        raise _Refused("plan watch 只能在終端機使用")
    sf = _sessions(ctx.obj)
    seen: set[int] = set()  # 已經問過、使用者決定先不處理的
    typer.echo("等待 AI 提出計畫，按 Ctrl+C 離開（還沒決定的計畫會維持待核准）")
    try:
        while True:
            with sf() as s:
                waiting = [i for i in pending_ids(s) if i not in seen]
            for plan_id in waiting:
                seen.add(plan_id)
                try:
                    _watch_one(ctx, sf, plan_id)
                except typer.Exit:  # 原因已經印出：例如剛好在別處核准，或檔案在看的時候變動
                    pass
                typer.echo("\n等待下一份計畫…")
            time.sleep(WATCH_SECONDS)
    except (KeyboardInterrupt, click.exceptions.Abort, typer.Abort):
        typer.echo("\n已離開")


def _watch_one(ctx: typer.Context, sf, plan_id: int) -> None:  # noqa: ANN001
    with sf() as s:  # 等待輸入時不佔用資料庫連線，決定後再重新檢查
        try:
            plan, target, ops = plan_admin.get_plan(s, plan_id)
        except plan_admin.PlanStateError as exc:
            raise _Refused(str(exc)) from exc
        _echo_plan(plan, target, ops, limit=20)
        problems = plan_admin.check_preconditions(s, target, ops)
        files = plan_admin.removal_summary(s, ops).files
        phrase = plan_admin.required_phrase(s, ops, target_config(target)) if any(o.permanent for o in ops) else None
        if not problems:
            _echo_impact(s, ops)
    if problems:
        typer.secho("檔案和提出時不同，不能執行：", fg="red", bold=True)
        for p in problems:
            _echo_rows("  ! ", _clean(p))
        if _ask_yn("拒絕這份計畫，讓 AI 重新提出？"):
            _watch_reject(ctx=ctx, plan_id=plan_id)
        else:
            typer.echo("維持待核准")
        return
    if not _ask_yn(f"執行 plan {plan_id}？y＝執行，n＝拒絕"):
        _watch_reject(ctx=ctx, plan_id=plan_id)
        return
    if phrase and not _ask_phrase(phrase, "含永久刪除，要執行"):  # D42：只按 y 不夠
        typer.secho("輸入不符，沒有執行，維持待核准", fg="red")
        return
    _watch_approve(ctx=ctx, plan_id=plan_id, files=files)
    _watch_result(sf, plan_id)


@_audit("plan.approve")
def _watch_approve(ctx: typer.Context, plan_id: int, files: int) -> None:
    """files：畫面上顯示的移入隔離區檔案數；和現在不同就不核准。"""
    with _sessions(ctx.obj)() as s:
        plan = None
        try:
            plan, target, ops = plan_admin.get_plan(s, plan_id)
            if plan_admin.removal_summary(s, ops).files != files:
                raise plan_admin.PlanStateError("檔案數量和剛才顯示的不同，沒有核准")
            cfg = target_config(target)
            # 永久刪除的確認字串已由使用者輸入；一般移除以 y 取代 REMOVE <數量>（同確認視窗，D54）
            plan_admin.approve(s, plan_id, plan_admin.required_phrase(s, ops, cfg), cfg)
        except plan_admin.PlanStateError as exc:
            raise _Refused(str(exc), plan=plan) from exc


@_audit("plan.reject")
def _watch_reject(ctx: typer.Context, plan_id: int) -> None:
    with _sessions(ctx.obj)() as s:
        plan = s.get(Plan, plan_id)
        if plan.status != "pending_approval":  # 看的時候已在別處核准：不能從舊畫面取消
            raise _Refused(f"plan {plan_id} 狀態為 {plan.status}，不能拒絕", plan=plan)
        try:
            plan_admin.reject(s, plan_id)
        except plan_admin.PlanStateError as exc:  # 檢查之後才在別處核准
            raise _Refused(str(exc), plan=plan) from exc
    typer.echo("已拒絕，檔案沒有改動")


def _watch_result(sf, plan_id: int) -> None:  # noqa: ANN001
    """等服務執行完並顯示結果。"""
    from fileatlas.surveyor.lease import worker_running

    typer.echo("執行中…")
    while True:
        with sf() as s:
            plan = s.get(Plan, plan_id)
            if plan.status not in ("approved", "executing"):
                break
            if not worker_running(s):
                typer.secho(f"已核准，但服務沒有在執行。啟動服務後會自動執行，或執行：fileatlas plan execute {plan_id}",
                            fg="yellow")
                return
        time.sleep(1)
    if plan.status == "succeeded":
        typer.secho("已完成", fg="green", bold=True)
        typer.echo(f"還原：fileatlas plan undo {plan_id}（永久刪除的檔案無法還原）" if any(
            o.permanent and o.status != "cancelled" for o in _plan_ops(sf, plan_id)) else f"還原：fileatlas plan undo {plan_id}")
        return
    typer.secho(f"沒有全部完成（{PLAN_STATUS.get(plan.status, plan.status)}）", fg="red", bold=True)
    _echo_plan_notes(plan)
    for o in _plan_ops(sf, plan_id):
        if o.error:
            _echo_rows(f"  #{o.seq} {o.op} [{o.status}]｜", _clean(o.error, prose=True))


def _plan_ops(sf, plan_id: int) -> list[PlanOp]:  # noqa: ANN001
    with sf() as s:
        return list(s.scalars(select(PlanOp).where(PlanOp.plan_id == plan_id).order_by(PlanOp.seq)))


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _ask_yn(question: str) -> bool:
    """只接受 y 或 n：直接按 Enter 會再問一次。先丟掉計畫出現前就打進終端機的字，不能當成回答。"""
    _drop_typeahead()
    while True:
        answer = typer.prompt(f"{question} [y/n]", default="", show_default=False).strip().lower()
        if answer in ("y", "yes", "n", "no"):
            return answer.startswith("y")


def _drop_typeahead() -> None:
    if sys.platform == "win32":
        import msvcrt

        while msvcrt.kbhit():
            msvcrt.getwch()
    else:
        import termios

        termios.tcflush(sys.stdin, termios.TCIFLUSH)


@plan_app.command("reject")
@_audit("plan.reject")
def plan_reject(ctx: typer.Context, plan_id: int, reason: Annotated[str | None, typer.Option()] = None) -> None:
    """拒絕 Plan。"""
    with _sessions(ctx.obj)() as s:
        try:
            plan_admin.reject(s, plan_id, reason)
        except plan_admin.PlanStateError as exc:
            raise _Refused(str(exc), plan=s.get(Plan, plan_id)) from exc
    typer.echo(f"plan {plan_id} 已拒絕")


@plan_app.command("export")
@_audit("plan.export")
def plan_export(
    ctx: typer.Context,
    plan_id: int,
    fmt: Annotated[str | None, typer.Option("--format", help="ps1 / sh；預設依作業系統")] = None,
    out: Annotated[Path | None, typer.Option(help="輸出檔案；預設 plan-<id>.<副檔名>")] = None,
    root: Annotated[str | None, typer.Option(
        help="以這個路徑取代 target 根目錄（例如在容器內匯出、到主機上執行）；ps1 需為 Windows 路徑，sh 需為 POSIX 路徑",
    )] = None,
) -> None:
    """把 observe 模式的 Plan 匯出成腳本，由你檢查後自行執行。"""
    fmt = fmt or ("ps1" if sys.platform == "win32" else "sh")
    out = out or Path(f"plan-{plan_id}.{fmt}")
    with _sessions(ctx.obj)() as s:
        try:
            plan, target, _ = plan_admin.get_plan(s, plan_id)
            try:
                cfg = ctx.obj.settings.target(target.name)  # 敏感檔規則以 YAML 為準（D4），不用 DB 中可能過時的副本
            except KeyError:
                cfg = None
            data = export_script(s, plan_id, fmt, root, cfg, own_paths(ctx.obj.settings))
        except plan_admin.PlanStateError as exc:
            raise _Refused(str(exc), plan=s.get(Plan, plan_id)) from exc
        try:
            # 一定要是新建立的檔案，而且只有自己能改：這是使用者接著要執行的腳本，不能經由連結寫到別處
            if os.path.lexists(out):  # Windows 建立檔案時會跟隨指向不存在位置的連結
                raise FileExistsError
            fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        except FileExistsError:
            typer.echo(f"{out} 已存在，請指定其他 --out", err=True)
            raise typer.Exit(1) from None
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        s.get(Plan, plan_id).exported_at = utcnow()
        s.commit()
    run_hint = f"powershell -ExecutionPolicy Bypass -File {out}" if fmt == "ps1" else f"sh {out}"
    typer.echo(f"已匯出 {out}。請先檢查內容，確認後執行：{run_hint}")


@plan_app.command("recover")
@_audit("plan.recover")
def plan_recover(
    ctx: typer.Context,
    plan_id: Annotated[int | None, typer.Argument(help="省略 = 所有卡在 executing 的 Plan")] = None,
    force: Annotated[bool, typer.Option("--force", help="不論最後心跳時間（確定沒有其他行程在執行時才用）")] = False,
) -> None:
    """處理執行中斷而卡在 executing 的 Plan：判斷中斷那一步是否完成、補記索引並解除鎖定，然後重新掃描。"""
    from fileatlas.executor.runner import Executor

    sf = _sessions(ctx.obj)
    reports = Executor(sf, ctx.obj.settings).recover(plan_id, force=force)
    if not reports:
        typer.echo("沒有卡在 executing 的 Plan")
        return
    for report, target in reports:
        for line in report.split("\n"):  # 一步一行；名稱與錯誤訊息裡的換行在 recover 已寫成代碼
            _echo_rows("", _clean(line, prose=True))
        if target is None:
            continue
        with sf() as s:
            enabled = s.scalar(select(ScanTarget.enabled).where(ScanTarget.name == target))
        if enabled:
            _print_run_by_id(sf, ScanRunner(sf, ctx.obj.settings).run(target, trigger="executor"))
        else:
            typer.echo(f"target {target} 已停用，沒有重新掃描；重新啟用並掃描後，索引才會與檔案一致")


def _print_run_by_id(sf, run_id: int) -> None:  # noqa: ANN001
    with sf() as s:
        _print_run(s.get(ScanRun, run_id))


@plan_app.command("execute")
@_audit("plan.execute")
def plan_execute(ctx: typer.Context, plan_id: int) -> None:
    """立即執行已核准的 Plan（不必等 worker）。沒有全部完成時結束碼為 1。"""
    from fileatlas.executor.runner import Executor, ExecutorError

    sf = _sessions(ctx.obj)
    try:
        status = Executor(sf, ctx.obj.settings).execute(plan_id)
    except ExecutorError as exc:
        with sf() as s:
            raise _Refused(str(exc), plan=s.get(Plan, plan_id)) from exc
    _print_plan_result(sf, plan_id, status)
    if status != "succeeded":
        raise _Refused(f"plan {plan_id} 沒有全部完成（{status}）")


@plan_app.command("undo")
@_audit("plan.undo")
def plan_undo(
    ctx: typer.Context,
    plan_id: int,
    op: Annotated[int | None, typer.Option("--op", help="只還原這一步（oplog 中的 #序號）")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="略過確認")] = False,
    accept_unverified: Annotated[bool, typer.Option(
        "--accept-unverified", help="執行後改過，或沒有完整內容紀錄的項目也還原（請先自行檢查內容）")] = False,
) -> None:
    """逆序還原已執行的操作（mkdir 建立的資料夾會保留）；--op 只還原單一步。
    有步驟沒有還原成功時結束碼為 1。"""
    from fileatlas.executor.runner import Executor, ExecutorError

    if not yes:
        what = f"第 {op} 步" if op is not None else "已完成的操作"
        typer.confirm(f"確認還原 plan {plan_id} {what}？", abort=True)
    sf = _sessions(ctx.obj)
    try:
        status = Executor(sf, ctx.obj.settings).undo(plan_id, op_seq=op, accept_unverified=accept_unverified)
    except ExecutorError as exc:
        with sf() as s:
            raise _Refused(str(exc), plan=s.get(Plan, plan_id)) from exc
    _print_plan_result(sf, plan_id, status)
    with sf() as s:  # 看各步驟而不是 Plan 狀態：只還原一步成功時，Plan 也是 partially_done
        q = select(func.count()).where(PlanOp.plan_id == plan_id, PlanOp.status.in_(["done", "running"]))
        left = s.scalar(q.where(PlanOp.seq == op) if op is not None else q)
    if left:
        raise _Refused(f"plan {plan_id} 有 {left} 個步驟沒有還原成功")


def _print_plan_result(sf, plan_id: int, status: str) -> None:  # noqa: ANN001
    typer.echo(f"plan {plan_id}：{status}")
    with sf() as s:
        _echo_plan_notes(s.get(Plan, plan_id))
        for o in s.scalars(select(PlanOp).where(PlanOp.plan_id == plan_id).order_by(PlanOp.seq)):
            _echo_rows(f"  #{o.seq} {o.op:<6} [{o.status}]", f"｜{_clean(o.error, prose=True)}" if o.error else "")


# ---- quarantine ---------------------------------------------------------


@quarantine_app.command("list")
def quarantine_list(
    ctx: typer.Context,
    target: Annotated[str | None, typer.Option()] = None,
    all_: Annotated[bool, typer.Option("--all", help="包含已還原 / 已清除的項目")] = False,
) -> None:
    """列出隔離區中的項目與到期日（到期只提醒，不會自動刪除）。"""
    from fileatlas.executor import quarantine

    with _sessions(ctx.obj)() as s:
        for item, name in quarantine.list_items(s, target, include_done=all_):
            state = ("已還原" if item.restored_at else "已清除" if item.purged_at
                     else "已到期" if quarantine.is_expired(item) else "保留中")
            _echo_rows(f"#{item.id} [{state}] ", f"{name}：{_clean(item.original_rel_path)}（plan {item.plan_id}，"
                       f"{item.size or 0} bytes，到期 {item.expires_at:%Y-%m-%d}）")


@quarantine_app.command("restore")
@_audit("quarantine.restore")
def quarantine_restore(
    ctx: typer.Context,
    item_id: int,
    accept_unverified: Annotated[bool, typer.Option(
        "--accept-unverified", help="沒有完整內容紀錄的項目也還原（請先自行檢查內容）")] = False,
) -> None:
    """把隔離項目搬回原路徑（原路徑已有東西時中止），並重新掃描。"""
    from fileatlas.executor import quarantine
    from fileatlas.executor.runner import OpFailed
    from fileatlas.store.models import QuarantineItem

    sf = _sessions(ctx.obj)
    try:
        quarantine.restore(sf, ctx.obj.settings, item_id, accept_unverified)
    except (OpFailed, OSError) as exc:
        if detail := getattr(exc, "detail", None):
            typer.echo(_clean(detail), err=True)
        with sf() as s:
            item = s.get(QuarantineItem, item_id)
            raise _Refused(str(exc), plan=s.get(Plan, item.plan_id) if item else None) from exc
    typer.echo(f"#{item_id} 已還原")


@quarantine_app.command("purge")
@_audit("quarantine.purge")
def quarantine_purge(
    ctx: typer.Context,
    item_id: Annotated[int | None, typer.Argument(help="要清除的項目；與 --expired 擇一")] = None,
    expired: Annotated[bool, typer.Option("--expired", help="清除所有已到期的項目")] = False,
) -> None:
    """真正刪除隔離區中的項目，無法復原。
    沒有略過確認的選項：必須輸入要刪除的項目數；刪除前會比對內容（檔案重算 hash；資料夾比對底下項目的
    路徑、大小與修改時間），與移入時不同就拒絕。"""
    from fileatlas.executor import quarantine
    from fileatlas.executor.runner import OpFailed
    from fileatlas.store.models import QuarantineItem

    if (item_id is None) == (not expired):
        typer.echo("請指定一個項目 id，或使用 --expired", err=True)
        raise typer.Exit(1)
    with _sessions(ctx.obj)() as s:
        if expired:
            items = [i for i, _ in quarantine.list_items(s) if quarantine.is_expired(i)]
        else:
            item = s.get(QuarantineItem, item_id)
            items = [item] if item else []
        if not items:
            typer.echo("沒有可清除的項目")
            return
        typer.echo()
        typer.secho("【永久刪除｜無法復原】", fg="white", bg="red", bold=True)
        for i in items:
            _echo_rows(f"  {_size(i.size or 0):>10}  {'資料夾' if i.kind == 'dir' else '檔案'}｜",
                       f"{_clean(i.original_rel_path)}（#{i.id}）"
                       + ("｜沒有移入時的內容紀錄，無法比對，請先確認裡面的檔案" if i.kind == "dir" and not i.hash else ""))
        typer.echo()
        typer.secho(f"會永久刪除以上 {len(items)} 個項目，無法復原。", fg="red", bold=True)
        if not _ask_phrase(str(len(items)), "要刪除"):
            raise _Refused("輸入不符，已取消")
        failed = 0
        for i in items:
            try:
                typer.echo(f"已刪除 #{i.id}" if quarantine.purge(s, ctx.obj.settings, i) else
                           f"#{i.id} 在隔離區中已經不存在（可能已手動刪除），紀錄標為已清除")
            except (OpFailed, OSError) as exc:
                failed += 1
                _echo_rows(f"#{i.id} 刪除失敗：", _clean(str(exc), prose=True), err=True, fg="red")
        if failed:
            raise _Refused(f"{len(items)} 個項目中有 {failed} 個沒有刪除")


# ---- 操作紀錄 ----------------------------------------------------------


@app.command("oplog")
def oplog(
    ctx: typer.Context,
    target: Annotated[str | None, typer.Option(help="只列出這個 target")] = None,
    plan: Annotated[int | None, typer.Option(help="只列出這份 Plan")] = None,
    limit: Annotated[int, typer.Option(help="最多幾筆")] = 50,
) -> None:
    """依時間（新到舊）列出 Executor 動過檔案的每一步，含失敗與已還原的。
    要還原單一步：fileatlas plan undo <plan> --op <序號>。"""
    when = func.coalesce(PlanOp.undone_at, PlanOp.executed_at, Plan.executed_at)
    q = (select(PlanOp, Plan, ScanTarget.name, when).join(Plan, Plan.id == PlanOp.plan_id)
         .join(ScanTarget, ScanTarget.id == Plan.target_id)
         .where(PlanOp.status.in_(["done", "undone", "failed"])))
    if target:
        q = q.where(ScanTarget.name == target)
    if plan is not None:
        q = q.where(Plan.id == plan)
    with _sessions(ctx.obj)() as s:
        rows = s.execute(q.order_by(when.desc().nullslast(), PlanOp.id.desc()).limit(limit)).all()
    if not rows:
        typer.echo("沒有紀錄")
        return
    for o, p, name, at in rows:
        stamp = f"{at:%Y-%m-%d %H:%M:%S}" if at else "-" * 19
        _echo_rows(f"{stamp}  ", f"{name}  plan {p.id} #{o.seq} {o.op:<6} [{o.status}] {_describe_op(o)}"
                   f"｜核准 {p.decided_by or '自動'}" + (f"｜{_clean(o.error, prose=True)}" if o.error else ""))


def _describe_op(o: PlanOp) -> str:
    """名稱先各自處理再組成一句：組好之後就看不出名稱結尾有沒有空白。"""
    src, dst = _clean(o.src_rel_path or ""), _clean(o.dst_rel_path or "")
    if o.op == "mkdir":
        return f"建立資料夾 {dst}"
    if o.op == "remove":
        return f"永久刪除（無法復原） {src}" if o.permanent else f"移到隔離區 {src}"
    replaced = "（取代既有檔案，舊檔移到隔離區）" if o.replace_entry_id else ""
    return f"{src} → {dst}{replaced}"


# ---- 服務 --------------------------------------------------------------


def _service(state: _State):
    try:
        return build_service(state.settings)
    except DatabaseNotReady as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc


def _listen(host: str, port: int) -> list[socket.socket]:
    """開始監聽；埠已被其他程式使用時結束，不能讓 agent 連到別的程式。"""
    import logging

    from fileatlas.listen import bind

    log = logging.getLogger("fileatlas.serve")
    try:
        socks = bind(host, port)
    except OSError as exc:
        log.error("無法監聽 %s:%s，可能已被其他程式使用：%s", host, port, exc)
        raise typer.Exit(1) from exc
    log.info("開始監聽：http://%s:%s（Ctrl+C 結束）", host, port)
    return socks


def _run_http(state: _State, app: ASGIApp, host: str, port: int) -> None:
    from fileatlas import listen
    from fileatlas.logs import uvicorn_kwargs

    socks = _listen(host, port)
    try:
        listen.server(app, host, port, **uvicorn_kwargs(state.settings.log)).run(sockets=socks)
    except KeyboardInterrupt:
        pass


@app.command("api")
def serve_api(
    ctx: typer.Context,
    host: Annotated[str, typer.Option(help="預設只聽本機；對外開放請確認防火牆與 TLS")] = "127.0.0.1",
    port: Annotated[int | None, typer.Option(help="預設取設定檔的 port（8765）")] = None,
) -> None:
    """啟動 REST API（Authorization: Bearer <API key>）。"""
    from fileatlas.logs import configure_logging
    from fileatlas.web import build_api_app

    configure_logging(ctx.obj.settings.log)
    _run_http(ctx.obj, build_api_app(_service(ctx.obj)), host, port or ctx.obj.settings.port)


@app.command("mcp")
def serve_mcp(
    ctx: typer.Context,
    transport: Annotated[str, typer.Option(help="stdio（本機 client 啟動）/ http（遠端連線）")] = "stdio",
    host: str = "127.0.0.1",
    port: int = 8766,
) -> None:
    """啟動 MCP server；服務（serve 的 worker）執行中才能查詢。stdio 從環境變數 FILEATLAS_API_KEY 取 key；http 從 Authorization 標頭取。"""
    from fileatlas.logs import configure_logging
    from fileatlas.mcp.server import create_mcp
    from fileatlas.surveyor.lease import worker_running

    configure_logging(ctx.obj.settings.log)
    svc = _service(ctx.obj)
    svc.service_running = worker_running
    if transport == "stdio":
        # 隨 agent 結束（stdin 關閉）。不能因閒置自行結束：Codex 等 agent 不會重新啟動它，之後的呼叫全部失敗（D37）
        create_mcp(svc).run(transport="stdio", show_banner=False)
    elif transport == "http":
        from fileatlas.web import build_mcp_app

        _run_http(ctx.obj, build_mcp_app(svc), host, port)
    else:
        typer.echo("transport 需為 stdio 或 http", err=True)
        raise typer.Exit(1)


@app.command("app")
def app_cmd(
    ctx: typer.Context,
    port: Annotated[int | None, typer.Option(help="服務（serve）使用的埠：常駐與臨時服務都用這個埠；預設取設定檔的 port（8765）")] = None,
    browser: Annotated[bool, typer.Option("--browser", help="用預設瀏覽器開啟，不開原生視窗（Linux 一律如此）")] = False,
    tray_helper: Annotated[bool, typer.Option("--tray-helper", hidden=True)] = False,
    lang: Annotated[str, typer.Option("--lang", hidden=True)] = SOURCE,  # 系統匣選單的語言，和 --tray-helper 一起用
    approvals: Annotated[bool, typer.Option("--approvals", hidden=True)] = False,  # 計畫確認視窗（D54），由 serve 開啟
    background: Annotated[bool, typer.Option("--background", hidden=True)] = False,  # 登入時只放系統匣圖示（D56）
) -> None:
    """本機設定 App（D43）：服務模式、API key 權限、目錄白名單、agent 紀錄。只在這台電腦使用。"""
    if tray_helper:  # 系統匣行程（由 App 自己啟動，見 fileatlas/app/tray.py）
        from fileatlas.app.tray import main

        main(lang)
        return
    from fileatlas.app.launcher import WindowBlocked, open_shell, run_app, run_approvals, show_error, use_window
    from fileatlas.services.factory import DatabaseNotReady

    shell = None
    if not approvals and use_window(browser):
        shell = open_shell(_config_path(ctx.obj), background, port)  # 在讀設定檔之前：圖示可能放了好幾天才被點開
        if shell is None:
            return
    elif background:
        return
    try:
        if not approvals:
            _write_audit(ctx.obj, "app.start", {"browser": browser}, "ok", None, time.perf_counter())
        if approvals:
            run_approvals(ctx.obj.settings, _config_path(ctx.obj), port or ctx.obj.settings.port)
            return
        run_app(ctx.obj.settings, _config_path(ctx.obj), port or ctx.obj.settings.port, shell, echo=typer.echo)
    except DatabaseNotReady as exc:
        typer.echo(str(exc), err=True)
        show_error(str(exc))
        raise typer.Exit(2) from exc
    except WindowBlocked as exc:
        typer.echo(str(exc), err=True)
        show_error(str(exc))
        raise typer.Exit(2) from exc
    finally:
        if shell is not None:
            shell.close()


@app.command("serve")
def serve(
    ctx: typer.Context,
    only: Annotated[str, typer.Option(help="要啟動的元件，逗號分隔：worker,api,mcp（網頁 /ui 隨 api 提供）")] = "worker,api,mcp",
    host: Annotated[str | None, typer.Option(
        help="預設只聽本機；設定檔 lan_access: true 時，區域網路的電腦也能用 /mcp。自行指定時不限制來源與路徑，請確認防火牆與 TLS")] = None,
    port: Annotated[int | None, typer.Option(
        help="REST（/）、網頁（/ui）、MCP（/mcp）、/healthz、/metrics 共用的埠；預設取設定檔的 port（8765）")] = None,
    metrics_port: Annotated[int, typer.Option(help="只啟動 worker 時，/metrics 使用的埠")] = 9108,
    poll_seconds: Annotated[float, typer.Option(help="worker 檢查佇列的間隔")] = 10,
    run_mode: Annotated[str | None, typer.Option(
        "--run-mode", help="resident（常駐）/ ephemeral（臨時：閒置 ephemeral_idle_minutes 後結束、不跑 cron）；"
                           "預設取設定檔 run_mode")] = None,
    stop_on_stdin: Annotated[bool, typer.Option(
        "--stop-on-stdin", hidden=True,
        help="從 stdin 讀到 stop 這一行時正常結束（設定 App 用：Windows 無法送 SIGTERM）")] = False,
) -> None:
    """服務：worker（排程 + 掃描 + Executor）與 HTTP（REST + 唯讀網頁 + MCP）。可用 --only 拆分部署。"""
    import logging
    import signal
    import threading

    from fileatlas.logs import configure_logging, uvicorn_kwargs
    from fileatlas.metrics import register_db_collector
    from fileatlas.services.factory import build_sessions

    configure_logging(ctx.obj.settings.log)
    log = logging.getLogger("fileatlas.serve")  # 執行期訊息走 logging，JSON 模式下 stderr 才會每行都是 JSON
    parts = {p.strip() for p in only.split(",") if p.strip()}
    if not parts or parts - {"worker", "api", "mcp"}:
        typer.echo("--only 只能是 worker、api、mcp 的組合", err=True)
        raise typer.Exit(1)
    settings = ctx.obj.settings
    port = port or settings.port
    mode = run_mode or settings.run_mode
    if mode not in ("resident", "ephemeral"):
        typer.echo("--run-mode 只能是 resident 或 ephemeral", err=True)
        raise typer.Exit(1)
    ephemeral = mode == "ephemeral"
    try:
        sf = build_sessions(settings)
    except DatabaseNotReady as exc:
        log.error("%s", exc)
        raise typer.Exit(2) from exc
    with sf() as s:
        r = sync_targets(s, settings)
    log.info("targets：新增 %s｜更新 %s｜停用 %s", r.created or "-", r.updated or "-", r.disabled or "-")
    register_db_collector(sf)

    def _terminate(*_) -> None:  # noqa: ANN002
        raise KeyboardInterrupt  # SIGTERM（docker stop 等）與 Ctrl+C 一樣正常結束，worker 才會釋放租約

    signal.signal(signal.SIGTERM, _terminate)  # uvicorn 結束時會把收到的 SIGTERM 再送給這個 handler
    sched = worker = None
    if "worker" in parts:
        from fileatlas.surveyor.lease import LeaseHeld
        from fileatlas.worker import Worker

        worker = Worker(sf, settings, _config_path(ctx.obj))
        try:
            sched = worker.start(poll_seconds, cron=not ephemeral)
        except LeaseHeld as exc:
            log.error("%s", exc)
            raise typer.Exit(2) from exc
    prompter = None
    if worker is not None:
        from fileatlas.app.launcher import use_window

        if use_window(False):  # 沒有視窗可用（Linux、Docker）時只能在 CLI 核准
            from fileatlas.app.approvals import ApprovalPrompter

            prompter = ApprovalPrompter(sf, _config_path(ctx.obj))
            prompter.start()
    watcher = None
    stop_worker_only = threading.Event()
    stoppers: list = [stop_worker_only.set]
    if stop_on_stdin:
        def _read_stop() -> None:
            # 設定 App 停止臨時服務時寫 stop：走正常結束，worker 才會釋放租約、跑完目前的步驟。
            # stdin 關閉（App 結束）不代表要停：服務照常執行，臨時模式閒置後自行結束
            for line in sys.stdin:
                if line.strip() == "stop":
                    log.info("收到設定 App 的停止要求")
                    for stop in stoppers:
                        stop()
                    return

        threading.Thread(target=_read_stop, name="fileatlas-stdin-stop", daemon=True).start()
    if ephemeral:
        from fileatlas.idle import IdleWatcher

        def _idle() -> None:
            _write_audit(ctx.obj, "serve.idle_exit", {"idle_minutes": settings.ephemeral_idle_minutes},
                         "ok", None, time.perf_counter())
            for stop in stoppers:
                stop()

        # 只開 api／mcp 時，掃描與 Plan 由另一個 worker 處理，這個行程只看呼叫
        watcher = IdleWatcher(sf, settings.ephemeral_idle_minutes, _idle, watch_work="worker" in parts,
                              waiting=prompter.is_open if prompter else lambda: False)
        _write_audit(ctx.obj, "serve.ephemeral_start", {"only": sorted(parts)}, "ok", None, time.perf_counter())
        log.info("臨時模式：%s 分鐘沒有 agent 呼叫且沒有待處理的掃描或 Plan 時結束；不跑 cron",
                 f"{settings.ephemeral_idle_minutes:g}")
    try:
        if parts & {"api", "mcp"}:
            from fileatlas import listen
            from fileatlas.web import LanGuard, build_web_app

            svc = build_service(settings, sf)
            if watcher is not None:
                svc.on_activity = watcher.touch
            if "api" in parts:
                svc.end_web_sessions()
            app = build_web_app(svc, rest="api" in parts, mcp="mcp" in parts)
            if host is None and settings.lan_access:
                host, app = "0.0.0.0", LanGuard(app)
                log.info("已開放區域網路：其他電腦可以使用 /mcp（連線沒有加密）")
            host = host or "127.0.0.1"
            socks = _listen(host, port)
            server = listen.server(app, host, port, **uvicorn_kwargs(settings.log))
            stoppers.append(lambda: setattr(server, "should_exit", True))
            if watcher is not None:
                watcher.start()
            server.run(sockets=socks)
        else:
            from fileatlas import listen
            from fileatlas.web import build_metrics_app

            host = host or "127.0.0.1"
            http = listen.server(build_metrics_app(build_service(settings, sf)), host, metrics_port,
                                 access_log=False, **uvicorn_kwargs(settings.log))
            socks = _listen(host, metrics_port)
            threading.Thread(target=http.run, args=(socks,), name="fileatlas-metrics", daemon=True).start()
            log.info("worker 執行中；metrics：http://%s:%s/metrics（Ctrl+C 結束）", host, metrics_port)
            if watcher is not None:
                watcher.start()
            stop_worker_only.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if watcher is not None:
            watcher.stop()
        if prompter is not None:
            prompter.stop()
        if sched is not None:
            worker.stop(sched)


@runs_app.command("reject")
@_audit("runs.reject")
def runs_reject(ctx: typer.Context, run_id: int) -> None:
    """丟棄被安全閥擋下的刪除，索引維持原狀。"""
    with _sessions(ctx.obj)() as s:
        try:
            reject_run(s, run_id)
        except RunStateError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo("已丟棄刪除候選")


# ---- 背景常駐（D36）-------------------------------------------------------------


def _service_platform() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    typer.echo(f"這個平台還不支援 service：{sys.platform}", err=True)
    raise typer.Exit(1)


def _join_argv(argv: list[str]) -> str:
    import shlex
    import subprocess

    return subprocess.list2cmdline(argv) if sys.platform == "win32" else shlex.join(argv)


def _config_path(state: _State) -> Path:
    import os

    from fileatlas.config import default_config_path

    return Path(state.config or os.environ.get("FILEATLAS_CONFIG") or default_config_path()).resolve()


@service_app.command("install")
def service_install(
    ctx: typer.Context,
    port: Annotated[int | None, typer.Option(help="serve 使用的埠；預設取設定檔的 port（8765）")] = None,
    start: Annotated[bool, typer.Option("--start/--no-start", help="安裝後立即啟動")] = True,
    icon_only: Annotated[bool, typer.Option("--icon-only", hidden=True)] = False,  # 安裝程式升級用：舊版的常駐沒有圖示
) -> None:
    """登入時自動啟動 `fileatlas serve`（以目前使用者身分，不需要系統管理員）。重複執行會以新設定覆蓋。"""
    import tempfile

    from fileatlas.platform import service

    plat = _service_platform()
    config = _config_path(ctx.obj)
    if not config.is_file():
        typer.echo(f"找不到設定檔：{config}（請先建立，或以 --config 指定）", err=True)
        raise typer.Exit(1)
    cmd = service.serve_command(config, ["--port", str(port or ctx.obj.settings.port)])
    try:
        if plat == "windows":
            with tempfile.TemporaryDirectory() as tmp:
                icon = service.icon_command(config)
                if icon_only:
                    if icon is not None:
                        service.windows_install_icon(icon, Path(tmp), start)
                    return
                name = service.windows_install(cmd, Path(tmp), start, icon=icon)
            typer.echo(f"已建立排程工作「{name}」：登入時啟動")
            typer.echo(f"日誌：{service.log_path()}")
        elif plat == "macos":
            path = service.launchd_install(cmd, start)
            typer.echo(f"已建立 LaunchAgent：{path}" + ("" if start else "（下次登入時載入）"))
            typer.echo(f"日誌：{service.log_path()}")
        else:
            path = service.systemd_install(cmd, start)
            typer.echo(f"已建立 systemd 使用者服務：{path}")
            typer.echo("登出後仍要執行，請執行一次：loginctl enable-linger")
    except service.ServiceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"指令：{_join_argv(cmd.argv())}")
    if warning := service.shared_program_warning():
        typer.echo(f"警告：{warning}", err=True)
    if plat == "macos":
        typer.echo("提醒：launchd 不讀 shell 的設定檔；機密（如 FILEATLAS_DATABASE_URL）要用 launchctl setenv 設定，"
                   "重新開機後要再設一次")
        typer.echo("掃描「文件」「桌面」、iCloud 或外接磁碟要先授權，見 docs/usage.md「macOS」一節")
    else:
        typer.echo("提醒：機密（如 FILEATLAS_DATABASE_URL）要設成使用者層級的環境變數，常駐的行程才讀得到")


@service_app.command("uninstall")
def service_uninstall() -> None:
    """停止並移除背景常駐。"""
    from fileatlas.platform import service

    plat = _service_platform()
    try:
        removed = {"windows": service.windows_uninstall, "macos": service.launchd_uninstall,
                   "linux": service.systemd_uninstall}[plat]()
    except service.ServiceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo("已移除背景常駐" if removed else "沒有安裝背景常駐")


@service_app.command("status")
def service_status() -> None:
    """顯示背景常駐是否安裝、目前狀態。沒有安裝時結束代碼為 3。"""
    from fileatlas.platform import service

    plat = _service_platform()
    state = {"windows": service.windows_state, "macos": service.launchd_state, "linux": service.systemd_state}[plat]()
    if state is None:
        typer.echo("沒有安裝背景常駐")
        raise typer.Exit(3)
    if plat == "windows":
        typer.echo(f"排程工作「{service.TASK_NAME}」：{state}")
        typer.echo(f"日誌：{service.log_path()}")
    elif plat == "macos":
        typer.echo(f"LaunchAgent {service.AGENT_LABEL}：{state}")
        typer.echo(f"日誌：{service.log_path()}")
    else:
        typer.echo(f"systemd 使用者服務 {service.UNIT_NAME}：{state}")
        typer.echo(f"日誌：journalctl --user -u {service.UNIT_NAME}")
