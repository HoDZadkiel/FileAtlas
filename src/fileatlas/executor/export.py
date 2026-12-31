"""把 observe 模式的 Plan 匯出成使用者自行執行的腳本（PowerShell / POSIX sh）。

腳本的每一步：先確認來源未變更（檔案比對大小與修改時間）、目的地不存在、中間的資料夾都不是連結
→ 執行 → 任何一步失敗就停止。
不覆寫任何檔案；「移除」是搬進 <root>/<quarantine_dir>/<plan_id>/（預設 .fileatlasdelete），不會真正刪除；
「取代」是先把目的地的舊檔搬進隔離區，再搬入新檔。
每一步的路徑都相對於腳本開頭的根目錄，以單引號字串輸出並跳脫，一行一個；看不見、會改變顯示的字元寫成代碼
（ps1：[char]0x202E；sh：以 printf 定義的變數 fa_U202E），所以檢查時看到的就是會執行的。
agent 提供的文字只會出現在註解與進度訊息中，且已轉成看得見的字元。
指定 root 時以它取代 target 根目錄（例如在容器內匯出、到主機上執行）；ps1 以 Windows 路徑、sh 以 POSIX 路徑組合。
"""

from __future__ import annotations

import ntpath
import os
import posixpath
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from fileatlas.config import TargetConfig
from fileatlas.executor.paths import components, own_files, own_path_conflict, sensitive_on_disk
from fileatlas.platform.fs import IS_WINDOWS, to_os_path
from fileatlas.platform.names import restore_name
from fileatlas.services.plan_admin import PlanStateError, check_preconditions, get_plan
from fileatlas.services.shaping import hidden_chars, visible, wrap_cells
from fileatlas.store.models import Entry, PlanOp, ScanTarget
from fileatlas.store.targets import target_config
from fileatlas.surveyor.rules import Rules

DOTNET_EPOCH_TICKS = 621_355_968_000_000_000
NT_BAD_CHARS = set('\\/:*?"<>|')
COMMENT_CELLS = 74  # 80 欄的終端機也不會自己折行，每一行都看得到開頭的 #


@dataclass(frozen=True, slots=True)
class Step:
    seq: int
    op: str
    kind: str
    src: str | None  # 相對於根目錄，以該腳本格式的分隔字元組合
    dst: str
    size: int | None
    mtime_ns: int | None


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


def _nt_root(root: str) -> str:
    """加上 \\\\?\\ 前綴：路徑可超過 260 字元，結尾的句點與空白也不會被 Windows 去掉而指到另一個項目。"""
    root = root.rstrip("\\")
    if root.startswith("\\\\?\\"):
        return root
    return "\\\\?\\UNC\\" + root[2:] if root.startswith("\\\\") else "\\\\?\\" + root


def _sensitive_problems(s: Session, target: ScanTarget, ops: list[PlanOp], cfg: TargetConfig) -> list[str]:
    """敏感檔不能成為操作對象（D14）。提出 Plan 之後規則或檔案可能已改變，而腳本不經過 Executor 的檢查，
    所以匯出時以目前的規則、索引與磁碟再確認一次。"""
    rules = Rules(cfg, target.case_sensitive)
    problems = []
    for op in ops:
        for e in filter(None, (s.get(Entry, i) for i in (op.entry_id, op.replace_entry_id) if i is not None)):
            if e.is_sensitive or rules.evaluate(e.rel_path, e.kind).sensitive:
                problems.append(f"#{op.seq} 敏感檔不能被操作：{e.rel_path}")
            elif e.kind == "dir":
                # 先加前綴再組合：反過來會先去掉名稱結尾的句點與空白
                path = os.path.join(to_os_path(target.root_path), *components(s, target.id, e.rel_path))
                try:
                    found = sensitive_on_disk(rules, e.rel_path, path)
                except OSError as exc:
                    problems.append(f"#{op.seq} 資料夾底下有讀不到的項目，無法確認是否有敏感檔：{e.rel_path}"
                                    f"（{exc.strerror or type(exc).__name__}）")
                    continue
                if found:
                    problems.append(f"#{op.seq} 資料夾內有敏感檔，不能操作：{found}")
    return problems


