import pytest
from pydantic import ValidationError

from fileatlas.config import Settings, load_settings


def test_yaml_is_loaded_and_env_overrides_it(tmp_path, monkeypatch):
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(
        "database_url: sqlite:///from-yaml.db\n"
        "targets:\n"
        "  - name: photos\n"
        "    root: /data/photos\n"
        "    max_mode: organize\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)
    s = load_settings(cfg)
    assert s.database_url == "sqlite:///from-yaml.db"
    assert s.target("photos").max_mode == "organize"
    assert s.target("photos").min_display == "clear"  # 預設值

    # 機密走環境變數，必須蓋過 YAML
    monkeypatch.setenv("FILEATLAS_DATABASE_URL", "postgresql+psycopg://u:p@h/db")
    assert load_settings(cfg).database_url == "postgresql+psycopg://u:p@h/db"


def test_example_config_is_valid():
    from pathlib import Path

    example = Path(__file__).resolve().parents[3] / "config" / "fileatlas.example.yaml"
    s = load_settings(example)
    assert {t.name for t in s.targets} == {"nas-photos", "projects"}
    assert s.target("projects").min_display == "masked"


def test_example_full_scan_runs_on_the_day_its_comment_says():
    # APScheduler 的數字 0 是星期一，和一般 crontab 不同；照範例設定的人會在上班日重讀整個 NAS
    from datetime import UTC, datetime
    from pathlib import Path

    from apscheduler.triggers.cron import CronTrigger

    example = Path(__file__).resolve().parents[3] / "config" / "fileatlas.example.yaml"
    assert "每週日 04:00 全量掃描" in example.read_text(encoding="utf-8")
    trigger = CronTrigger.from_crontab(load_settings(example).target("nas-photos").full_cron, timezone=UTC)
    assert trigger.get_next_fire_time(None, datetime(2026, 12, 31, tzinfo=UTC)).strftime("%a %H:%M") == "Sun 04:00"


def test_duplicate_target_names_are_rejected():
    with pytest.raises(ValidationError):
        Settings(targets=[{"name": "a", "root": "/x"}, {"name": "a", "root": "/y"}])


def test_invalid_mode_is_rejected():
    with pytest.raises(ValidationError):
        Settings(targets=[{"name": "a", "root": "/x", "max_mode": "delete-everything"}])


def test_tag_rules_normalise_and_classify_source():
    from fileatlas.config import TagRule

    t = TagRule(tag="照片", ext=[".JPG", "png"], mime=["Image/*"])
    assert (t.ext, t.mime, t.source) == (["jpg", "png"], ["image/*"], "type")
    assert TagRule(tag="專案", glob=["projects/**"]).source == "path"


@pytest.mark.parametrize("rule", [{"tag": "empty"}, {"tag": "has space", "ext": ["a"]}, {"tag": "a/b", "ext": ["a"]}])
def test_invalid_tag_rules_are_rejected(rule):
    from fileatlas.config import TagRule

    with pytest.raises(ValidationError):
        TagRule(**rule)


def test_misspelled_settings_are_named_instead_of_silently_using_defaults(tmp_path):
    """database 寫錯時會改用預設的資料庫、exclud 寫錯時會掃描不該掃描的資料夾，不提示就不會發現。"""
    from fileatlas.config import unknown_keys

    cfg = tmp_path / "fa.yaml"
    cfg.write_text("database: sqlite:///x.db\nPORT: 9000\nweb:\n  idle: 5\ntargets:\n  - {name: a, root: /a}\n"
                   "  - name: b\n    root: /b\n    exclud: [private]\n    full_policy: {windows: '01:00-02:00'}\n"
                   "    tag_rules:\n      - {tag: x, ext: [a], globs: [b]}\n", encoding="utf-8")
    assert unknown_keys(cfg) == ["database", "web.idle", "targets[2].exclud", "targets[2].full_policy.windows",
                                 "targets[2].tag_rules[1].globs"]
    cfg.write_text("? 'postgresql://u:secret@h/db'\n: 1\n", encoding="utf-8")
    assert unknown_keys(cfg) == ["?"]  # 寫錯格式時，不能把密碼當成欄位名稱印出來


def test_shipped_config_files_only_use_known_settings():
    from pathlib import Path

    from fileatlas.config import unknown_keys

    root = Path(__file__).parents[3]
    for f in ("config/fileatlas.example.yaml", "deploy/fileatlas.docker.yaml"):
        assert (root / f).is_file() and unknown_keys(root / f) == []


def test_cli_warns_about_unknown_settings_but_still_runs(tmp_path):
    from typer.testing import CliRunner

    from fileatlas.cli import app

    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: sqlite:///{(tmp_path / 'x.db').as_posix()}\nasks_before_run: false\n", encoding="utf-8")
    r = CliRunner().invoke(app, ["-c", str(cfg), "db", "migrate"])
    assert r.exit_code == 0 and "asks_before_run" in r.stderr and "asks_before_run" not in r.stdout
