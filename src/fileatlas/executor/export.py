"""把 observe 模式的 Plan 匯出成使用者自行執行的腳本（PowerShell / POSIX sh）。

腳本的每一步：先確認來源未變更（檔案比對大小與修改時間）、目的地不存在、中間的資料夾都不是連結
→ 執行 → 任何一步失敗就停止；分兩次搬移的步驟（取代、只改大小寫）第二次失敗時把檔案放回原位。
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
from fileatlas.executor.paths import components, own_files, own_path_conflict, same_content, sensitive_on_disk
from fileatlas.executor.runner import OpFailed, _Context
from fileatlas.platform.fs import IS_WINDOWS, to_os_path
from fileatlas.platform.names import restore_name
from fileatlas.services.plan_admin import PlanStateError, check_preconditions, get_plan, replace_allowed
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
    old: Step | None = None  # 取代：目的地的舊檔移入隔離區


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


def _replace_problems(s: Session, target: ScanTarget, ops: list[PlanOp]) -> list[str]:
    """不在可取代規則內的舊檔只能由內容相同的檔案取代。腳本執行時只比對大小與修改時間，所以匯出時先比對內容。"""
    cfg, problems = target_config(target), []
    root = to_os_path(target.root_path)
    rules = Rules(cfg, target.case_sensitive)
    for op in ops:
        old = s.get(Entry, op.replace_entry_id) if op.replace_entry_id is not None else None
        if old is None or replace_allowed(cfg, rules, old):
            continue
        src, dst = (os.path.join(root, *components(s, target.id, rel)) for rel in (op.src_rel_path, old.rel_path))
        try:
            same = same_content(src, dst, root, cfg.follow_symlinks)
        except OSError as exc:
            problems.append(f"#{op.seq} 無法比對要取代的檔案：{exc}")
            continue
        if not same:
            problems.append(f"#{op.seq} 要被取代的檔案不在可取代規則內，內容也不相同：{op.dst_rel_path}")
    return problems


class _ExportContext(_Context):
    """只用來執行 Executor 自己的檢查；不建立完整的 Settings，因為匯出時可能只有 DB 中的設定。"""

    def __init__(self, s: Session, target: ScanTarget, cfg: TargetConfig) -> None:
        self.s, self.target, self.cfg = s, target, cfg
        self.root = target.root_path
        self.rules = Rules(cfg, target.case_sensitive)


def _check_problems(s: Session, target: ScanTarget, ops: list[PlanOp], cfg: TargetConfig) -> list[str]:
    """與 Executor 執行前相同的檢查：不能搬動隔離目錄或它的上層，資料夾底下的項目是否被排除也不能改變。
    後者要看磁碟：被排除的項目不在索引中。"""
    ctx = _ExportContext(s, target, cfg)
    problems = []
    for op in ops:
        try:
            if op.src_rel_path:
                ctx._check_not_quarantine(op.src_rel_path)
            if op.op != "remove":
                ctx._check_rules(op.dst_rel_path, op.kind, op.src_rel_path, op.src_rel_path and ctx.path(op.src_rel_path))
        except OpFailed as exc:
            problems.append(f"#{op.seq} {exc}")
        except OSError as exc:
            problems.append(f"#{op.seq} 資料夾底下有讀不到的項目，無法確認是否符合排除規則：{op.src_rel_path}"
                            f"（{exc.strerror or type(exc).__name__}）")
    return problems


def build_steps(
    s: Session, plan_id: int, fmt: str, cfg: TargetConfig | None = None, own: list[str] | None = None,
) -> tuple[list[Step], object, ScanTarget]:
    plan, target, ops = get_plan(s, plan_id)
    cfg = cfg or target_config(target)
    if plan.status != "suggested":
        raise PlanStateError(f"只有 observe 模式的 Plan（suggested）可以匯出；plan {plan_id} 為 {plan.status}")
    problems = check_preconditions(s, target, ops)
    problems += [p for p in _sensitive_problems(s, target, ops, cfg) if p not in problems]
    problems += [p for p in _check_problems(s, target, ops, cfg) if p not in problems]
    if not problems:  # 確認可以操作（不是敏感檔、索引相符）之後才讀內容
        problems = _replace_problems(s, target, ops)
    problems += _own_problems(s, target, ops, own_files(s.get_bind().url) if own is None else own)
    if problems:
        raise PlanStateError("索引與 Plan 不符，請重新掃描並讓 agent 重新提出：\n" + "\n".join(problems))

    def join(parts: list[str]) -> str:
        if fmt == "sh":
            # Windows 的落單 surrogate 不是位元組；照 POSIX 的方式輸出會變成另一個合法的名稱
            if IS_WINDOWS and any(unicodedata.category(c) == "Cs" for name in parts for c in name):
                raise PlanStateError(f"名稱無法以 UTF-8 表示，無法產生 sh 腳本；請改用 --format ps1：{visible('/'.join(parts))}")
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

    qdir = [*cfg.quarantine_dir.split("/"), str(plan.id)]
    steps = []
    for op in ops:
        old = None
        if op.replace_entry_id is not None:
            parts = components(s, target.id, s.get(Entry, op.replace_entry_id).rel_path)  # 大小寫可能與目的地不同
            old = Step(op.seq, "replace", "file", join(parts), join([*qdir, *parts]), op.replace_size, op.replace_mtime_ns)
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
        steps.append(Step(op.seq, op.op, op.kind, join(src) if src else None, join(dst), op.expect_size, op.expect_mtime_ns,
                          old))
    return steps, plan, target


def _one_line(text: str | None) -> str:
    return visible(" ".join((text or "").split())[:300])


def _header(plan, target, root: str, replaced: bool, quarantine_dir: str, notes: list[str]) -> list[str]:  # noqa: ANN001
    now = datetime.now().isoformat(timespec="seconds")
    lines = [
        f"FileAtlas plan {plan.id}：{_one_line(plan.title)}",
        f"理由：{_one_line(plan.rationale)}",
        f"target：{target.name}（{visible(target.root_path)}）｜產生時間：{now}",
        *([f"根目錄已以 {visible(root)} 取代；請確認它與上面的 target 是同一個資料夾。"] if replaced else []),
        "這份腳本來自 observe 模式的建議，FileAtlas 不會自動執行。請逐行檢查後再自行執行。",
        "每一步都會先確認來源未變更、目的地不存在、中間沒有連結；任何一步失敗就停止，不會覆寫任何檔案。",
        f"「移除」與「取代」的舊檔會搬到 {visible(quarantine_dir)}/{plan.id}/，不會真正刪除；"
        "確認無誤後可自行清除該資料夾。",
        *notes,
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
# 每一層資料夾都從已開啟的上一層開啟，不跟隨連結，並持有到操作結束：持有期間不能改名、刪除，
# 所以檢查過的就是實際操作的。搬移也以開啟的來源與目的資料夾進行，不再經過完整路徑
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Runtime.InteropServices;
public static class FaNative {
  [StructLayout(LayoutKind.Sequential)]
  struct UnicodeString { public ushort Length, MaximumLength; public IntPtr Buffer; }
  [StructLayout(LayoutKind.Sequential)]
  struct ObjectAttributes { public int Length; public IntPtr Root, Name; public uint Attributes; public IntPtr Security, Quality; }
  [StructLayout(LayoutKind.Sequential)]
  struct IoStatus { public IntPtr Status, Information; }
  [StructLayout(LayoutKind.Sequential)]
  struct FileInfo { public uint Attributes, C1, C2, A1, A2, TimeLow, TimeHigh, Volume, SizeHigh, SizeLow, Links, Id1, Id2; }
  [StructLayout(LayoutKind.Sequential)]
  struct TagInfo { public uint Attributes, Tag; }
  [DllImport("ntdll.dll")]
  static extern int NtCreateFile(out IntPtr handle, uint access, ref ObjectAttributes name, out IoStatus io, IntPtr size,
    uint attributes, uint share, uint disposition, uint options, IntPtr ea, uint eaLength);
  [DllImport("ntdll.dll")]
  static extern int NtSetInformationFile(IntPtr handle, out IoStatus io, IntPtr data, int length, int kind);
  [DllImport("ntdll.dll")]
  static extern int RtlNtStatusToDosError(int status);
  [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
  static extern IntPtr CreateFileW(string path, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);
  [DllImport("kernel32.dll")]
  static extern bool CloseHandle(IntPtr handle);
  [DllImport("kernel32.dll")]
  static extern IntPtr LocalFree(IntPtr memory);
  [DllImport("kernel32.dll", SetLastError = true)]
  static extern bool GetFileInformationByHandle(IntPtr handle, out FileInfo info);
  [DllImport("kernel32.dll", SetLastError = true)]
  static extern bool GetFileInformationByHandleEx(IntPtr handle, int kind, out TagInfo info, uint size);
  [DllImport("kernel32.dll", SetLastError = true)]
  static extern bool GetFileInformationByHandleEx(IntPtr handle, int kind, byte[] info, uint size);
  [DllImport("kernel32.dll", SetLastError = true)]
  static extern bool GetVolumeInformationByHandleW(IntPtr handle, IntPtr name, uint nameSize, IntPtr serial, IntPtr maximum,
    out uint flags, IntPtr system, uint systemSize);
  [DllImport("advapi32.dll")]
  static extern int GetSecurityInfo(IntPtr handle, int type, uint parts, IntPtr owner, IntPtr group, IntPtr dacl, IntPtr sacl,
    out IntPtr descriptor);
  [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
  static extern bool ConvertStringSecurityDescriptorToSecurityDescriptorW(string text, uint revision, out IntPtr descriptor, IntPtr size);
  [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
  static extern bool ConvertSecurityDescriptorToStringSecurityDescriptorW(IntPtr descriptor, uint revision, uint parts,
    out IntPtr text, IntPtr size);

  const uint List = 0x1, ReadSecurity = 0x20000, Delete = 0x10000;
  const uint Owner = 1, Dacl = 4;
  static string root, me, limited;
  static int level;

  // user：執行腳本的帳號。quarantineLevel：隔離目錄在根目錄底下第幾層
  public static void Start(string path, string user, int quarantineLevel) {
    root = path;
    level = quarantineLevel;
    me = Normal("O:" + user, Owner);
    limited = Normal("D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;" + user + ")", Dacl);
    CloseHandle(OpenRoot());
  }
  static Exception Error(int code) { return new Win32Exception(code); }
  static Exception Refuse(string text) { return new InvalidOperationException(text); }
  static string Last(string rel) { return rel.Substring(rel.LastIndexOf('\\') + 1); }
  static void Close(List<IntPtr> held) { for (int i = held.Count - 1; i >= 0; i--) CloseHandle(held[i]); }

  static IntPtr OpenRoot() {
    IntPtr h = CreateFileW(root + "\\", List, 3, IntPtr.Zero, 3, 0x02000000, IntPtr.Zero);
    if (h == new IntPtr(-1)) throw Error(Marshal.GetLastWin32Error());
    return h;
  }
  // 開啟 parent 裡的 name 本身，不跟隨連結；不存在時傳回 0。disposition：1 開啟、2 建立。一律加上讀取屬性的權限（0x80）
  static IntPtr Open(IntPtr parent, string name, uint access, uint share, uint disposition, uint options, IntPtr security) {
    IntPtr text = Marshal.StringToHGlobalUni(name), str = IntPtr.Zero;
    try {
      UnicodeString u = new UnicodeString();
      u.Length = u.MaximumLength = checked((ushort)(name.Length * 2));
      u.Buffer = text;
      str = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(UnicodeString)));
      Marshal.StructureToPtr(u, str, false);
      ObjectAttributes o = new ObjectAttributes();
      o.Length = Marshal.SizeOf(typeof(ObjectAttributes));
      o.Root = parent;
      o.Name = str;
      o.Attributes = 0x40;
      o.Security = security;
      IntPtr h;
      IoStatus io;
      int status = NtCreateFile(out h, access | 0x100080, ref o, out io, IntPtr.Zero, 0x80, share, disposition,
        options | 0x204020, IntPtr.Zero, 0);
      if (status >= 0) return h;
      int code = RtlNtStatusToDosError(status);
      if (disposition == 1 && (code == 2 || code == 3)) return IntPtr.Zero;
      if (code == 80 || code == 183) throw Refuse("目的地已存在");
      throw Error(code);
    } finally {
      Marshal.FreeHGlobal(str);
      Marshal.FreeHGlobal(text);
    }
  }
  static FileInfo Info(IntPtr h) {
    FileInfo i;
    if (!GetFileInformationByHandle(h, out i)) throw Error(Marshal.GetLastWin32Error());
    return i;
  }
  // link、dir 或 file。雲端同步的虛擬檔案也是 reparse point，但不會指到別處，不算連結
  static string Kind(IntPtr h, FileInfo i) {
    if ((i.Attributes & 0x400) != 0) {
      TagInfo t;
      if (!GetFileInformationByHandleEx(h, 9, out t, 8)) throw Error(Marshal.GetLastWin32Error());
      if ((t.Tag & 0x20000000) != 0) return "link";
    }
    return (i.Attributes & 0x10) != 0 ? "dir" : "file";
  }
  static string Text(IntPtr descriptor, uint parts) {
    IntPtr s;
    if (!ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, parts, out s, IntPtr.Zero))
      throw Error(Marshal.GetLastWin32Error());
    try { return Marshal.PtrToStringUni(s); } finally { LocalFree(s); }
  }
  static IntPtr Descriptor(string text) {
    IntPtr d;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(text, 1, out d, IntPtr.Zero))
      throw Error(Marshal.GetLastWin32Error());
    return d;
  }
  static string Normal(string text, uint parts) {
    IntPtr d = Descriptor(text);
    try { return Text(d, parts); } finally { LocalFree(d); }
  }
  static string Security(IntPtr h, uint parts) {
    IntPtr d;
    int code = GetSecurityInfo(h, 1, parts, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, out d);
    if (code != 0) throw Error(code);
    try { return Text(d, parts); } finally { LocalFree(d); }
  }
  static bool Remote(IntPtr h) { return GetFileInformationByHandleEx(h, 13, new byte[256], 256); }
  static bool HasSecurity(IntPtr h) {
    uint flags;
    if (!GetVolumeInformationByHandleW(h, IntPtr.Zero, 0, IntPtr.Zero, IntPtr.Zero, out flags, IntPtr.Zero, 0))
      throw Error(Marshal.GetLastWin32Error());
    return (flags & 8) != 0;
  }
  // 隔離區的資料夾：只有自己、SYSTEM 與系統管理員能存取，其他帳號不能刪除留存的檔案。
  // 網路磁碟上的帳號由伺服器決定，不設定權限，免得自己也打不開
  static IntPtr Create(IntPtr parent, string name, bool quarantine) {
    IntPtr d = quarantine && !Remote(parent) && HasSecurity(parent) ? Descriptor(limited) : IntPtr.Zero;
    try { return Open(parent, name, List | ReadSecurity, 3, 2, 1, d); } finally { LocalFree(d); }
  }
  // 已經存在的隔離區資料夾要是自己（或系統管理員）建立的；這份計畫的資料夾與底下各層只會由腳本建立，權限也要相同
  static void CheckQuarantine(IntPtr h, bool ours) {
    if (Remote(h)) {  // 和自己剛建立的檔案比較擁有者；檔案在關閉時自動刪除
      IntPtr mine = Open(h, ".fa-tmp-" + Guid.NewGuid().ToString("N"), Delete | ReadSecurity, 0, 2, 0x1040, IntPtr.Zero);
      try {
        if (Security(h, Owner) != Security(mine, Owner)) throw Refuse("安全移除目錄是別的帳號建立的；請改用那個帳號執行，或確認內容後把它改名再重新執行");
      } finally { CloseHandle(mine); }
      return;
    }
    if (!HasSecurity(h)) return;
    string owner = Security(h, Owner);
    if (owner != me && owner != "O:BA" && owner != "O:SY") throw Refuse("安全移除目錄是別的帳號建立的；請改用那個帳號執行，或確認內容後把它改名再重新執行");
    if (ours && Security(h, Dacl) != limited) throw Refuse("安全移除目錄中這份計畫的資料夾不是由腳本建立的，拒絕執行");
  }
  // 逐層開啟 rel 的上層資料夾，並確認都是真正的資料夾：經由連結會動到根目錄以外的檔案。create：補建缺少的資料夾
  static List<IntPtr> Enter(string rel, bool create) {
    List<IntPtr> held = new List<IntPtr>();
    try {
      held.Add(OpenRoot());
      string[] names = rel.Split('\\');
      for (int i = 0; i < names.Length - 1; i++) {
        IntPtr up = held[held.Count - 1];
        bool quarantine = create && i >= level;
        IntPtr h = Open(up, names[i], quarantine ? List | ReadSecurity : List, 3, 1, 0, IntPtr.Zero);
        if (h == IntPtr.Zero && create) h = Create(up, names[i], quarantine);
        if (h == IntPtr.Zero) throw Refuse("上層資料夾不存在");
        held.Add(h);
        string kind = Kind(h, Info(h));
        if (kind == "link") throw Refuse("路徑中間有連結，拒絕執行");
        if (kind != "dir") throw Refuse("上層資料夾不存在");
        if (quarantine) CheckQuarantine(h, i > level);
      }
      return held;
    } catch {
      Close(held);
      throw;
    }
  }
  static IntPtr OpenItem(IntPtr parent, string name, uint access, string kind, long size, long ticks) {
    IntPtr h = Open(parent, name, access, 7, 1, 0, IntPtr.Zero);
    if (h == IntPtr.Zero) throw Refuse("來源不存在");
    try {
      FileInfo i = Info(h);
      if (Kind(h, i) != kind) throw Refuse("來源的類型已改變");
      if (kind == "file") {
        if ((((long)i.SizeHigh << 32) | i.SizeLow) != size) throw Refuse("來源大小已變更");
        if ((((long)i.TimeHigh << 32) | i.TimeLow) + 504911232000000000L != ticks) throw Refuse("來源修改時間已變更");
      }
      return h;
    } catch {
      CloseHandle(h);
      throw;
    }
  }
  static void Rename(IntPtr item, IntPtr folder, string name) {
    int head = 2 * IntPtr.Size, length = head + 4 + name.Length * 2;
    IntPtr data = Marshal.AllocHGlobal(length + 2);
    try {
      for (int i = 0; i < head; i++) Marshal.WriteByte(data, i, 0);  // 第一個欄位 0：不覆寫
      Marshal.WriteIntPtr(data, IntPtr.Size, folder);
      Marshal.WriteInt32(data, head, name.Length * 2);
      Marshal.Copy(name.ToCharArray(), 0, new IntPtr(data.ToInt64() + head + 4), name.Length);
      IoStatus io;
      int status = NtSetInformationFile(item, out io, data, length, 10);
      if (status >= 0) return;
      int code = RtlNtStatusToDosError(status);
      throw code == 80 || code == 183 ? Refuse("目的地已存在") : Error(code);
    } finally { Marshal.FreeHGlobal(data); }
  }
  public static void Check(string rel, string kind, long size, long ticks) {
    List<IntPtr> held = Enter(rel, false);
    try { CloseHandle(OpenItem(held[held.Count - 1], Last(rel), 0, kind, size, ticks)); } finally { Close(held); }
  }
  public static void NewFolder(string rel) {
    List<IntPtr> held = Enter(rel, false);
    try { CloseHandle(Create(held[held.Count - 1], Last(rel), false)); } finally { Close(held); }
  }
  // 連結：搬移連結本身，不跟隨
  public static void Move(string from, string to, string kind, long size, long ticks, bool create) {
    List<IntPtr> dst = Enter(to, create), src = null;
    try {
      src = Enter(from, false);
      IntPtr item = OpenItem(src[src.Count - 1], Last(from), Delete, kind, size, ticks);
      try {
        Rename(item, dst[dst.Count - 1], Last(to));
      } finally { CloseHandle(item); }
    } finally {
      if (src != null) Close(src);
      Close(dst);
    }
  }
}
'@
# 訊息可能帶有檔名，先去掉看不見的字元再顯示
function Get-FaText($err) { $err.Exception.GetBaseException().Message -replace '[\p{Cc}\p{Cf}]', '?' }
function Assert-FaSource([string]$src, [string]$kind, [long]$size, [long]$ticks) {
  try { [FaNative]::Check($src, $kind, $size, $ticks) } catch { throw (Get-FaText $_) }
}
function New-FaFolder([string]$dst) {
  try { [FaNative]::NewFolder($dst) } catch { throw ('建立資料夾失敗：' + (Get-FaText $_)) }
}
function Move-FaItem([string]$src, [string]$dst, [string]$kind, [long]$size, [long]$ticks, [bool]$create) {
  try { [FaNative]::Move($src, $dst, $kind, $size, $ticks, $create) } catch { throw ('搬移失敗：' + (Get-FaText $_)) }
}
# 分兩次搬移的步驟，第二次失敗（$err）時把第一次搬走的 $from 放回 $to
function Restore-FaItem([string]$from, [string]$to, [string]$kind, [long]$size, [long]$ticks, $err) {
  $why = Get-FaText $err
  try { Move-FaItem $from $to $kind $size $ticks $false }
  catch { throw ($why + '；也無法放回原位（' + (Get-FaText $_) + '），檔案目前在：' + ($from -replace '[\p{Cc}\p{Cf}]', '?')) }
  throw ($why + '；已把檔案放回原位')
}
# 取代：舊檔 $old 先移入 $keep，再搬移 $src
function Move-FaReplace([string]$src, [string]$dst, [string]$old, [string]$keep, [long]$size, [long]$ticks, [long]$oldSize, [long]$oldTicks) {
  Move-FaItem $old $keep 'file' $oldSize $oldTicks $true
  try {
    Move-FaItem $src $dst 'file' $size $ticks $false
  } catch { Restore-FaItem $keep $old 'file' $oldSize $oldTicks $_ }
}
# 只改大小寫：經由暫存名稱 $tmp
function Move-FaCase([string]$src, [string]$dst, [string]$tmp, [string]$kind, [long]$size, [long]$ticks) {
  Move-FaItem $src $tmp $kind $size $ticks $false
  try {
    Move-FaItem $tmp $dst $kind $size $ticks $false
  } catch { Restore-FaItem $tmp $src $kind $size $ticks $_ }
}
try { [FaNative]::Start($FaRoot, [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value, $FaLevel) }
catch { throw ('無法開啟根目錄：' + (Get-FaText $_)) }
"""