def _own_problems(s: Session, target: ScanTarget, ops: list[PlanOp], own: list[str]) -> list[str]:
    """FileAtlas 自己的設定檔、資料庫與所在的資料夾不能操作：只有 Executor 會檢查，腳本不經過它。"""
    root = to_os_path(target.root_path)
    return [f"#{op.seq} 這是 FileAtlas 自己的檔案，或是包含、存放它們的資料夾，不能操作：{rel}"
            for op in ops for rel in (op.src_rel_path, op.dst_rel_path)
            if rel and own_path_conflict(os.path.join(root, *components(s, target.id, rel)), own)]


def build_steps(
    s: Session, plan_id: int, fmt: str, cfg: TargetConfig | None = None, own: list[str] | None = None,
) -> tuple[list[Step], object, ScanTarget]:
    plan, target, ops = get_plan(s, plan_id)
    if plan.status != "suggested":
        raise PlanStateError(f"只有 observe 模式的 Plan（suggested）可以匯出；plan {plan_id} 為 {plan.status}")
    problems = check_preconditions(s, target, ops)
    problems += [p for p in _sensitive_problems(s, target, ops, cfg or target_config(target)) if p not in problems]
    problems += _own_problems(s, target, ops, own_files(s.get_bind().url) if own is None else own)
    if problems:
        raise PlanStateError("索引與 Plan 不符，請重新掃描並讓 agent 重新提出：\n" + "\n".join(problems))

    def join(parts: list[str]) -> str:
        if fmt == "sh":
            try:
                "/".join(parts).encode("utf-8", "surrogateescape")
            except UnicodeEncodeError as exc:
                raise PlanStateError(f"名稱無法以 UTF-8 表示，無法產生 sh 腳本：{visible('/'.join(parts))}") from exc
            return "/".join(parts)
        for name in parts:
            if not IS_WINDOWS and any(unicodedata.category(c) == "Cs" for c in name):
                raise PlanStateError(f"名稱不是合法的 UTF-8，無法產生 PowerShell 腳本；請改用 --format sh：{visible(name)}")
            if any(c in NT_BAD_CHARS or ord(c) < 32 for c in name):
                raise PlanStateError(
                    f"名稱含 Windows 不允許的字元（\\ / : * ? \" < > | 或控制字元），無法產生 PowerShell 腳本；"
                    f"請改用 --format sh：{visible(name)}")
        return "\\".join(parts)

    qdir = [*target_config(target).quarantine_dir.split("/"), str(plan.id)]
    steps = []
    for op in ops:
        if op.replace_entry_id is not None:  # 取代：先把目的地的舊檔搬進隔離區
            old = components(s, target.id, s.get(Entry, op.replace_entry_id).rel_path)  # 大小寫可能與目的地不同
            steps.append(Step(op.seq, "replace", "file", join(old), join([*qdir, *old]), op.replace_size, op.replace_mtime_ns))
        src = components(s, target.id, op.src_rel_path) if op.src_rel_path else None
        if op.op == "remove":
            dst = [*qdir, *src]
        elif op.op == "move":
            e = s.get(Entry, op.entry_id)
            parent = op.dst_rel_path.rpartition("/")[0]
            dst = [*components(s, target.id, parent), restore_name(e.name, e.name_raw)]
        else:  # mkdir / rename：最後一段是新名稱
            parent, _, new = op.dst_rel_path.rpartition("/")
            dst = [*components(s, target.id, parent), new]
        steps.append(Step(op.seq, op.op, op.kind, join(src) if src else None, join(dst), op.expect_size, op.expect_mtime_ns))
    return steps, plan, target


def _one_line(text: str | None) -> str:
    return visible(" ".join((text or "").split())[:300])


