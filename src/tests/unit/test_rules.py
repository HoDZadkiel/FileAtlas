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
