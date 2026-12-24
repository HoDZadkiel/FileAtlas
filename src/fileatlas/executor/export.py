"""把 observe 模式的 Plan 匯出成使用者自行執行的腳本（PowerShell / POSIX sh）。

腳本的每一步：先確認來源未變更（檔案比對大小與修改時間）、目的地不存在 → 執行 → 任何一步失敗就停止。
不覆寫任何檔案；「移除」是搬進 <root>/<quarantine_dir>/<plan_id>/（預設 .fileatlasdelete），不會真正刪除；
「取代」是先把目的地的舊檔搬進隔離區，再搬入新檔。
所有路徑都以單引號字串輸出並跳脫；agent 提供的文字只會出現在註解中，且已移除換行。
指定 root 時以它取代 target 根目錄（例如在容器內匯出、到主機上執行）；ps1 以 Windows 路徑、sh 以 POSIX 路徑組合。
"""

from __future__ import annotations

import ntpath
import os
import posixpath
import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from fileatlas.executor.paths import absolute, components
from fileatlas.platform.names import restore_name
from fileatlas.services.plan_admin import PlanStateError, check_preconditions, get_plan
from fileatlas.store.models import Entry
from fileatlas.store.targets import target_config

DOTNET_EPOCH_TICKS = 621_355_968_000_000_000


@dataclass(frozen=True, slots=True)
class Step:
    seq: int
    op: str
    kind: str
    src: str | None
    dst: str
    dst_parent: str
    size: int | None
    mtime_ns: int | None


def _long_nt(path: str) -> str:
    # Windows PowerShell 5.1（.NET Framework）超過 260 字元需要 \\?\ 前綴
    if len(path) <= 240 or path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def override_root(root: str, fmt: str) -> str:
    """檢查並正規化取代用的根目錄：必須是該腳本格式的絕對路徑，不得含控制字元。"""
    pm = ntpath if fmt == "ps1" else posixpath
    if any(ord(c) < 32 or ord(c) == 127 for c in root):
        raise PlanStateError("--root 不得含控制字元")
    norm = pm.normpath(root.strip())
    if not pm.isabs(norm) or (pm is ntpath and not ntpath.splitdrive(norm)[0]):
        kind = "Windows 絕對路徑（如 D:\\photos 或 \\\\nas\\photos）" if pm is ntpath else "POSIX 絕對路徑（如 /srv/photos）"
        raise PlanStateError(f"--root 需為 {kind}：{root}")
    return norm


def build_steps(s: Session, plan_id: int, root: str | None = None, fmt: str = "sh") -> tuple[list[Step], object, object]:
    plan, target, ops = get_plan(s, plan_id)
    if plan.status != "suggested":
        raise PlanStateError(f"只有 observe 模式的 Plan（suggested）可以匯出；plan {plan_id} 為 {plan.status}")
    problems = check_preconditions(s, target, ops)
    if problems:
        raise PlanStateError("索引與 Plan 不符，請重新掃描並讓 agent 重新提出：\n" + "\n".join(problems))
    if root is None:
        root, dirname = target.root_path, os.path.dirname

        def absolute_(parts: list[str]) -> str:
            return absolute(root, parts)
    else:
        pm = ntpath if fmt == "ps1" else posixpath
        dirname = pm.dirname

        def absolute_(parts: list[str]) -> str:
            path = pm.join(root, *parts)
            return _long_nt(path) if pm is ntpath else path

    qdir = target_config(target).quarantine_dir.split("/")
    steps = []
    for op in ops:
        if op.replace_entry_id is not None:  # 取代：先把目的地的舊檔搬進隔離區
            old = absolute_(components(s, target.id, op.dst_rel_path))
            q = absolute_([*qdir, str(plan.id), *components(s, target.id, op.dst_rel_path)])
            steps.append(Step(op.seq, "replace", "file", old, q, dirname(q), op.replace_size, op.replace_mtime_ns))
        src = absolute_(components(s, target.id, op.src_rel_path)) if op.src_rel_path else None
        if op.op == "remove":
            dst = absolute_([*qdir, str(plan.id), *components(s, target.id, op.src_rel_path)])
        elif op.op == "move":
            e = s.get(Entry, op.entry_id)
            parent = op.dst_rel_path.rpartition("/")[0]
            dst = absolute_([*components(s, target.id, parent), restore_name(e.name, e.name_raw)])
        else:  # mkdir / rename：最後一段是新名稱
            parent, _, new = op.dst_rel_path.rpartition("/")
            dst = absolute_([*components(s, target.id, parent), new])
        steps.append(Step(op.seq, op.op, op.kind, src, dst, dirname(dst), op.expect_size, op.expect_mtime_ns))
    return steps, plan, target