def _header(plan, target, root: str, replaced: bool) -> list[str]:  # noqa: ANN001
    now = datetime.now().isoformat(timespec="seconds")
    lines = [
        f"FileAtlas plan {plan.id}：{_one_line(plan.title)}",
        f"理由：{_one_line(plan.rationale)}",
        f"target：{target.name}（{visible(target.root_path)}）｜產生時間：{now}",
        *([f"根目錄已以 {visible(root)} 取代；請確認它與上面的 target 是同一個資料夾。"] if replaced else []),
        "這份腳本來自 observe 模式的建議，FileAtlas 不會自動執行。請逐行檢查後再自行執行。",
        "每一步都會先確認來源未變更、目的地不存在、中間沒有連結；任何一步失敗就停止，不會覆寫任何檔案。",
        f"「移除」與「取代」的舊檔會搬到 {visible(target_config(target).quarantine_dir)}/{plan.id}/，不會真正刪除；"
        "確認無誤後可自行清除該資料夾。",
    ]
    return [("#   " if i else "# ") + row for line in lines for i, row in enumerate(wrap_cells(line, COMMENT_CELLS))]


def _progress(st: Step, total: int) -> str:
    dst = "" if st.op == "mkdir" else f" → {visible(st.dst)}"
    return f"[{st.seq}/{total}] {st.op}：{visible(st.dst if st.op == 'mkdir' else st.src)}{dst}"


def _literal(text: str, plain, code) -> str:  # noqa: ANN001
    """text 的字面值：能照原樣顯示的部分交給 plain，其他字元逐一交給 code。回傳各段的清單。"""
    hidden = hidden_chars(text)
    out, run = [], ""
    for i, c in enumerate(text):
        if i not in hidden:
            run += c
            continue
        if run:
            out.append(plain(run))
        out.append(code(c))
        run = ""
    return [*out, plain(run)] if run or not out else out


# ---- PowerShell -------------------------------------------------------------


def _ps_quote(s: str) -> str:
    # PowerShell 把 U+2018～U+201B 也當成單引號；每個都要重複一次，否則檔名能結束字串並執行其中的指令
    return "'" + re.sub("(['\u2018-\u201b])", r"\1\1", s) + "'"


def _ps_char(c: str) -> str:
    units = c.encode("utf-16-be", "surrogatepass")
    return " + ".join(f"[char]0x{units[i]:02X}{units[i + 1]:02X}" for i in range(0, len(units), 2))


def _ps(s: str) -> str:
    parts = _literal(s, _ps_quote, _ps_char)
    if parts[0].startswith("["):  # 開頭要是字串，+ 才會是串接
        parts.insert(0, "''")
    return " + ".join(parts)


