"""檔案系統存取的安全性：操作到的必須是索引中的那一個項目、不經由連結離開掃描範圍、敏感檔一律不讀內容。"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
from sqlalchemy import func, select

from fileatlas.config import DEFAULT_SENSITIVE, TargetConfig
from fileatlas.executor.paths import folder_digest, is_within
from fileatlas.extractors.pipeline import run_job
from fileatlas.platform import fs
from fileatlas.store.models import EntryText, Feature
from fileatlas.surveyor import rules as rules_mod
from fileatlas.surveyor import runner as runner_mod
from fileatlas.surveyor.moves import Rec, match_moves
from fileatlas.surveyor.rules import Rules
from tests.conftest import link_dir, write_file
from tests.integration.test_executor import ws  # noqa: F401 — fixture

windows_only = pytest.mark.skipif(os.name != "nt", reason="只有 Windows 會去掉名稱結尾的空白與句點")
posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows 沒有 FIFO 檔案")


def literal(path: Path, *names: str) -> str:
    """不經過名稱正規化的路徑，才能建立 'Reports ' 這種名稱。"""
    return "\\".join(["\\\\?\\" + str(path), *names]) if os.name == "nt" else os.path.join(path, *names)


def make(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


# ---- 名稱結尾的空白與句點 ---------------------------------------------------


@windows_only
@pytest.mark.parametrize("given, expect", [
    ("C:\\x\\Reports ", "\\\\?\\C:\\x\\Reports "),
    ("C:\\x\\Reports.\\a ", "\\\\?\\C:\\x\\Reports.\\a "),
    ("C:/x/./y/../z/", "\\\\?\\C:\\x\\z"),
    ("C:\\", "\\\\?\\C:\\"),
    ("\\\\srv\\share\\dir. ", "\\\\?\\UNC\\srv\\share\\dir. "),
    ("//srv/share", "\\\\?\\UNC\\srv\\share"),
    ("\\\\?\\C:\\x\\Reports ", "\\\\?\\C:\\x\\Reports "),
    ("\\\\?\\UNC\\srv\\share\\a.", "\\\\?\\UNC\\srv\\share\\a."),
])
def test_long_path_prefix_keeps_names_as_they_are_on_disk(given, expect):
    assert fs.to_os_path(given) == expect


@windows_only
def test_relative_paths_are_resolved_against_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    drive = os.path.splitdrive(tmp_path)[0]
    assert fs.to_os_path("a\\b ") == fs.to_os_path(f"{drive}a\\b ") == f"\\\\?\\{tmp_path}\\a\\b "
    assert fs.to_os_path(".") == f"\\\\?\\{tmp_path}"
    assert fs.to_os_path("\\a ") == f"\\\\?\\{drive}\\a "


@pytest.mark.parametrize("name", ["Reports ", "Reports.", "Reports. ."])
def test_removing_a_lookalike_folder_leaves_the_real_one_alone(ws, name):  # noqa: F811
    """使用者核准的是移除 'Reports '，被移走的就必須是它，不能是旁邊的 'Reports'；還原也要回到原名。"""
    atlas, root, plan, ex = ws
    write_file(root / "Reports" / "real.txt", "real")
    make(literal(root, name, "decoy.txt"), "decoy")
    atlas.scan()
    assert {"Reports/real.txt", f"{name}/decoy.txt"} <= atlas.paths()
    pid = plan([{"op": "remove", "source": name}])
    assert ex.execute(pid) == "succeeded"
    assert sorted(n for n in os.listdir(literal(root)) if n.startswith("Reports")) == ["Reports"]
    assert (root / "Reports" / "real.txt").read_text() == "real"
    ex.undo(pid)
    with open(literal(root, name, "decoy.txt"), encoding="utf-8") as f:
        assert f.read() == "decoy"
    assert (root / "Reports" / "real.txt").read_text() == "real"


def test_lookalike_file_is_read_and_moved_as_itself(ws):  # noqa: F811
    """列舉、讀取、搬移都要指向同一個項目：'server.key.' 不是敏感檔，但動到的不能是 server.key。"""
    atlas, root, plan, ex = ws
    write_file(root / "server.key", "SECRET-KEY")
    make(literal(root, "server.key."), "harmless12")  # 大小相同，只比大小看不出來
    atlas.scan()
    assert atlas.entry("server.key").hash_xx is None and atlas.entry("server.key.").hash_xx
    assert ex.execute(plan([{"op": "rename", "source": "server.key.", "name": "server.txt"}])) == "succeeded"
    assert (root / "server.key").read_text() == "SECRET-KEY" and (root / "server.txt").read_text() == "harmless12"


def test_folder_digest_tells_lookalike_names_apart(tmp_path):
    write_file(tmp_path / "a" / "x", "1")
    before = folder_digest(literal(tmp_path / "a"))
    os.rename(literal(tmp_path / "a", "x"), literal(tmp_path / "a", "x "))
    assert folder_digest(literal(tmp_path / "a")) != before


def test_link_check_looks_at_the_item_itself(tmp_path):
    """'evil ' 是通往外面的連結、'evil' 是普通資料夾：檢查的必須是前者。"""
    root, out = tmp_path / "root", tmp_path / "out"
    (root / "evil").mkdir(parents=True)
    out.mkdir()
    link_dir(root / "tmp-link", out)
    os.rename(literal(root, "tmp-link"), literal(root, "evil "))
    try:
        assert is_within(str(root), literal(root, "evil"))
        assert not is_within(str(root), literal(root, "evil "))
    finally:
        os.rename(literal(root, "evil "), literal(root, "tmp-link"))


# ---- 列舉之後被換掉的項目 ---------------------------------------------------


@pytest.fixture
def swapped(tmp_path):
    """root/d 是通往範圍外的連結（模擬列舉之後才被換上）。"""
    root = tmp_path / "root"
    write_file(tmp_path / "out" / "s.txt", "secret")
    write_file(root / "ok" / "a.txt", "fine")
    link_dir(root / "d", tmp_path / "out")
    return fs.to_os_path(str(root))


def test_files_are_not_opened_through_a_link(swapped):
    with pytest.raises(OSError):
        fs.open_readonly(os.path.join(swapped, "d", "s.txt"), swapped)
    with pytest.raises(OSError):  # 沒有給 root 時，整條路徑都不能有連結
        fs.open_readonly(os.path.join(swapped, "d", "s.txt"))
    with fs.open_readonly(os.path.join(swapped, "ok", "a.txt"), swapped) as f:
        assert f.read() == b"fine"


def test_folders_are_not_listed_through_a_link(swapped):
    with pytest.raises(OSError):
        fs.list_dir(os.path.join(swapped, "d"), root=swapped)
    entries, errors = fs.list_dir(os.path.join(swapped, "ok"), root=swapped)
    assert [e.name for e in entries] == ["a.txt"] and errors == []


def test_followed_links_and_a_root_reached_through_a_link_still_work(tmp_path, swapped):
    """使用者自己開啟 follow_symlinks、或把掃描資料夾設在連結上，都是合法的。"""
    with fs.open_readonly(os.path.join(swapped, "d", "s.txt"), swapped, follow_symlinks=True) as f:
        assert f.read() == b"secret"
    assert [e.name for e in fs.list_dir(os.path.join(swapped, "d"), True, root=swapped)[0]] == ["s.txt"]
    link_dir(tmp_path / "alias", tmp_path / "root")
    alias = fs.to_os_path(str(tmp_path / "alias"))
    assert {e.name for e in fs.list_dir(alias, root=alias)[0]} == {"ok", "d"}
    assert [e.name for e in fs.list_dir(os.path.join(alias, "ok"), root=alias)[0]] == ["a.txt"]
    with fs.open_readonly(os.path.join(alias, "ok", "a.txt"), alias) as f:
        assert f.read() == b"fine"


def test_unknown_final_path_falls_back_to_checking_every_level(swapped, monkeypatch):
    """有些檔案系統問不到實際路徑：改成逐層檢查，結論要一樣。"""
    monkeypatch.setattr(fs, "_final_path", lambda _fd: None)
    fs._final_root.cache_clear()
    with fs.open_readonly(os.path.join(swapped, "ok", "a.txt"), swapped) as f:
        assert f.read() == b"fine"
    with pytest.raises(OSError):
        fs.open_readonly(os.path.join(swapped, "d", "s.txt"), swapped)
    fs._final_root.cache_clear()


@pytest.mark.parametrize("scan_via_link", [False, True])
def test_folder_swapped_for_a_link_during_the_scan_is_not_indexed(tmp_path, make_atlas, monkeypatch, scan_via_link):
    root = tmp_path / "root"
    write_file(root / "top.txt", "t")
    write_file(root / "swap" / "mine.txt", "m")
    write_file(tmp_path / "out" / "private.txt", "private")
    if scan_via_link:
        link_dir(tmp_path / "alias", root)
    atlas = make_atlas(tmp_path / "alias" if scan_via_link else root)
    assert atlas.scan().errors == 0
    real = runner_mod.list_dir

    def swap_after_root(os_dir, *args):
        result = real(os_dir, *args)
        if (root / "swap" / "mine.txt").exists():
            os.rename(root / "swap", tmp_path / "away")
            link_dir(root / "swap", tmp_path / "out")
        return result

    monkeypatch.setattr(runner_mod, "list_dir", swap_after_root)
    run = atlas.scan()
    assert not any("private" in p for p in atlas.paths()) and run.errors == 1
    assert "swap/mine.txt" in atlas.paths()  # 看不到的子樹不能當成被刪除


def test_folder_swapped_before_extraction_is_not_read(tmp_path, make_atlas, monkeypatch):
    root = tmp_path / "root"
    write_file(root / "swap" / "a.txt", "mine")
    write_file(tmp_path / "out" / "a.txt", "PRIV")
    atlas = make_atlas(root, content_index=True)

    def swap_then_read(job, *args):
        if (root / "swap").exists() and not (tmp_path / "away").exists():
            os.rename(root / "swap", tmp_path / "away")
            link_dir(root / "swap", tmp_path / "out")
        return run_job(job, *args)

    monkeypatch.setattr(runner_mod, "run_job", swap_then_read)
    assert atlas.scan().errors == 1
    assert atlas.entry("swap/a.txt").hash_xx is None
    with atlas.sf() as s:
        assert s.scalar(select(func.count()).select_from(EntryText)) == 0


@posix_only
def test_fifo_in_place_of_a_file_does_not_block(tmp_path):
    os.mkfifo(tmp_path / "report.txt")
    done = []

    def work():
        with pytest.raises(OSError):
            fs.open_readonly(str(tmp_path / "report.txt"), str(tmp_path))
        done.append(True)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(5)
    assert done


@windows_only
def test_listing_does_not_leave_the_folder_locked(tmp_path):
    (tmp_path / "d").mkdir()
    fs.list_dir(str(tmp_path / "d"), root=str(tmp_path))
    os.rename(tmp_path / "d", tmp_path / "e")


# ---- 敏感檔 -----------------------------------------------------------------


def rules(**kw) -> Rules:
    return Rules(TargetConfig(name="t", root=Path("."), **kw))


@pytest.mark.parametrize("name", ["SERVER.KEY", "Cert.PEM", ".ENV", "BACKUP.KDBX", "ID_RSA"])
def test_sensitive_patterns_ignore_case_even_where_the_file_system_does_not(name):
    # 從 Windows 匯出的金鑰常是大寫副檔名，放到 Linux 上仍是同一種機密
    assert rules(case_sensitive=True).evaluate(f"a/{name}", "file").sensitive


@pytest.mark.parametrize("path", [
    "id_ecdsa", "id_dsa", "id_ecdsa_sk", ".netrc", "_netrc", ".pgpass", ".git-credentials", "putty.ppk", "app.jks",
    "release.keystore", ".npmrc", ".pypirc", "credentials.json", ".aws/credentials", "home/.aws/credentials",
    ".kube/config", "home/.docker/config.json",
])
def test_common_credential_files_are_sensitive_by_default(path):
    assert rules().evaluate(path, "file").sensitive


def test_ordinary_files_are_not_sensitive_by_default():
    for path in ("docs/environment.md", "app/config.json", "config", "docs/credentials.md", "keys/readme.txt"):
        assert not rules().evaluate(path, "file").sensitive, path


def test_everything_below_a_sensitive_folder_is_sensitive():
    # 使用者把 private 列為敏感，指的是裡面的東西
    r = rules(sensitive=["private"])
    assert r.evaluate("private", "dir").sensitive and r.evaluate("a/Private/b/c.txt", "file").sensitive
    assert not r.evaluate("a/private.txt", "file").sensitive and not r.evaluate("a/b/c.txt", "file").sensitive


def test_sensitive_files_outside_include_are_still_recognised():
    v = rules(include=["*.txt"]).evaluate("a/.env", "file")
    assert v.excluded and v.sensitive


def test_deep_folders_do_not_repeat_the_work_for_every_level(monkeypatch):
    calls, real = [], rules_mod._compile

    class Counting:
        def __init__(self, patterns, flags):
            self.m = real(patterns, flags)

        def match(self, rel_path):
            calls.append(rel_path)
            return self.m.match(rel_path)

    monkeypatch.setattr(rules_mod, "_compile", Counting)
    r = rules()
    path = "d"
    for _ in range(300):
        r.evaluate(path, "dir")
        path += "/d"
    assert len(calls) < 300 * 5


def test_saved_default_list_gets_the_patterns_added_later():
    """設定 App 加自訂樣式時會把當時的內建清單寫進 YAML；升級後新增的內建樣式也要對這些人生效。"""
    old = [".env*", "*.key", "*.pem", "id_rsa*", "id_ed25519*", "*.kdbx", "*.pfx", "*.p12"]
    t = TargetConfig(name="t", root=Path("."), sensitive=[*old, "secrets/**"])
    assert set(t.sensitive) == {*DEFAULT_SENSITIVE, "secrets/**"} and len(t.sensitive) == len(set(t.sensitive))
    # 自己選過的清單照舊：給定時取代預設清單
    assert TargetConfig(name="t", root=Path("."), sensitive=["*.key"]).sensitive == ["*.key"]
    kept = [x for x in DEFAULT_SENSITIVE if x != "credentials.json"]
    assert TargetConfig(name="t", root=Path("."), sensitive=kept).sensitive == kept


def test_content_extracted_earlier_is_dropped_once_the_file_counts_as_sensitive(tmp_path, make_atlas):
    """升級或改規則之後，已經在索引裡的內容特徵要在下次增量掃描清掉，不必等全量掃描。"""
    root = tmp_path / "root"
    write_file(root / "vault" / "notes.txt", "password hunter2")
    write_file(root / "vault" / "deep" / "more.txt", "password hunter3")
    atlas = make_atlas(root, content_index=True, sensitive=[])
    atlas.scan()
    assert atlas.entry("vault/deep/more.txt").hash_xx
    atlas.reconfigure(content_index=True, sensitive=["vault"])
    atlas.scan()
    for rel in ("vault/notes.txt", "vault/deep/more.txt"):
        e = atlas.entry(rel)
        assert e.is_sensitive and e.hash_xx is None and e.extract_sig is None
    with atlas.sf() as s:
        assert s.scalar(select(func.count()).select_from(EntryText)) == 0
        assert s.scalar(select(func.count()).select_from(Feature)) == 0


# ---- 大小寫實測 -------------------------------------------------------------


def test_file_deleted_during_the_case_probe_does_not_decide_the_answer(tmp_path, monkeypatch):
    """檔案剛好消失時，反轉大小寫的名稱當然也找不到；不能因此認定檔案系統區分大小寫（排除規則會跟著變寬鬆）。"""
    truth = fs.probe_case_sensitive(str(write_file(tmp_path / "ref" / "abc").parent))
    victim = write_file(tmp_path / "p" / "abc")
    real = os.stat

    def vanish(path, **kw):
        if str(path).endswith("ABC") and victim.exists():
            os.remove(victim)
        return real(path, **kw)

    monkeypatch.setattr(fs.os, "stat", vanish)
    assert fs.probe_case_sensitive(str(victim.parent)) is None
    write_file(victim)
    write_file(tmp_path / "p" / "other")  # 還有別的檔案可以判斷時，用別的檔案得到正確答案
    assert fs.probe_case_sensitive(str(victim.parent)) is truth


# ---- 搬移配對的處理量 -------------------------------------------------------


def _rec(i: int, path: str, kind: str, h: str | None = None) -> Rec:
    return Rec(i, path, path.rsplit("/", 1)[-1], kind, 1, 1, h, None, None)


def test_many_files_in_a_deep_folder_do_not_slow_down_move_matching():
    """每個檔案不能各自重組所有上層路徑：能寫入共享資料夾的人可以用深層資料夾讓掃描收不了尾。"""
    n = 1500
    chain = ["/".join("d" * (i + 1)) for i in range(n)]
    added = [_rec(i, "new/" + p, "dir") for i, p in enumerate(chain)]
    added += [_rec(10_000 + i, f"new/{chain[-1]}/f{i}", "file", f"h{i}") for i in range(400)]
    deleted = [_rec(20_000 + i, "old/" + p, "dir") for i, p in enumerate(chain)]
    deleted += [_rec(30_000 + i, f"old/{chain[-1]}/f{i}", "file", f"h{i}") for i in range(400)]
    t0 = time.perf_counter()
    matches = match_moves(deleted, added, False)
    assert time.perf_counter() - t0 < 1.5
    assert len(matches) == len(added)  # 每一層資料夾與每個檔案都要配到


def test_folder_votes_count_files_in_subfolders():
    added = [_rec(1, "n", "dir"), _rec(2, "n/s", "dir"),
             *(_rec(10 + i, f"n/s/f{i}", "file", f"h{i}") for i in range(4)), _rec(20, "n/new", "file", "x")]
    deleted = [_rec(101, "o", "dir"), _rec(102, "o/s", "dir"),
               *(_rec(110 + i, f"o/s/f{i}", "file", f"h{i}") for i in range(4))]
    got = {(m.old_id, m.new_id) for m in match_moves(deleted, added, False)}
    assert {(101, 1), (102, 2)} <= got  # 5 個檔案中 4 個指向 o：剛好 80%
    added.append(_rec(21, "n/new2", "file", "y"))
    got = {(m.old_id, m.new_id) for m in match_moves(deleted, added, False)}
    assert (101, 1) not in got and (102, 2) in got