def _ps_steps(steps: list[Step]) -> list[str]:
    def data(st: Step) -> str:
        size = st.size if st.size is not None else -1
        return f"{size} {st.mtime_ns // 100 + DOTNET_EPOCH_TICKS if st.mtime_ns is not None else -1}"

    out = []
    for st in steps:
        out.append("")
        out += [f"Write-Host {_ps_quote(_progress(x, len(steps)))}" for x in (st.old, st) if x]
        if st.op == "mkdir":
            out += [f"$dst = {_ps(st.dst)}", "New-FaFolder $dst"]
            continue
        kind = "link" if st.kind == "symlink" else st.kind  # FaNative 的名稱
        out += [f"$src = {_ps(st.src)}", f"$dst = {_ps(st.dst)}", f"Assert-FaSource $src '{kind}' {data(st)}"]
        if st.old:
            out += [f"$old = {_ps(st.old.src)}", f"$keep = {_ps(st.old.dst)}", f"Assert-FaSource $old 'file' {data(st.old)}",
                    f"Move-FaReplace $src $dst $old $keep {data(st)} {data(st.old)}"]
        elif st.src.lower() == st.dst.lower():  # 只改大小寫：經由暫存名稱兩段式改名
            out += [f"$tmp = $dst + '.fa-tmp-{st.seq}'", f"Move-FaCase $src $dst $tmp '{kind}' {data(st)}"]
        else:
            out.append(f"Move-FaItem $src $dst '{kind}' {data(st)} {'$true' if st.op == 'remove' else '$false'}")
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
fa_nl='
'
# 錯誤訊息可能帶有檔名，先去掉控制字元再顯示
fa_fail() { printf 'FileAtlas：%s\n' "$*" | LC_ALL=C tr -d '\000-\011\013-\037\177' >&2; exit 1; }
fa_run() { fa_msg=$("$@" 2>&1) || fa_fail "$fa_msg"; }
# fa_ids：每個項目一行「裝置:inode」；fa_data：大小:修改時間；fa_owner：擁有者:權限，fa_owner_in 讀標準輸入開啟的檔案
if stat -c %i . >/dev/null 2>&1; then
  fa_ids() { stat -c %d:%i -- "$@"; }
  fa_data() { stat -c %s:%Y -- "$1"; }
  fa_owner() { stat -c %u:%a -- "$1"; }
  fa_owner_in() { stat -L -c %u:%a -- /dev/stdin; }