PS_PRELUDE = r"""$ErrorActionPreference = 'Stop'
# 取得項目本身的屬性與連結種類，不會跟隨連結
Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
public static class FaNative {
  [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
  struct FindData {
    public uint Attributes, C1, C2, A1, A2, W1, W2, SizeHigh, SizeLow, Tag, Reserved;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string Name;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 14)] public string ShortName;
  }
  [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
  static extern IntPtr FindFirstFileW(string path, out FindData data);
  [DllImport("kernel32.dll")]
  static extern bool FindClose(IntPtr handle);
  // absent、link、dir 或 file。雲端同步的虛擬檔案也是 reparse point，但不會指到別處，不算連結
  public static string Kind(string path) {
    FindData d;
    IntPtr h = FindFirstFileW(path, out d);
    if (h == new IntPtr(-1)) {
      int code = Marshal.GetLastWin32Error();
      if (code == 2 || code == 3) return "absent";
      throw new Win32Exception(code);
    }
    FindClose(h);
    if ((d.Attributes & 0x400) != 0 && (d.Tag & 0x20000000) != 0) return "link";
    return (d.Attributes & 0x10) != 0 ? "dir" : "file";
  }
}
'@
# 逐層確認上層資料夾都是真正的資料夾：經由連結會動到根目錄以外的檔案。$create：補建缺少的資料夾
function Assert-FaParents([string]$rel, [bool]$create) {
  $p = $FaRoot
  $names = $rel.Split('\')
  for ($i = 0; $i -lt $names.Length - 1; $i++) {
    $p += '\' + $names[$i]
    $k = [FaNative]::Kind($p)
    if ($k -eq 'absent' -and $create) {
      [void][System.IO.Directory]::CreateDirectory($p)
      $k = [FaNative]::Kind($p)
    }
    if ($k -eq 'link') { throw '路徑中間有連結，拒絕執行' }
    if ($k -ne 'dir') { throw '上層資料夾不存在' }
  }
}
function Assert-FaSource([string]$rel, [string]$kind, [long]$size, [long]$ticks) {
  Assert-FaParents $rel $false
  $k = [FaNative]::Kind("$FaRoot\$rel")
  if ($k -eq 'absent') { throw '來源不存在' }
  if ($k -ne $kind) { throw '來源的類型已改變' }
  if ($kind -ne 'file') { return }
  $i = New-Object System.IO.FileInfo("$FaRoot\$rel")
  if ($i.Length -ne $size) { throw '來源大小已變更' }
  if ($i.LastWriteTimeUtc.Ticks -ne $ticks) { throw '來源修改時間已變更' }
}
function Assert-FaAbsent([string]$rel) {
  if ([FaNative]::Kind("$FaRoot\$rel") -ne 'absent') { throw '目的地已存在' }
}
function New-FaFolder([string]$rel) {
  Assert-FaParents $rel $false
  Assert-FaAbsent $rel
  [void][System.IO.Directory]::CreateDirectory("$FaRoot\$rel")
}
function Move-FaItem([string]$src, [string]$dst, [string]$kind, [bool]$create) {
  Assert-FaParents $dst $create
  Assert-FaAbsent $dst
  Assert-FaParents $src $false
  if ([FaNative]::Kind("$FaRoot\$src") -ne $kind) { throw '來源的類型已改變' }
  # 連結：搬移連結本身，不跟隨；指向資料夾的連結要用搬移資料夾的函式
  $folder = $kind -eq 'dir'
  if ($kind -eq 'link') {
    $folder = ([System.IO.File]::GetAttributes("$FaRoot\$src") -band [System.IO.FileAttributes]::Directory) -ne 0
  }
  try {
    if ($folder) { [System.IO.Directory]::Move("$FaRoot\$src", "$FaRoot\$dst") }
    else { [System.IO.File]::Move("$FaRoot\$src", "$FaRoot\$dst") }
  } catch {  # 訊息可能帶有檔名，先去掉看不見的字元再顯示
    throw ('搬移失敗：' + ($_.Exception.GetBaseException().Message -replace '[\p{Cc}\p{Cf}]', '?'))
  }
}
if (-not [System.IO.Directory]::Exists("$FaRoot\")) { throw '根目錄不存在' }
"""


def _ps_steps(steps: list[Step]) -> list[str]:
    out = []
    for st in steps:
        out += ["", f"Write-Host {_ps_quote(_progress(st, len(steps)))}"]
        if st.op == "mkdir":
            out += [f"$dst = {_ps(st.dst)}", "New-FaFolder $dst"]
            continue
        size = st.size if st.size is not None else -1
        ticks = st.mtime_ns // 100 + DOTNET_EPOCH_TICKS if st.mtime_ns is not None else -1
        create = "$true" if st.op in ("remove", "replace") else "$false"
        kind = "link" if st.kind == "symlink" else st.kind  # [FaNative]::Kind 的名稱
        out += [f"$src = {_ps(st.src)}", f"$dst = {_ps(st.dst)}", f"Assert-FaSource $src '{kind}' {size} {ticks}"]
        if st.src.lower() == st.dst.lower():  # 只改大小寫：經由暫存名稱兩段式改名
            out += [f"$tmp = $dst + '.fa-tmp-{st.seq}'",
                    f"Move-FaItem $src $tmp '{kind}' $false", f"Move-FaItem $tmp $dst '{kind}' $false"]
        else:
            out.append(f"Move-FaItem $src $dst '{kind}' {create}")
    return out


