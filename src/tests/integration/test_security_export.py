"""匯出腳本與核准畫面：使用者檢查時看到的必須就是會執行的，腳本不能動到根目錄以外的東西。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest
from sqlalchemy import select

from fileatlas.app.server import _cell
from fileatlas.executor import export
from fileatlas.executor.export import export_script
from fileatlas.executor.paths import _plain
from fileatlas.services import plan_admin
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import create_key
from fileatlas.services.masking import Masker
from fileatlas.services.shaping import cell_width, visible, wrap_cells
from fileatlas.store.models import Entry
from tests.conftest import link_dir, write_file

WINDOWS = sys.platform == "win32"
SHELLS = [sh for sh in ("sh", "dash") if shutil.which(sh)]
RUNNABLE = [*SHELLS, *(["powershell"] if shutil.which("powershell") else [])]


# ---- 看不見的字元 --------------------------------------------------------------


@pytest.mark.parametrize("c", "\u200b\u200c\u200d\u200e\u200f\u061c\u2060\u2063\ufeff\u00ad\u034f\u115f\u180e\u2800\u3164\uffa0"
                              "\ufe0f\ufe00\u00a0\u2009\u202e\u2066\x1b\x07\x7f\x9b\u2028\U000e0041\U000e0100\udcff")
def test_names_that_differ_only_by_an_invisible_character_look_different(c):
    """核准的人只看得到顯示的名稱：Reports 與夾帶看不見字元的 Reports 是兩個資料夾，不能看起來一樣。"""
    assert visible(f"Rep{c}orts") == f"Rep<U+{ord(c):04X}>orts"
    assert visible(f"Reports{c}") != "Reports" and c not in visible(f"報告{c}")


@pytest.mark.parametrize("text", [
    "工作報告　最終版.docx", "ファイル・データ①.txt", "한글 문서.txt", "مرحبا بالعالم.pdf", "עברית.txt", "Đặng Zoë.txt",
    "می\u200cخواهم.txt",  # 波斯文：ZWNJ 讓相連的字母分開
    "क\u094d\u200dष", "हिन्दी.txt", "ශ\u0dca\u200dරී",  # 印度系文字：ZWJ／ZWNJ 決定連字的寫法
    "👩\u200d💻🏳\ufe0f\u200d🌈❤\ufe0f\u200d🔥🧑🏽\u200d🚀", "1\ufe0f\u20e3 ☀\ufe0f", "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f",
])
def test_ordinary_text_is_shown_unchanged(text):
    assert visible(text) == text


@pytest.mark.parametrize("text", ["کار\u200cها", "ب\u200cb", "क\u094d\u200ca", "☃\u200d☃", "😀\u200d.txt"])
def test_joiners_that_change_nothing_are_shown(text):
    """同樣的字元放在不影響字形的位置就看不出來，仍要顯示。"""
    assert "<U+200" in visible(text)


def test_wrapped_rows_never_exceed_the_width():
    rows = wrap_cells("計畫 plan─" * 20, 20, first=7)
    assert "".join(rows) == "計畫 plan─" * 20
    assert cell_width(rows[0]) <= 7 and max(map(cell_width, rows)) <= 20


# ---- 腳本中的字面值 ------------------------------------------------------------

TRICKY = ["a'b", "'; echo x; '", "$(calc) `x` ${HOME} %s \\033[2K", "a\u2018\u2019b", "\u202egpj.exe", "a\u200bb\ufeff",
          "x\x85\x9b2K", "👩\u200d💻", "שלום/עולם", "\u2028", "a \u00a0."]


def _run(shell: str, script, cwd=None):
    if shell == "powershell":
        args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    else:
        args = [shell, script.as_posix()]
    return subprocess.run(args, cwd=cwd, capture_output=True, check=False)


@pytest.mark.parametrize("shell", SHELLS)
def test_sh_literals_are_exact_and_printable(shell, tmp_path):
    """檔名可以含換行、ESC 與非 UTF-8 位元組：腳本裡看得見，執行時又要一個位元組都不差。"""
    values = [*TRICKY, "a\nrm -rf x\n", "\n", "a\x1b[2Kb\r", "\udcff\udc80x"]
    lines = [*export._sh_chars(values), *(f"printf '%s|' {export._sh(v)}" for v in values)]
    text = "\n".join(lines) + "\n"
    assert not any(c in text for c in "\x1b\r\u202e\u200b\u2028\x85\udcff") and len(text.splitlines()) == len(lines)
    script = tmp_path / "t.sh"
    script.write_bytes(text.encode("utf-8"))
    assert _run(shell, script).stdout == "".join(f"{v}|" for v in values).encode("utf-8", "surrogateescape")


@pytest.mark.skipif("powershell" not in RUNNABLE, reason="需要 Windows PowerShell")
def test_ps1_literals_are_exact_and_printable(tmp_path):
    values = [*TRICKY, "\ud800x", "\U000e0100"]
    lines = [f"$x = {export._ps(v)}; ([int[]][char[]]$x) -join ','" for v in values]
    text = "\r\n".join(lines) + "\r\n"
    assert not any(c in text for c in "\u202e\u200b\ufeff\u2028\x85\x9b") and len(text.splitlines()) == len(lines)
    script = tmp_path / "t.ps1"
    script.write_bytes(text.encode("utf-8-sig"))
    r = _run("powershell", script)
    units = [v.encode("utf-16-be", "surrogatepass") for v in values]
    assert r.stdout.decode("ascii").split() == [
        ",".join(str(u[i] * 256 + u[i + 1]) for i in range(0, len(u), 2)) for u in units], r.stderr


@pytest.mark.parametrize("shell", SHELLS)
def test_sh_progress_does_not_interpret_backslashes_in_names(shell, tmp_path):
    """dash 的 echo 會把檔名中的 \\033 變成 ESC：進度訊息要照字面印出。"""
    step = export.Step(1, "remove", "file", "a\\033[2Kb", "q/a", 1, 1)
    line = next(ln for ln in export._sh_steps([step]) if "[1/1]" in ln)
    script = tmp_path / "t.sh"
    script.write_bytes(line.encode())
    out = _run(shell, script).stdout
    assert b"\x1b" not in out and b"a\\033[2Kb" in out


# ---- 實際執行 ------------------------------------------------------------------


@pytest.fixture
def suggest(tmp_path, make_atlas):
    root = tmp_path / "root"
    write_file(root / "inbox" / "a.txt", "aaa")
    write_file(root / "box" / "sub" / "b.txt", "bbb")
    (root / "out").mkdir()
    atlas = make_atlas(root)
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, key = create_key(s, "k", None, "observe", "clear", False)

    def _suggest(ops, title="t", rationale=None):
        atlas.scan()
        return svc.invoke("propose_plan", key, "test", target="t", title=title, rationale=rationale, ops=ops)["plan_id"]

    return atlas, root, _suggest


def _script(atlas, pid, shell, tmp_path, **kw):
    fmt = "ps1" if shell == "powershell" else "sh"
    with atlas.sf() as s:
        data = export_script(s, pid, fmt, **kw)
    path = tmp_path / f"plan.{fmt}"
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("shell", RUNNABLE)
@pytest.mark.parametrize(("op", "linked"), [
    ({"op": "remove", "source": "inbox/a.txt"}, ".fileatlasdelete"),
    ({"op": "remove", "source": "inbox/a.txt"}, ".fileatlasdelete/1"),
    ({"op": "move", "source": "inbox/a.txt", "dest_dir": "out"}, "out"),
    ({"op": "move", "source": "box/sub", "dest_dir": "out"}, "box"),
    ({"op": "remove", "source": "box/sub"}, "box/sub"),
    ({"op": "mkdir", "dest_dir": "out", "name": "new"}, "out"),
], ids=["quarantine", "quarantine-plan", "dest", "source-parent", "source", "mkdir"])
def test_script_refuses_paths_through_links(suggest, tmp_path, shell, op, linked):
    """能寫入共用資料夾的人把其中一層換成連結，腳本就會把檔案搬到外面，或把外面的私人資料夾搬進來。"""
    atlas, root, plan = suggest
    pid = plan([op])
    script = _script(atlas, pid, shell, tmp_path)
    outside = tmp_path / "outside"
    write_file(outside / "sub" / "private.txt", "private")
    link = root / linked
    if link.exists():
        shutil.rmtree(link)
    link.parent.mkdir(parents=True, exist_ok=True)
    link_dir(link, outside)
    r = _run(shell, script)
    assert r.returncode != 0
    assert sorted(p.name for p in outside.rglob("*")) == ["private.txt", "sub"]
    assert (link / "sub" / "private.txt").exists()
    if op["source" if "source" in op else "name"].startswith("inbox"):
        assert (root / "inbox" / "a.txt").read_text() == "aaa"


@pytest.mark.parametrize("shell", RUNNABLE)
def test_script_never_overwrites(suggest, tmp_path, shell):
    atlas, root, plan = suggest
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "out"}])
    script = _script(atlas, pid, shell, tmp_path)
    write_file(root / "out" / "a.txt", "mine")
    assert _run(shell, script).returncode != 0
    assert (root / "out" / "a.txt").read_text() == "mine" and (root / "inbox" / "a.txt").read_text() == "aaa"


@pytest.mark.parametrize("shell", RUNNABLE)
def test_script_with_unusual_names_is_readable_and_still_moves_the_right_files(suggest, tmp_path, shell):
    """腳本就是 observe 模式的核准畫面：看不見的字元要顯示出來，實際操作的仍是原本的檔案。"""
    atlas, root, plan = suggest
    names = ["\u202egpj.txt", "a\u200b.txt", "x\u0085\u009b2K.txt", "it's 👩\u200d💻.txt", "-n", "שלום.txt", " lead.txt"]
    for n in names:
        write_file(root / "inbox" / n, n)
    pid = plan([*({"op": "move", "source": f"inbox/{n}", "dest_dir": "out"} for n in names),
                {"op": "rename", "source": "box/sub", "name": "SUB"},
                {"op": "remove", "source": "inbox/a.txt"}],
               title="整理\x1b[8m\u202e", rationale="x" * 60 + " fa_move 'a' 'b' " + "y" * 200)
    script = _script(atlas, pid, shell, tmp_path)
    text = script.read_bytes().decode("utf-8-sig")
    assert not {"\x1b", "\u202e", "\u200b", "\x85", "\x9b"} & set(text)
    assert "inbox" in text and "<U+202E>gpj.txt" in text and "<U+001B>[8m" in text
    header = text.replace("\r\n", "\n").split("fa_root=" if shell != "powershell" else "$FaRoot")[0]
    assert all(ln.startswith(("#", "fa_U")) and cell_width(ln) < 80 for ln in header.splitlines())
    r = _run(shell, script)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert {n: (root / "out" / n).read_text(encoding="utf-8") for n in names} == {n: n for n in names}
    assert "SUB" in os.listdir(root / "box")
    assert (root / ".fileatlasdelete" / str(pid) / "inbox" / "a.txt").read_text() == "aaa"


@pytest.mark.skipif(not WINDOWS or "powershell" not in RUNNABLE, reason="名稱結尾的句點只有 Windows 會去掉")
def test_ps1_acts_on_names_ending_in_a_dot_or_space(suggest, tmp_path):
    """Windows 會把 clients. 當成 clients：腳本不能搬到另一個資料夾。"""
    atlas, root, plan = suggest
    write_file(root / "clients" / ".env", "SECRET")
    for n in ("clients.", "clients "):
        os.mkdir(f"\\\\?\\{root}\\{n}")
        with open(f"\\\\?\\{root}\\{n}\\decoy.txt", "w") as f:
            f.write("decoy")
    deep = "d" * 100
    write_file(root / "inbox" / deep / "x.txt", "deep")
    pid = plan([{"op": "move", "source": "clients.", "dest_dir": "out"}, {"op": "remove", "source": "clients "},
                {"op": "remove", "source": f"inbox/{deep}/x.txt"}])
    r = _run("powershell", _script(atlas, pid, "powershell", tmp_path))
    assert r.returncode == 0, r.stderr
    assert (root / "clients" / ".env").exists()
    assert os.listdir(f"\\\\?\\{root}\\out") == ["clients."]
    assert "clients " in os.listdir(root / ".fileatlasdelete" / str(pid))
    # tmp_path 的清除程式刪不掉這種名稱
    shutil.rmtree(f"\\\\?\\{root}")


def test_ps1_root_accepts_drives_and_shares():
    assert export._nt_root("D:\\") == "\\\\?\\D:"
    assert export._nt_root("\\\\nas\\photos") == "\\\\?\\UNC\\nas\\photos"
    assert _plain(export._nt_root("\\\\nas\\photos\\x")) == "\\\\nas\\photos\\x"


@pytest.mark.parametrize("name", ["..\\..\\evil.txt", "C:evil.txt", "a:stream", "a\x1b]52;c;x\x07.txt", "a\nb"])
def test_ps1_refuses_names_that_mean_something_else_on_windows(suggest, name):
    """在 Linux 上合法的檔名，組成 Windows 路徑後可能離開根目錄。"""
    atlas, _, plan = suggest
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    with atlas.sf() as s:
        e = s.scalar(select(Entry).where(Entry.rel_path == "inbox/a.txt"))
        e.name, e.rel_path = name, f"inbox/{name}"
        for op in plan_admin.get_plan(s, pid)[2]:
            op.src_rel_path = e.rel_path
        s.flush()
        with pytest.raises(plan_admin.PlanStateError, match="Windows 不允許的字元") as exc:
            export_script(s, pid, "ps1", "D:\\photos")
        assert "\x1b" not in str(exc.value)
        assert export_script(s, pid, "sh", "/srv/photos")  # sh 不受影響
        s.rollback()


# ---- 匯出時重新檢查敏感檔 -------------------------------------------------------


@pytest.mark.parametrize("rescan", [False, True])
@pytest.mark.parametrize("op", [
    {"op": "remove", "source": "inbox/a.txt"}, {"op": "remove", "source": "inbox"},
])
def test_export_refuses_files_that_became_sensitive(suggest, op, rescan):
    """建議沒有期限，腳本也不經過 Executor：使用者後來列為敏感的檔案，舊的建議不能再動它。"""
    atlas, _, plan = suggest
    pid = plan([op])
    atlas.reconfigure(sensitive=["a.txt"])
    if rescan:
        atlas.scan(full=True)
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="敏感檔"):
        export_script(s, pid, "sh")


def test_export_refuses_a_replaced_file_that_became_sensitive(suggest):
    atlas, root, plan = suggest
    write_file(root / "out" / "a.txt", "old")
    rules = {"replaceable": [{"ext": ["txt"]}]}
    atlas.reconfigure(**rules)
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "out", "replace": True}])
    atlas.reconfigure(**rules, sensitive=["out/*"])
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="敏感檔"):
        export_script(s, pid, "sh")


def test_export_refuses_a_folder_with_a_new_sensitive_file(suggest):
    atlas, root, plan = suggest
    pid = plan([{"op": "move", "source": "box/sub", "dest_dir": "out"}])
    write_file(root / "box" / "sub" / "deep" / ".env", "SECRET=1")
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="敏感檔"):
        export_script(s, pid, "sh")


# ---- 終端機的核准畫面 -----------------------------------------------------------


@pytest.mark.parametrize("columns", [60, 80, 121])
def test_agent_text_is_marked_on_every_terminal_row(suggest, capsys, monkeypatch, columns):
    """終端機自己折行時，下一行沒有「│」：agent 用空白對齊就能印出假的操作清單。"""
    from fileatlas.cli import _echo_plan

    atlas, _, plan = suggest
    fake = "#1 移到隔離區 temp/cache.tmp"
    text = "整理。" + " " * (240 - 6 - 5) + fake
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a" + " " * 200 + "FAKE.txt"}],
               title=text[:196] + "FAKE", rationale=text)
    monkeypatch.setenv("COLUMNS", str(columns))
    with atlas.sf() as s:
        _echo_plan(*plan_admin.get_plan(s, pid))
    out = capsys.readouterr().out.splitlines()
    assert all(cell_width(ln) < columns for ln in out if "位置" not in ln)
    assert all(ln.startswith("  │ ") for ln in out if "FAKE" in ln or "temp/cache" in ln or "移到隔離區" in ln)
    text = "".join(out).replace("  │ ", "")
    assert "FAKE.txt" in text and "cache.tmp" in text


# ---- CSV ----------------------------------------------------------------------


@pytest.mark.parametrize("text", ["=1+1", "+1", "-1", "@x", "\t=1", "\n=1", " =1", "＝1", "＋1", "－1", "＠x"])
def test_csv_cell_starting_like_a_formula_becomes_text(text):
    assert _cell(text).startswith("'")


@pytest.mark.parametrize("sep", [";", "\t", "\n", "; ", ';"', ';""'])
def test_csv_cell_stays_text_when_the_spreadsheet_splits_it(sep):
    """分隔符號是分號的地區，Excel 會把一格從分號拆開，後半段也不能變成公式。"""
    assert _cell(f'{{"target": "x{sep}=cmd()"}}') == f'{{"target": "x{sep}\'=cmd()"}}'


@pytest.mark.parametrize("v", ["2026-12-29T00:00:00Z", '{"offset": -5, "q": "a=b"}', "a; b", 3, None])
def test_ordinary_csv_cells_are_unchanged(v):
    assert _cell(v) == v