else
  fa_ids() { stat -f %d:%i "$@"; }
  fa_data() { stat -f %z:%m "$1"; }
  fa_owner() { stat -f %u:%Lp "$1"; }
  fa_owner_in() { stat -f %u:%Lp; }
fi
fa_me=$(id -u)
fa_nomode=
case $(uname -s) in MINGW*|MSYS*|CYGWIN*) fa_win=1 ;; *) fa_win= ;; esac
# Git Bash 把部分 junction（網路磁碟上的、以磁碟區名稱指定目標的）當成普通資料夾，要直接讀重新分析標記。
# 標記第一個十六進位數字含 2 的位元才會指到別處；雲端同步的虛擬資料夾沒有。錯誤 4390：不是重新分析點；
# 1、50：檔案系統不支援。其他結果都無法確認，一律停止
fa_reparse() {
  fa_msg=$(MSYS2_ARG_CONV_EXCL='*' fsutil reparsepoint query "$1" 2>&1) || :
  case $fa_msg in
    *0x*) case ${fa_msg#*0x} in [2367abefABEF]*) fa_fail '路徑中間有連結，拒絕執行' ;; esac ;;
    *[!0-9]4390[!0-9]*|*[!0-9]1[!0-9]*|*[!0-9]50[!0-9]*) ;;
    *) fa_fail '無法確認上層資料夾是不是連結，請改用 PowerShell 腳本' ;;
  esac
}
# 在目前的資料夾建立只有自己能進入的資料夾
fa_private_dir() { umask 077; mkdir -- "$1"; }
# 目前的資料夾是隔離目錄或在它底下：只能是自己的，而且別人進不去，免得原本靠上層資料夾權限保護的檔案變成
# 別人也讀得到。Windows 上的 sh 看不到真正的權限，不檢查
fa_private() {
  [ -z "$fa_win" ] || return 0
  fa_who=$(fa_owner .) || fa_fail '無法讀取安全移除目錄的權限'
  # 剛建立的空資料夾：上層的預設 ACL 會讓 umask 失效，再設定一次；設定後沒有變化，
  # 表示檔案系統不支援權限（fa_nomode），不算錯誤。
  # 改的是目前所在的資料夾，不經過路徑
  if [ -n "$fa_new" ] && [ "${fa_who%%:*}" = "$fa_me" ] && [ -z "$(ls -A .)" ]; then
    case $fa_who in *00) return 0 ;; esac
    chmod 700 . 2>/dev/null || :
    fa_who=$(fa_owner .) || fa_fail '無法讀取安全移除目錄的權限'
    case $fa_who in *00) ;; *) fa_nomode=1 ;; esac
    return 0
  fi
  case $fa_who in "$fa_me":*00) return 0 ;; esac
  # 有些網路磁碟顯示的擁有者與權限是掛載時指定的：和自己剛建立的檔案比較，才知道是不是自己的
  fa_own=$(
    umask 077
    set -C
    exec 4>"./.fa-tmp-$$" || exit 1
    fa_owner_in <&4
    rm -f -- "./.fa-tmp-$$"
  ) 2>/dev/null || fa_fail '不能寫入安全移除目錄，它可能是別的帳號建立的'
  [ "${fa_who%%:*}" = "${fa_own%%:*}" ] || fa_fail '安全移除目錄是別的帳號建立的；請改用那個帳號執行，或確認內容後把它改名再重新執行'
  case $fa_who in *00) return 0 ;; esac
  [ -z "$fa_nomode" ] || return 0
  case $fa_own in *:600) fa_fail "其他帳號可以進入安全移除目錄；請確認內容後執行 chmod 700，再重新執行：$1" ;; esac
}
# 從根目錄逐層進入 $1 的上層資料夾，並確認每一層都是真正的資料夾：經由連結會動到根目錄以外的檔案。
# 之後的操作都相對於目前所在的資料夾，它被改名或換成連結也不受影響（Git Bash 除外）。
# $2 為 create 時補建缺少的資料夾（隔離區用）。結果：fa_name 是最後一段名稱，fa_at 是所在的資料夾
fa_enter() {
  cd -P -- "$fa_base" || fa_fail '無法進入根目錄'
  fa_at=$fa_base_id
  fa_native=$fa_base_native
  fa_path=.
  fa_rest=$1
  fa_level=0
  while :; do
    case $fa_rest in */*) ;; *) break ;; esac
    fa_n=${fa_rest%%/*}
    fa_rest=${fa_rest#*/}
    fa_path=$fa_path/$fa_n
    fa_new=
    [ ! -L "./$fa_n" ] || fa_fail '路徑中間有連結，拒絕執行'
    if [ ! -d "./$fa_n" ]; then
      [ "$2" = create ] || fa_fail '上層資料夾不存在'
      fa_run fa_private_dir "./$fa_n"
      fa_new=1
    fi
    cd -P -- "./$fa_n" || fa_fail '無法進入上層資料夾'
    if [ -n "$fa_win" ]; then
      fa_native="$fa_native\\$fa_n"
      fa_reparse "$fa_native"
    else  # 進入的必須就是上一層裡的這個名稱
      fa_msg=$(fa_ids . .. "../$fa_n") || fa_fail '無法確認上層資料夾'
      fa_id=${fa_msg%%"$fa_nl"*}
      [ "$fa_msg" = "$fa_id$fa_nl$fa_at$fa_nl$fa_id" ] || fa_fail '路徑中間有連結，或資料夾已被更換，拒絕執行'
      fa_at=$fa_id
    fi
    if [ "$2" = create ] && [ "$fa_level" -ge "$fa_level0" ]; then fa_private "$fa_path"; fi
    fa_level=$((fa_level + 1))
  done
  fa_name=$fa_rest
}
# 確認 $1 的種類 $2；檔案再比對大小與修改時間 $3
fa_check() {
  if [ -L "$1" ]; then  # 連結：只搬移連結本身
    [ "$2" = symlink ] || fa_fail '來源的類型已改變'
    return 0
  fi
  [ -e "$1" ] || fa_fail '來源不存在'
  if [ "$2" = dir ]; then
    [ -d "$1" ] || fa_fail '來源的類型已改變'
    return 0
  fi
  [ "$2" = file ] && [ -f "$1" ] || fa_fail '來源的類型已改變'
  fa_msg=$(fa_data "$1") || fa_fail '無法讀取來源'
  [ "$fa_msg" = "$3" ] || fa_fail '來源的大小或修改時間已變更'
}
fa_absent() { if [ -e "$1" ] || [ -L "$1" ]; then fa_fail '目的地已存在'; fi; }
fa_source() { fa_enter "$1" ''; fa_check "./$fa_name" "$2" "$3"; }
fa_mkdir() { fa_enter "$1" ''; fa_absent "./$fa_name"; fa_run mkdir -- "./$fa_name"; }
# -n：不覆寫；-T（GNU、BusyBox）：目的地剛好變成資料夾時，不會搬到它裡面
fa_mv=-n
case $(mv --help 2>&1 || :) in *' -T'*) fa_mv=-nT ;; esac
# 搬移 $1 → $2。$3 種類，$4 大小與修改時間，$5 為 create 時補建目的地的上層。
# 一次只能身在一個資料夾，所以目的資料夾以開啟的檔案描述元固定（Linux 的 /proc）。沒有 /proc 的系統（macOS）
# 改為身在目的資料夾、來源用完整路徑，搬完再確認搬來的是同一個項目。兩者共同的殘留：確認來源到搬移之間，
# 同一個資料夾裡的項目仍可能被更換
fa_move() {
  fa_enter "$2" "$5"
  fa_absent "./$fa_name"
  fa_to=
  if [ -z "$fa_win" ] && (exec 3<.) 2>/dev/null; then
    exec 3<.
    if [ "$(fa_ids /proc/self/fd/3/. 2>/dev/null)" = "$fa_at" ]; then fa_to=/proc/self/fd/3/$fa_name; fi
  fi
  fa_enter "$1" ''
  fa_check "./$fa_name" "$3" "$4"
  fa_item=$(fa_ids "./$fa_name") || fa_fail '無法讀取來源'
  fa_from=./$fa_name
  if [ -z "$fa_to" ]; then
    fa_enter "$2" ''
    fa_absent "./$fa_name"
    fa_from=$fa_base/$1
    fa_to=./$fa_name
  fi
  fa_run mv "$fa_mv" -- "$fa_from" "$fa_to"
  if [ -e "$fa_from" ] || [ -L "$fa_from" ]; then fa_fail '沒有搬移：目的地剛好出現了同名的項目'; fi
  (fa_check "$fa_to" "$3" "$4") 2>/dev/null || fa_fail "搬移後的項目與檢查時不同，請人工確認：$2"
  if [ "$3" = dir ] && [ -z "$fa_win" ]; then
    fa_msg=$(fa_ids "$fa_to") || fa_fail '無法讀取目的地'
    # 跨檔案系統（裝置不同）時 mv 會複製，inode 本來就會變
    if [ "${fa_msg%%:*}" = "${fa_item%%:*}" ] && [ "$fa_msg" != "$fa_item" ]; then
      fa_fail "搬移後的項目與檢查時不同，請人工確認：$2"
    fi
  fi
}
# 分兩次搬移的步驟，第二次失敗時把第一次搬走的 $1 放回 $2
fa_put_back() {
  (fa_move "$1" "$2" "$3" "$4" '') || fa_fail "無法放回原位；檔案目前在：$1"
  fa_fail "這一步沒有完成，已把檔案放回原位：$2"
}
# 取代：$3（舊檔）先移入 $4，再搬移 $1 → $2。$5、$6 是新、舊檔的大小與修改時間
fa_replace() {
  fa_move "$3" "$4" file "$6" create
  (fa_move "$1" "$2" file "$5" '') || fa_put_back "$4" "$3" file "$6"
}
# 只改大小寫：$1 → 暫存名稱 $3 → $2
fa_recase() {
  fa_move "$1" "$3" "$4" "$5" ''
  (fa_move "$3" "$2" "$4" "$5" '') || fa_put_back "$3" "$1" "$4" "$5"
}
cd -P -- "$fa_root" || fa_fail '無法進入根目錄'
fa_base=$(pwd -P; printf _)  # $( ) 會去掉結尾的換行，所以多加一個字再去掉
fa_base=${fa_base%"$fa_nl"_}
fa_base_id=$(fa_ids .)
fa_base_native=
if [ -n "$fa_win" ]; then
  fa_base_native=$(cygpath -wa .)
  case $fa_base_native in
    '\\?\'*) ;;
    '\\'*) fa_base_native="\\\\?\\UNC\\${fa_base_native#??}" ;;
    *) fa_base_native="\\\\?\\$fa_base_native" ;;
  esac
  fa_base_native=${fa_base_native%\\}