# ---- POSIX sh ---------------------------------------------------------------


def _sh_quote(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def _sh_var(c: str) -> str:
    return f"fa_U{ord(c):04X}"


def _sh(s: str) -> str:
    return "".join(_literal(s, _sh_quote, lambda c: f'"${_sh_var(c)}"'))


def _sh_chars(texts: list[str]) -> list[str]:
    """路徑中看不見的字元各定義成一個變數。POSIX 檔名可能含非 UTF-8 位元組：surrogateescape 會還原成原本的位元組。"""
    out = []
    for c in sorted({t[i] for t in texts for i in hidden_chars(t)}):
        octal = "".join(f"\\{b:03o}" for b in c.encode("utf-8", "surrogateescape"))
        # $( ) 會去掉結尾的換行，所以多加一個字再去掉
        var = _sh_var(c)
        out.append(f"{var}=$(printf '\\012_'); {var}=${{{var}%_}}" if c == "\n" else f"{var}=$(printf '{octal}')")
    return ["# 路徑中看不見或會改變顯示的字元", *out] if out else []


SH_PRELUDE = r"""set -eu
fa_fail() { printf 'FileAtlas：%s\n' "$*" >&2; exit 1; }
# 執行指令；錯誤訊息可能帶有檔名，先去掉控制字元再顯示
fa_run() { fa_msg=$("$@" 2>&1) || fa_fail "$(printf '%s' "$fa_msg" | LC_ALL=C tr -d '\000-\037\177')"; }
fa_size() { stat -c %s -- "./$1" 2>/dev/null || stat -f %z "./$1" 2>/dev/null; }
fa_mtime() { stat -c %Y -- "./$1" 2>/dev/null || stat -f %m "./$1" 2>/dev/null; }
# 不用 mkdir -m：不能改權限的地方（Git Bash、部分網路磁碟）會回報失敗。由 fa_run 在 subshell 執行，umask 不影響其他步驟
fa_private_dir() { umask 077; mkdir -- "$1" && { chmod 700 "$1" 2>/dev/null || :; }; }
# 逐層確認上層資料夾都是真正的資料夾：經由連結會動到根目錄以外的檔案。$2 為 create 時補建缺少的資料夾
# （隔離區用；只有自己能進入，免得原本靠上層資料夾權限保護的檔案變成別人也讀得到）
fa_parents() {
  fa_dir=.
  fa_rest=$1
  while :; do
    case $fa_rest in */*) ;; *) return 0 ;; esac
    fa_dir=$fa_dir/${fa_rest%%/*}
    fa_rest=${fa_rest#*/}
    [ ! -L "$fa_dir" ] || fa_fail '路徑中間有連結，拒絕執行'
    if [ ! -d "$fa_dir" ]; then
      [ "$2" = create ] || fa_fail '上層資料夾不存在'
      fa_run fa_private_dir "$fa_dir"
    fi
  done
}
fa_kind() {
  if [ -L "./$1" ]; then  # 連結：只搬移連結本身
    [ "$2" = symlink ] || fa_fail '來源的類型已改變'
    return 0
  fi
  [ -e "./$1" ] || fa_fail '來源不存在'
  if [ "$2" = dir ]; then [ -d "./$1" ] || fa_fail '來源的類型已改變'
  else [ "$2" = file ] && [ -f "./$1" ] || fa_fail '來源的類型已改變'; fi
}
fa_source() {
  fa_parents "$1" ''
  fa_kind "$1" "$2"
  [ "$2" = file ] || return 0
  [ "$(fa_size "$1")" = "$3" ] || fa_fail '來源大小已變更'
  [ "$(fa_mtime "$1")" = "$4" ] || fa_fail '來源修改時間已變更'
}
fa_absent() { if [ -e "./$1" ] || [ -L "./$1" ]; then fa_fail '目的地已存在'; fi; }
fa_mkdir() { fa_parents "$1" ''; fa_absent "$1"; fa_run mkdir -- "./$1"; }
# -n：不覆寫；-T（GNU、BusyBox）：目的地剛好變成資料夾時，不會搬到它裡面
fa_mv=-n
case $(mv --help 2>&1 || :) in *' -T'*) fa_mv=-nT ;; esac
fa_move() {
  fa_parents "$2" "$4"
  fa_absent "$2"
  fa_parents "$1" ''
  fa_kind "$1" "$3"
  fa_run mv "$fa_mv" -- "./$1" "./$2"
  if [ -e "./$1" ] || [ -L "./$1" ]; then fa_fail '沒有搬移：目的地剛好出現了同名的項目'; fi
  fa_kind "$2" "$3"
}
cd -P -- "$fa_root" || fa_fail '無法進入根目錄'
"""


def _sh_steps(steps: list[Step]) -> list[str]:
    out = []
    for st in steps:
        out += ["", f"printf '%s\\n' {_sh_quote(_progress(st, len(steps)))}"]
        if st.op == "mkdir":
            out += [f"dst={_sh(st.dst)}", 'fa_mkdir "$dst"']
            continue
        size = st.size if st.size is not None else "-"
        mtime = st.mtime_ns // 1_000_000_000 if st.mtime_ns is not None else "-"
        create = "create" if st.op in ("remove", "replace") else "''"
        out += [f"src={_sh(st.src)}", f"dst={_sh(st.dst)}", f'fa_source "$src" {st.kind} {size} {mtime}']
        if st.src.lower() == st.dst.lower() and st.src != st.dst:
            out += [f"tmp=$dst.fa-tmp-{st.seq}",
                    f'fa_move "$src" "$tmp" {st.kind} \'\'', f'fa_move "$tmp" "$dst" {st.kind} \'\'']
        else:
            out.append(f'fa_move "$src" "$dst" {st.kind} {create}')
    return out


def export_script(s: Session, plan_id: int, fmt: str, root: str | None = None, cfg: TargetConfig | None = None,
                  own: list[str] | None = None) -> bytes:
    """cfg：判斷敏感檔用的設定（CLI 傳入 YAML 的內容）；省略時用 DB 中的副本。
    own：FileAtlas 自己的檔案（paths.own_paths）；省略時不含設定檔的位置。"""
    if fmt not in ("ps1", "sh"):
        raise PlanStateError("format 需為 ps1 或 sh")
    if root is not None:
        root = override_root(root, fmt)
    steps, plan, target = build_steps(s, plan_id, fmt, cfg, own)
    base = root or target.root_path
    header = _header(plan, target, base, replaced=root is not None)
    if fmt == "ps1":
        if not ntpath.splitdrive(base)[0]:
            raise PlanStateError(f"PowerShell 腳本需要 Windows 路徑，請以 --root 指定這個資料夾在 Windows 上的位置：{base}")
        lines = [*header, f"$FaRoot = {_ps(_nt_root(ntpath.normpath(base)))}", PS_PRELUDE, *_ps_steps(steps),
                 "Write-Host '完成'", ""]
        # Windows PowerShell 5.1 需要 BOM 才會以 UTF-8 讀取
        return "\n".join(lines).replace("\n", "\r\n").encode("utf-8-sig")
    if IS_WINDOWS and root is None:  # Windows 上的 sh（Git Bash）
        base = base.replace("\\", "/")
    chars = _sh_chars([base, *(p for st in steps for p in (st.src, st.dst) if p)])
    lines = ["#!/bin/sh", *header, *chars, f"fa_root={_sh(base)}", SH_PRELUDE, *_sh_steps(steps), "printf '%s\\n' '完成'", ""]
    return "\n".join(lines).encode("utf-8")
