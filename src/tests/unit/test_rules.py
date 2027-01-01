from pathlib import Path

from fileatlas.config import TargetConfig
from fileatlas.surveyor.rules import Rules


def rules(**kw) -> Rules:
    return Rules(TargetConfig(name="t", root=Path("."), **kw))


def test_exclude_matches_directory_at_any_depth_including_top_level():
    r = rules(exclude=["**/node_modules"])
    assert r.evaluate("node_modules", "dir").excluded
    assert r.evaluate("web/app/node_modules", "dir").excluded
    assert not r.evaluate("web/app/src", "dir").excluded


def test_default_sensitive_patterns_match_basename_anywhere():
    r = rules()
    assert r.evaluate(".env", "file").sensitive
    assert r.evaluate("svc/config/.env.production", "file").sensitive
    assert r.evaluate("home/.ssh/id_rsa", "file").sensitive
    assert not r.evaluate("docs/environment.md", "file").sensitive


def test_include_filters_files_but_never_hides_directories():
    # 資料夾一律展開，否則底下符合 include 的檔案永遠找不到
    r = rules(include=["**/*.jpg"])
    assert r.evaluate("2024/trip", "dir").excluded is False
    assert r.evaluate("2024/trip/a.jpg", "file").excluded is False
    assert r.evaluate("2024/trip/notes.txt", "file").excluded is True


def test_quarantine_dir_is_always_excluded():
    r = rules(include=["**"])
    assert r.evaluate(".fileatlasdelete", "dir").excluded
    assert r.evaluate(".fileatlasdelete/1/a.txt", "file").excluded


def test_old_and_default_quarantine_dirs_stay_excluded_when_another_is_configured():
    # 升級前移入舊目錄的項目、改過 quarantine_dir 之前的項目，都不能被當成新檔案掃回索引
    r = rules(include=["**"], quarantine_dir="_trash")
    for rel in ("_trash/1/a.txt", ".fileatlasdelete/2/a.txt", ".fileatlas-quarantine/3/a.txt"):
        assert r.evaluate(rel, "file").excluded, rel
    assert not r.evaluate("fileatlasdelete.txt", "file").excluded


def test_case_insensitive_targets_ignore_case_in_patterns():
    assert rules(exclude=["**/Thumbs.db"], case_sensitive=False).evaluate("a/thumbs.DB", "file").excluded
    assert not rules(exclude=["**/Thumbs.db"], case_sensitive=True).evaluate("a/thumbs.DB", "file").excluded


def test_matching_a_long_path_gives_the_same_answer_as_matching_every_pattern_on_it():
    """只看名稱的樣式改為只比對最後一段；結果必須與整條路徑一起比對時相同。"""
    from itertools import product

    from wcmatch import glob

    from fileatlas.config import BUILTIN_EXCLUDE, DEFAULT_SENSITIVE

    patterns = ["*.tmp", "**/x", "a/**", "**/a/b", "**", "**/**", "**/", "a**", ".env*", "a/*.txt", "/a", "a/", "[ab]", "**/[ab]",
                "?", "*", "!b", "", "x\\*", *BUILTIN_EXCLUDE, *DEFAULT_SENSITIVE]
    names = ["a", "b", "x", "x*", ".env.local", "b.TXT", "c.tmp", "~$d", "A", ".aws", "credentials", "!b", "n\\m", " ", "é"]
    paths = [*names, *map("/".join, product(names, names)), *map("/".join, product(names[:6], repeat=3))]
    flags = glob.GLOBSTAR | glob.DOTGLOB | glob.MATCHBASE | glob.FORCEUNIX
    for fold in (False, True):
        r = rules(case_sensitive=not fold)
        for p in patterns:
            whole = glob.compile([p], flags=flags | (glob.IGNORECASE if fold else 0))
            assert [r.matches(x, [p]) for x in paths] == [whole.match(x) for x in paths], p


def test_builtin_patterns_do_not_look_at_the_whole_path():
    """路徑可以長到數千個字元；每個樣式都從頭比對的話，一次就要十毫秒以上，而一份計畫有一千個操作。"""
    from fileatlas.surveyor.rules import _split

    r = rules()
    assert not r.positional and not _split(tuple(r._exclude))[1] and not _split(tuple(r._include))[1]


def test_combined_patterns_match_the_same_names_as_one_by_one():
    """名稱樣式合成一個正規表示式比對：結果要和逐一比對相同，否則敏感檔會漏掉。"""
    from wcmatch import glob

    from fileatlas.config import BUILTIN_EXCLUDE, DEFAULT_SENSITIVE
    from fileatlas.surveyor.rules import _match

    patterns = [*BUILTIN_EXCLUDE, *DEFAULT_SENSITIVE, "[ab]*", "é*", "a|b", "{a,b}", "!(a)", "\\*a", "*.txt", "?", "K"]
    names = ["a", "A", "é", "É", ".env", ".ENV.local", "id_rsa", "X.KEY", "a|b", "{a,b}", "*a", "b\n", "x.key\n", "ſ", "K",
             "k", "~$a", "Thumbs.db", "node_modules", "c.TXT", "[a]", ".", "..", "a b"]
    base = glob.GLOBSTAR | glob.DOTGLOB | glob.MATCHBASE | glob.FORCEUNIX
    for flags in (base, base | glob.IGNORECASE):
        for name in names:
            for p in patterns:
                one = glob.globmatch(name, p.removeprefix("**/"), flags=flags)
                assert bool(_match(name, (p,), flags)) == one, (name, p)
                assert bool(_match(f"x/{name}", ("zz", p, "yy*"), flags)) == one, (name, p)
