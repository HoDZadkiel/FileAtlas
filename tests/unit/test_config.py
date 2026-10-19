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

    example = Path(__file__).resolve().parents[2] / "config" / "fileatlas.example.yaml"
    s = load_settings(example)
    assert {t.name for t in s.targets} == {"nas-photos", "projects"}
    assert s.target("projects").min_display == "masked"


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