def _one_line(text: str | None) -> str:
    return " ".join((text or "").split())[:300]


def _header(plan, target, comment: str, root: str | None) -> list[str]:  # noqa: ANN001
    now = datetime.now().isoformat(timespec="seconds")
    replaced = [f"{comment} 根目錄已以 {_one_line(root)} 取代；請確認它與上面的 target 是同一個資料夾。"] if root else []
    return [
        f"{comment} FileAtlas plan {plan.id}：{_one_line(plan.title)}",
        f"{comment} 理由：{_one_line(plan.rationale)}",
        f"{comment} target：{target.name}（{_one_line(target.root_path)}）｜產生時間：{now}",
        *replaced,
        f"{comment} 這份腳本來自 observe 模式的建議，FileAtlas 不會自動執行。請逐行檢查後再自行執行。",
        f"{comment} 每一步都會先確認來源未變更、目的地不存在；任何一步失敗就停止，不會覆寫任何檔案。",
        f"{comment} 「移除」與「取代」的舊檔會搬到 {target_config(target).quarantine_dir}/{plan.id}/，不會真正刪除；確認無誤後可自行清除該資料夾。",
    ]


# ---- PowerShell -------------------------------------------------------------


def _ps(s: str) -> str:
    # PowerShell 把 U+2018～U+201B 也當成單引號；每個都要重複一次，否則檔名能結束字串並執行其中的指令
    return "'" + re.sub("(['\u2018-\u201b])", r"\1\1", s) + "'"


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
        if st.op in ("remove", "replace"):
            out.append(f"[void][System.IO.Directory]::CreateDirectory({_ps(st.dst_parent)})")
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
        if st.op in ("remove", "replace"):
            out.append(f"mkdir -p -- {_sh(st.dst_parent)}")
        if st.src.lower() == st.dst.lower() and st.src != st.dst:
            tmp = f"{st.dst}.fa-tmp-{st.seq}"
            out.append(f"fa_move {_sh(st.src)} {_sh(tmp)}")
            out.append(f"fa_move {_sh(tmp)} {_sh(st.dst)}")
        else:
            out.append(f"fa_move {_sh(st.src)} {_sh(st.dst)}")
    return out


def export_script(s: Session, plan_id: int, fmt: str, root: str | None = None) -> bytes:
    if fmt not in ("ps1", "sh"):
        raise PlanStateError("format 需為 ps1 或 sh")
    if root is not None:
        root = override_root(root, fmt)
    steps, plan, target = build_steps(s, plan_id, root, fmt)
    if fmt == "ps1":
        lines = [*_header(plan, target, "#", root), PS_PRELUDE, *_ps_steps(steps), "Write-Host '完成'", ""]
        try:
            # Windows PowerShell 5.1 需要 BOM 才會以 UTF-8 讀取
            return "\n".join(lines).replace("\n", "\r\n").encode("utf-8-sig")
        except UnicodeEncodeError as exc:
            raise PlanStateError("Plan 中有無法以 UTF-8 表示的檔名，無法產生 PowerShell 腳本") from exc
    lines = ["#!/bin/sh", *_header(plan, target, "#", root), SH_PRELUDE, *_sh_steps(steps), "echo '完成'", ""]
    # POSIX 檔名可能含非 UTF-8 位元組：surrogateescape 會原樣寫回
    return "\n".join(lines).encode("utf-8", "surrogateescape")
