"""設定 App 修改 YAML（D45）：只動要改的地方。設定檔是使用者親手維護的，註解或其他設定不見了不會有任何錯誤訊息。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from fileatlas.app import targets as mod
from fileatlas.app.control import ControlError
from fileatlas.app.targets import ConfigChanged, TargetsFile, check_root, permission_changes, set_value
from fileatlas.config import TargetConfig, load_settings

FULL = """\
# 我的設定
audit_days: 100   # 保留天數

targets:
  # 工作用
  - name: work
    root: "D:/work"
    cron: "0 3 * * *"  # 凌晨
    exclude:
      - "**/tmp"      # 暫存

  # 照片，不要動
  - name: photos
    root: D:/photos

# 網頁設定
web:
  idle_minutes: 10
"""


@pytest.fixture(autouse=True)
def _no_env_targets(monkeypatch):
    for k in list(os.environ):
        if k.upper().startswith("FILEATLAS_"):
            monkeypatch.delenv(k)


def make(tmp_path: Path, text: str) -> TargetsFile:
    p = tmp_path / "fileatlas.yaml"
    p.write_bytes(text.encode("utf-8"))
    return TargetsFile(p)


def read(f: TargetsFile) -> str:
    return f.path.read_bytes().decode("utf-8")


def test_edit_changes_only_the_edited_values(tmp_path):
    f = make(tmp_path, FULL)
    f.edit(f.snapshot().digest, "work", {"cron": "30 4 * * mon", "enabled": False})
    assert read(f) == FULL.replace('"0 3 * * *"', '"30 4 * * mon"').replace(
        "  - name: work\n", "  - name: work\n    enabled: false\n")
    assert Path(f"{f.path}.bak").read_text(encoding="utf-8") == FULL  # 改之前的那一份
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


def test_add_goes_after_the_last_folder_and_before_the_next_section(tmp_path):
    f = make(tmp_path, FULL)
    f.add(f.snapshot().digest, {"name": "new", "root": "D:/新 資料夾", "cron": "0 3 * * *"})
    assert read(f) == FULL.replace("    root: D:/photos\n",
                                   '    root: D:/photos\n  - name: "new"\n    root: "D:/新 資料夾"\n    cron: "0 3 * * *"\n')
    assert load_settings(f.path).target("new").root == Path("D:/新 資料夾")


INSTALLED = (Path(__file__).resolve().parents[3] / "deploy" / "inno" / "fileatlas.yaml").read_text(encoding="utf-8")


@pytest.mark.parametrize("text", [
    "", "# 只有註解\n", "audit_days: 5", "targets: []  # 還沒有\naudit_days: 5\n", "targets: []",
    "\ufefftargets: []\r\naudit_days: 5\r\n", INSTALLED, "targets:\n- name: a\n  root: D:/a",
])
def test_first_folder_can_be_added_to_any_starting_file(tmp_path, text):
    f = make(tmp_path, text)
    before = load_settings(f.path)
    f.add(f.snapshot().digest, {"name": "123", "root": "D:/x", "enabled": True})
    after = load_settings(f.path)
    assert after.targets[-1].name == "123" and len(after.targets) == len(before.targets) + 1
    assert after.audit_days == before.audit_days
    for line in text.replace("\ufeff", "").split("\n"):
        if "#" in line:
            assert line[line.index("#"):] in read(f)  # 註解都還在
    assert ("\r\n" in text) == ("\r\n" in read(f)) and text.startswith("\ufeff") == read(f).startswith("\ufeff")


def test_missing_file_is_created(tmp_path):
    f = TargetsFile(tmp_path / "sub" / "fileatlas.yaml")
    f.add(f.snapshot().digest, {"name": "a", "root": "D:/a"})
    assert [t.name for t in load_settings(f.path).targets] == ["a"]


def test_refuses_when_someone_edited_the_file_meanwhile(tmp_path):
    f = make(tmp_path, FULL)
    digest = f.snapshot().digest
    f.path.write_bytes((FULL + "# 剛加的\n").encode("utf-8"))
    with pytest.raises(ConfigChanged):
        f.edit(digest, "work", {"enabled": False})
    assert read(f).endswith("# 剛加的\n")


def test_invalid_result_leaves_the_file_alone(tmp_path):
    f = make(tmp_path, FULL)
    with pytest.raises(ControlError, match="排程"):
        f.edit(f.snapshot().digest, "work", {"cron": "99 99 * * *"})
    with pytest.raises(ControlError, match="重複"):
        f.add(f.snapshot().digest, {"name": "work", "root": "D:/other"})
    assert read(f) == FULL and [p.name for p in tmp_path.iterdir()] == ["fileatlas.yaml"]


def test_refuses_when_a_shared_anchor_would_change_another_folder(tmp_path):
    text = "targets:\n  - name: a\n    root: D:/a\n    cron: &c '0 3 * * *'\n  - name: b\n    root: D:/b\n    cron: *c\n"
    f = make(tmp_path, text)
    with pytest.raises(ControlError):
        f.edit(f.snapshot().digest, "b", {"cron": "0 5 * * *"})
    assert read(f) == text


def test_broken_or_environment_controlled_settings_are_read_only(tmp_path, monkeypatch):
    broken = make(tmp_path, "targets: [\n").snapshot()
    assert broken.settings is None and "設定檔有錯誤" in broken.reason
    f = make(tmp_path, FULL)
    monkeypatch.setenv("FILEATLAS_TARGETS", "[]")
    assert "環境變數" in f.snapshot().reason
    with pytest.raises(ControlError):
        f.edit(f.snapshot().digest, "work", {"enabled": False})


def test_advanced_settings_are_reported(tmp_path):
    text = FULL.replace("    root: D:/photos\n", "    root: D:/photos\n    exec_root: D:/rw\n")
    assert make(tmp_path, text).snapshot().advanced == {"work": [], "photos": ["exec_root"]}


def test_a_list_edit_keeps_the_other_items_and_their_comments(tmp_path):
    text = FULL.replace("      - \"**/tmp\"      # 暫存\n", "      - \"**/tmp\"      # 暫存\n      # 舊資料\n      - old\n")
    f = make(tmp_path, text)
    f.edit(f.snapshot().digest, "work", {"exclude": ["**/tmp", "*.iso"]})
    assert read(f) == text.replace("      - old\n", '      - "*.iso"\n')
    f.edit(f.snapshot().digest, "work", {"exclude": []})
    assert load_settings(f.path).target("work").exclude == []
    assert "    exclude: []\n      # 舊資料\n\n  # 照片，不要動\n" in read(f)
    f.edit(f.snapshot().digest, "work", {"exclude": ["a", "b"]})  # 清空之後還能再加
    assert load_settings(f.path).target("work").exclude == ["a", "b"]


@pytest.mark.parametrize("folder", [
    "  - name: a\n    root: D:/a  # 位置\n",
    "  - name: a\n    root: D:/a\n    full_policy:\n      window: \"01:00-06:00\"  # 半夜\n",
    "  - name: a\n    root: D:/a\n    full_policy: {window: \"01:00-06:00\"}\n",
    "  - name: a\n    root: D:/a\n    full_policy: {}\n",
    "  - {name: a, root: D:/a}\n",
])
def test_nested_values_can_be_set_however_the_file_is_written(tmp_path, folder):
    """每一種寫法都要能改；改一項不能把同一組的其他設定變回預設。"""
    f = make(tmp_path, f"targets:\n{folder}\n# 結尾\n")
    before = load_settings(f.path).target("a").full_policy
    after = f.edit(f.snapshot().digest, "a", {"full_policy.min_interval_hours": 48.0, "full_cron": "0 4 * * sun"}).target("a")
    assert (after.full_policy.min_interval_hours, after.full_policy.window) == (48, before.window)
    assert after.full_cron == "0 4 * * sun" and read(f).endswith("# 結尾\n")
    for line in folder.split("\n"):
        assert "#" not in line or line in read(f)
    after = f.edit(f.snapshot().digest, "a", {"full_policy.window": None, "full_cron": None}).target("a")
    assert after.full_policy.window is None and after.full_cron is None and after.full_policy.min_interval_hours == 48


def test_several_service_settings_are_saved_together(tmp_path):
    f = make(tmp_path, FULL)
    f.set(f.snapshot().digest, {"audit_days": 30, "web.idle_minutes": 20, "web.secure_cookie": True, "log.level": "DEBUG"})
    s = load_settings(f.path)
    assert (s.audit_days, s.web.idle_minutes, s.web.secure_cookie, s.log.level) == (30, 20, True, "DEBUG")
    assert read(f) == FULL.replace("audit_days: 100 ", "audit_days: 30 ").replace(
        "  idle_minutes: 10\n", "  idle_minutes: 20\n  secure_cookie: true\n") + '\nlog:\n  level: "DEBUG"\n'


def test_a_nested_setting_overridden_by_the_environment_is_refused(tmp_path, monkeypatch):
    """寫進檔案也不會生效：要說明是哪個環境變數，不能顯示已儲存。"""
    f = make(tmp_path, FULL)
    monkeypatch.setenv("FILEATLAS_WEB__IDLE_MINUTES", "7")
    with pytest.raises(ControlError, match="FILEATLAS_WEB__IDLE_MINUTES"):
        f.set(f.snapshot().digest, {"web.idle_minutes": 20})
    assert read(f) == FULL


@pytest.mark.parametrize("extra", [{}, {"max_mode": "full"}, {"max_mode": "observe", "max_rename": True},
                                   {"max_remove": "permanent", "allow_permanent_remove": True}])
@pytest.mark.parametrize("rename", [False, True])
@pytest.mark.parametrize("remove", ["none", "safe"])
def test_permissions_end_up_as_chosen_whatever_was_written_before(extra, rename, remove):
    """只改 max_mode 而沒理會既有的 max_rename／max_remove，畫面顯示關閉、實際仍開啟。"""
    cfg = TargetConfig(name="a", root="D:/a", **extra)
    new = TargetConfig.model_validate({**cfg.model_dump(), **permission_changes(cfg, rename, remove)})
    assert (new.max_perms.rename, new.max_perms.remove) == (rename, remove)


def test_unsafe_locations(tmp_path, monkeypatch):
    mine = tmp_path / "appdata"
    for d in (mine / "x", tmp_path / "a" / "sub", tmp_path / "ok", tmp_path / "sys" / "y"):
        d.mkdir(parents=True)
    monkeypatch.setattr(mod, "data_dir", lambda: mine)
    monkeypatch.setattr(mod, "config_dir", lambda: mine)
    monkeypatch.setattr(mod, "_system_dirs", lambda: [str(tmp_path / "sys")])
    monkeypatch.setattr(mod, "is_network_path", lambda p: p.endswith("ok"))
    others = [TargetConfig(name="sub", root=tmp_path / "a" / "sub")]

    def reject(path, words):
        with pytest.raises(ControlError, match=words):
            check_root(str(path), others, [])

    reject("relative/dir", "完整路徑")
    reject(tmp_path / "missing", "找不到")
    reject(mine / "x", "自己的資料夾")
    reject(tmp_path / "sys" / "y", "系統資料夾")
    reject(tmp_path / "a" / "sub", "重疊")
    reject(tmp_path / "a", "重疊")  # 上層也算
    assert check_root(str(tmp_path / "a"), [others[0].model_copy(update={"enabled": False})], [])[1] == []

    assert "網路" in check_root(f'"{tmp_path / "ok"}"', [], [])[1][0]  # 從檔案總管複製的路徑帶引號
    assert "使用者資料夾" in check_root(str(Path.home()), [], [])[1][0]
    assert "自己的檔案" in check_root(str(tmp_path), [], [])[1][0]
    monkeypatch.setattr(mod, "_system_dirs", lambda: [])
    disk = "C:\\" if sys.platform == "win32" else "/"
    assert "整顆磁碟" in check_root(disk, [], [])[1][0]


@pytest.mark.parametrize(("text", "expected"), [
    ("port: 1  # 註解\nrun_mode: resident\n", "port: 9000  # 註解\nrun_mode: resident\n"),
    ("port:\ntargets: []\n", "port: 9000\ntargets: []\n"),
    ("targets: []\n# 結尾的註解\n", "targets: []\n# 結尾的註解\n\nport: 9000\n"),
    ("", "port: 9000\n"),
])
def test_port_is_changed_in_place(text, expected):
    assert set_value(text, "port", 9000) == expected


RULES = """\
targets:
  - name: a
    root: D:/a
    tag_rules:                     # 說明
      - {tag: 照片, ext: [.JPG, png]}  # 相機
      # 工作文件
      - tag: 文件
        ext:
          - pdf
        glob: ["**/work/**"]
      - {tag: 影片, mime: ["video/*"]}
    max_mode: organize
"""


def test_rules_written_by_hand_stay_as_written_when_another_rule_changes(tmp_path):
    """.JPG 與 jpg 是同一條規則：只刪一條時，其他條的寫法與註解不能跟著改。"""
    f = make(tmp_path, RULES)
    rules = [r.model_dump() for r in load_settings(f.path).target("a").tag_rules]
    new = {"tag": "表格", "ext": ["xlsx"], "mime": [], "glob": []}
    after = f.edit(f.snapshot().digest, "a", {"tag_rules": [rules[0], rules[2], new]})
    assert [r.tag for r in after.target("a").tag_rules] == ["照片", "影片", "表格"]
    assert read(f) == RULES.replace('      - tag: 文件\n        ext:\n          - pdf\n        glob: ["**/work/**"]\n', "").replace(
        '["video/*"]}\n', '["video/*"]}\n      - {"ext": ["xlsx"], "tag": "表格"}\n')
    after = f.edit(f.snapshot().digest, "a", {"tag_rules": [], "replaceable": [{"ext": [], "mime": [], "glob": ["out/**"]}]})
    assert after.target("a").tag_rules == [] and after.target("a").replaceable[0].glob == ["out/**"]
    assert after.target("a").max_mode == "organize" and "# 工作文件" in read(f)