fi
"""


def _sh_steps(steps: list[Step]) -> list[str]:
    def data(st: Step) -> str:
        mtime = st.mtime_ns // 1_000_000_000 if st.mtime_ns is not None else "-"
        return f"{st.size if st.size is not None else '-'}:{mtime}"

    out = []
    for st in steps:
        out.append("")
        out += [f"printf '%s\\n' {_sh_quote(_progress(x, len(steps)))}" for x in (st.old, st) if x]
        if st.op == "mkdir":
            out += [f"dst={_sh(st.dst)}", 'fa_mkdir "$dst"']
            continue
        out += [f"src={_sh(st.src)}", f"dst={_sh(st.dst)}", f'fa_source "$src" {st.kind} {data(st)}']
        if st.old:
            out += [f"old={_sh(st.old.src)}", f"keep={_sh(st.old.dst)}", f'fa_source "$old" file {data(st.old)}',
                    f'fa_replace "$src" "$dst" "$old" "$keep" {data(st)} {data(st.old)}']
        elif st.src.lower() == st.dst.lower() and st.src != st.dst:
            out += [f"tmp=$dst.fa-tmp-{st.seq}", f'fa_recase "$src" "$dst" "$tmp" {st.kind} {data(st)}']
        else:
            create = "create" if st.op == "remove" else "''"
            out.append(f'fa_move "$src" "$dst" {st.kind} {data(st)} {create}')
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
    quarantine_dir = (cfg or target_config(target)).quarantine_dir
    level = quarantine_dir.count("/")  # 隔離目錄是根目錄底下第幾層（從 0 起）；它的上層是使用者平常的資料夾
    notes = ["Windows 上的 sh（Git Bash）不能防止別人在執行期間更換資料夾；多人共用的資料夾請改用 --format ps1。"
             ] if fmt == "sh" and IS_WINDOWS else []
    header = _header(plan, target, base, root is not None, quarantine_dir, notes)
    if fmt == "ps1":
        if not ntpath.splitdrive(base)[0]:
            raise PlanStateError(f"PowerShell 腳本需要 Windows 路徑，請以 --root 指定這個資料夾在 Windows 上的位置：{base}")
        lines = [*header, f"$FaRoot = {_ps(_nt_root(ntpath.normpath(base)))}", f"$FaLevel = {level}", PS_PRELUDE, *_ps_steps(steps),
                 "Write-Host '完成'", ""]
        # Windows PowerShell 5.1 需要 BOM 才會以 UTF-8 讀取
        return "\n".join(lines).replace("\n", "\r\n").encode("utf-8-sig")
    if IS_WINDOWS and root is None:  # Windows 上的 sh（Git Bash）
        base = base.replace("\\", "/")
    chars = _sh_chars([base, *(p for st in steps for p in (st.src, st.dst) if p)])
    lines = ["#!/bin/sh", *header, *chars, f"fa_root={_sh(base)}", f"fa_level0={level}", SH_PRELUDE,
             *_sh_steps(steps), "printf '%s\\n' '完成'", ""]
    return "\n".join(lines).encode("utf-8")
