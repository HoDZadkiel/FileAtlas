"""Windows 安裝程式（M16，D44）的設定要與程式一致：不一致時移除會漏掉或誤刪。真正的安裝與移除見
src/scripts/smoke_installer.py。"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest
import yaml

from fileatlas.config import (
    APP_NAME,
    PORTABLE_MARKER,
    Settings,
    data_dir,
    default_config_path,
)
from fileatlas.platform import service

INNO = Path(__file__).resolve().parents[3] / "deploy" / "inno"
ISS = (INNO / "fileatlas.iss").read_text(encoding="utf-8-sig")


def test_uninstaller_targets_the_same_task_and_data_folders_as_the_program():
    assert re.search(r"TaskName = '(.+?)'", ISS)[1] == service.TASK_NAME
    assert re.search(r'#define DataDir "(.+?)"', ISS)[1] == rf"{{localappdata}}\{APP_NAME}"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 的資料夾位置")
def test_config_and_data_live_in_the_folder_the_installer_manages():
    """platformdirs 的設定資料夾在 Windows 是 LOCALAPPDATA，不是 APPDATA：放錯的話起始設定不會被讀到。"""
    expected = Path(os.environ["LOCALAPPDATA"]) / APP_NAME
    assert default_config_path().parent == data_dir() == expected


def test_installed_copy_is_not_portable():
    """帶進 portable 標記的話，資料會寫在安裝資料夾，升級與移除就會碰到使用者的資料。"""
    excludes = re.search(r'Excludes: "(.+?)"', ISS)[1].split(",")
    assert {f"\\{PORTABLE_MARKER}", "\\fileatlas.yaml", "\\data"} <= set(excludes)


def test_app_id_never_changes():
    """AppId 變了，舊版就不會被升級，也會留下兩個移除項目；冒煙測試要找同一個項目。"""
    app_id = "{6D0B5C0E-3E0A-4B7B-9C51-0F6A2B8D7E44}"
    assert f"AppId={{{app_id}" in ISS  # Inno 用 {{ 表示 {
    assert app_id in (INNO.parents[1] / "src" / "scripts" / "smoke_installer.py").read_text(encoding="utf-8")


def test_prerelease_version_builds():
    """Windows 的檔案版本資訊只接受數字；直接用套件版本的話，0.2.0rc1 會編譯失敗。"""
    sys.path.insert(0, str(INNO.parents[1] / "src" / "scripts"))
    try:
        from build_exe import numeric_version
    finally:
        sys.path.pop(0)
    assert [numeric_version(v) for v in ("0.1.0", "0.2.0rc1", "1.0.0.dev3")] == ["0.1.0", "0.2.0", "1.0.0"]
    assert "VersionInfoVersion={#NumericVersion}" in ISS


def test_starter_config_is_valid_and_scans_nothing():
    """第一次安裝就可能勾選常駐：起始設定不能帶範例 target，否則會一直掃不存在的路徑。"""
    raw = yaml.safe_load((INNO / "fileatlas.yaml").read_text(encoding="utf-8"))
    assert Settings(**raw).targets == []


def test_trial_warning_is_shown_where_users_pick_the_folder():
    """不看文件的人也會經過安裝完成畫面與設定檔；少了警告就可能直接填整顆磁碟。"""
    labels = re.findall(r"^FinishedLabel(?:NoIcons)?=(.+)$", ISS, re.MULTILINE)
    texts = [*labels, (INNO / "fileatlas.yaml").read_text(encoding="utf-8"),
             (INNO.parents[1] / "config" / "fileatlas.example.yaml").read_text(encoding="utf-8")]
    assert len(labels) == 2 and all("【試用版】" in t and "不要指定整顆磁碟" in t for t in texts)


def test_disclaimer_must_be_accepted_before_installing():
    """完成頁的警告在檔案裝好之後才出現；風險要在安裝前就看到並同意。"""
    name = re.search(r"^LicenseFile=(.+)$", ISS, re.MULTILINE)[1].strip()
    raw = (INNO / name).read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # 沒有 BOM 的話 Inno 用 ANSI 讀，中文會變亂碼
    text = raw.decode("utf-8-sig")
    assert all(t in text for t in ("試用版", "不要指定整顆磁碟", "備份", "Apache License 2.0", "不附任何明示或默示的保證"))


def test_install_location_is_checked_on_every_path():
    """安靜安裝與 /DIR 不會停在選擇位置的頁面；只在頁面上檢查的話，程式可能裝進資料庫的資料夾，移除時一起刪掉。"""
    prepare = ISS[ISS.index("function PrepareToInstall"):ISS.index("function RunCli")]
    page = ISS[ISS.index("function NextButtonClick"):ISS.index("function UpdateReadyMemo")]
    assert "DirProblem" in prepare and "DirProblem" in page


def test_upgrade_shows_the_location_but_keeps_it():
    """整頁略過會讓人以為不能選位置；能改的話，升級後會留下兩份程式。"""
    assert re.search(r"^DisableDirPage=no$", ISS, re.MULTILINE)
    lock = ISS[ISS.index("procedure InitializeWizard"):ISS.index("function NextButtonClick")]
    assert "PrevAppDir" in lock and "DirEdit.ReadOnly := True" in lock and "DirBrowseButton.Enabled := False" in lock
