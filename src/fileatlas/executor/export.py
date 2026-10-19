"""把 observe 模式的 Plan 匯出成使用者自行執行的腳本（PowerShell / POSIX sh）。

腳本的每一步：先確認來源未變更（檔案比對大小與修改時間）、目的地不存在 → 執行 → 任何一步失敗就停止。
不覆寫任何檔案；「移除」是搬進 <root>/.fileatlas-quarantine/<plan_id>/，不會真正刪除。
所有路徑都以單引號字串輸出並跳脫；agent 提供的文字只會出現在註解中，且已移除換行。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from fileatlas.config import QUARANTINE_DIR
from fileatlas.executor.paths import absolute, components
from fileatlas.platform.names import restore_name
from fileatlas.services.plan_admin import PlanStateError, check_preconditions, get_plan
from fileatlas.store.models import Entry

DOTNET_EPOCH_TICKS = 621_355_968_000_000_000


@dataclass(frozen=True, slots=True)
class Step:
    seq: int
    op: str
    kind: str
    src: str | None
    dst: str
    size: int | None
    mtime_ns: int | None


def build_steps(s: Session, plan_id: int) -> tuple[list[Step], object, object]:
    plan, target, ops = get_plan(s, plan_id)
    if plan.status != "suggested":
        raise PlanStateError(f"只有 observe 模式的 Plan（suggested）可以匯出；plan {plan_id} 為 {plan.status}")
    problems = check_preconditions(s, target, ops)
    if problems:
        raise PlanStateError("索引已與 Plan 建立時不同，請重新掃描並讓 agent 重新提出：\n" + "\n".join(problems))
    root = target.root_path
    steps = []
    for op in ops:
        src = absolute(root, components(s, target.id, op.src_rel_path)) if op.src_rel_path else None
        if op.op == "remove":
            dst = absolute(root, [QUARANTINE_DIR, str(plan.id), *components(s, target.id, op.src_rel_path)])
        elif op.op == "move":
            e = s.get(Entry, op.entry_id)
            parent = op.dst_rel_path.rpartition("/")[0]
            dst = absolute(root, [*components(s, target.id, parent), restore_name(e.name, e.name_raw)])
        else:  # mkdir / rename：最後一段是新名稱
            parent, _, new = op.dst_rel_path.rpartition("/")
            dst = absolute(root, [*components(s, target.id, parent), new])
        steps.append(Step(op.seq, op.op, op.kind, src, dst, op.expect_size, op.expect_mtime_ns))
    return steps, plan, target


def _one_line(text: str | None) -> str:
    return " ".join((text or "").split())[:300]


def _header(plan, target, comment: str) -> list[str]:  # noqa: ANN001
    now = datetime.now().isoformat(timespec="seconds")
    return [
        f"{comment} FileAtlas plan {plan.id}：{_one_line(plan.title)}",
        f"{comment} 理由：{_one_line(plan.rationale)}",
        f"{comment} target：{target.name}（{_one_line(target.root_path)}）｜產生時間：{now}",
        f"{comment} 這份腳本來自 observe 模式的建議，FileAtlas 不會自動執行。請逐行檢查後再自行執行。",
        f"{comment} 每一步都會先確認來源未變更、目的地不存在；任何一步失敗就停止，不會覆寫任何檔案。",
        f"{comment} 「移除」是搬到 {QUARANTINE_DIR}/{plan.id}/，不會真正刪除；確認無誤後可自行清除該資料夾。",
    ]


# ---- PowerShell -------------------------------------------------------------


def _ps(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


PS_PRELUDE = r"""$ErrorActionPreference = 'Stop'
function Get-FaItem([string]$p) {
  if ([System.IO.Directory]::Exists($p)) { return New-Object System.IO.DirectoryInfo($p) }
  if ([System.IO.File]::Exists($p)) { return New-Object System.IO.FileInfo($p) }
  return $null
}
function Assert-FaSource([string]$p, [string]$kind, [long]$size, [long]$ticks) {
  $i = Get-FaItem $p
  if ($null -eq $i) { throw "來源不存在：$p" }
  if ($kind -eq 'dir') { if (-not ($i -is [System.IO.DirectoryInfo])) { throw "來源不是資料夾：$p" }; return }
  if (-not ($i -is [System.IO.FileInfo])) { throw "來源不是檔案：$p" }
  if ($i.Length -ne $size) { throw "來源大小已變更：$p" }
  if ($i.LastWriteTimeUtc.Ticks -ne $ticks) { throw "來源修改時間已變更：$p" }
}
function Assert-FaAbsent([string]$p) { if ($null -ne (Get-FaItem $p)) { throw "目的地已存在：$p" } }
function Move-FaItem([string]$src, [string]$dst, [string]$kind) {
  Assert-FaAbsent $dst
  if ($kind -eq 'dir') { [System.IO.Directory]::Move($src, $dst) } else { [System.IO.File]::Move($src, $dst) }
}
"""


def _ps_steps(steps: list[Step]) -> list[str]:
    out = []
    n = len(steps)
    for st in steps:
        out.append(f"Write-Host {_ps(f'[{st.seq}/{n}] {st.op}：{st.dst if st.op == "mkdir" else st.src}')}")
        if st.op == "mkdir":
            out.append(f"Assert-FaAbsent {_ps(st.dst)}; [void][System.IO.Directory]::CreateDirectory({_ps(st.dst)})")
            continue
        size = st.size if st.size is not None else -1
        ticks = st.mtime_ns // 100 + DOTNET_EPOCH_TICKS if st.mtime_ns is not None else -1
        out.append(f"Assert-FaSource {_ps(st.src)} {_ps(st.kind)} {size} {ticks}")
        if st.op == "remove":
            out.append(f"[void][System.IO.Directory]::CreateDirectory({_ps(os.path.dirname(st.dst))})")
        if st.src.lower() == st.dst.lower():  # 只改大小寫：經由暫存名稱兩段式改名
            tmp = f"{st.dst}.fa-tmp-{st.seq}"
            out.append(f"Move-FaItem {_ps(st.src)} {_ps(tmp)} {_ps(st.kind)}")
            out.append(f"Move-FaItem {_ps(tmp)} {_ps(st.dst)} {_ps(st.kind)}")
        else:
            out.append(f"Move-FaItem {_ps(st.src)} {_ps(st.dst)} {_ps(st.kind)}")
    return out


# ---- POSIX sh ---------------------------------------------------------------


def _sh(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


SH_PRELUDE = r"""set -eu
fa_fail() { echo "FileAtlas: $*" >&2; exit 1; }
fa_size() { stat -c %s -- "$1" 2>/dev/null || stat -f %z "$1"; }
fa_mtime() { stat -c %Y -- "$1" 2>/dev/null || stat -f %m "$1"; }
fa_source() {
  [ -e "$1" ] || [ -L "$1" ] || fa_fail "來源不存在：$1"
  if [ "$2" = dir ]; then [ -d "$1" ] || fa_fail "來源不是資料夾：$1"; return 0; fi
  [ -f "$1" ] || fa_fail "來源不是檔案：$1"
  [ "$(fa_size "$1")" = "$3" ] || fa_fail "來源大小已變更：$1"
  [ "$(fa_mtime "$1")" = "$4" ] || fa_fail "來源修改時間已變更：$1"
}
fa_absent() { if [ -e "$1" ] || [ -L "$1" ]; then fa_fail "目的地已存在：$1"; fi; }
fa_move() { fa_absent "$2"; mv -- "$1" "$2"; }
"""


def _sh_steps(steps: list[Step]) -> list[str]:
    out = []
    n = len(steps)
    for st in steps:
        out.append(f"echo {_sh(f'[{st.seq}/{n}] {st.op}：{st.dst if st.op == "mkdir" else st.src}')}")
        if st.op == "mkdir":
            out.append(f"fa_absent {_sh(st.dst)}; mkdir -- {_sh(st.dst)}")
            continue
        size = st.size if st.size is not None else "-"
        mtime = st.mtime_ns // 1_000_000_000 if st.mtime_ns is not None else "-"
        out.append(f"fa_source {_sh(st.src)} {st.kind} {size} {mtime}")
        if st.op == "remove":
            out.append(f"mkdir -p -- {_sh(os.path.dirname(st.dst))}")
        if st.src.lower() == st.dst.lower() and st.src != st.dst:
            tmp = f"{st.dst}.fa-tmp-{st.seq}"
            out.append(f"fa_move {_sh(st.src)} {_sh(tmp)}")
            out.append(f"fa_move {_sh(tmp)} {_sh(st.dst)}")
        else:
            out.append(f"fa_move {_sh(st.src)} {_sh(st.dst)}")
    return out


def export_script(s: Session, plan_id: int, fmt: str) -> bytes:
    steps, plan, target = build_steps(s, plan_id)
    if fmt == "ps1":
        lines = [*_header(plan, target, "#"), PS_PRELUDE, *_ps_steps(steps), "Write-Host '完成'", ""]
        try:
            # Windows PowerShell 5.1 需要 BOM 才會以 UTF-8 讀取
            return "\n".join(lines).replace("\n", "\r\n").encode("utf-8-sig")
        except UnicodeEncodeError as exc:
            raise PlanStateError("Plan 中有無法以 UTF-8 表示的檔名，無法產生 PowerShell 腳本") from exc
    if fmt == "sh":
        lines = ["#!/bin/sh", *_header(plan, target, "#"), SH_PRELUDE, *_sh_steps(steps), "echo '完成'", ""]
        # POSIX 檔名可能含非 UTF-8 位元組：surrogateescape 會原樣寫回
        return "\n".join(lines).encode("utf-8", "surrogateescape")
    raise PlanStateError("format 需為 ps1 或 sh")
