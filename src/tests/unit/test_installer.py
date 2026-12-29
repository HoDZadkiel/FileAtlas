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
    assert re.search(r"\bTaskName = '(.+?)'", ISS)[1] == service.TASK_NAME
    assert re.search(r"IconTaskName = '(.+?)'", ISS)[1] == service._icon_task()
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


def test_cli_error_is_shown_only_when_the_command_fails():
    """少了 begin…end 的話，資料庫升級成功也會跳出「失敗」，而且原因與指令都是空白。"""
    body = ISS[ISS.index("function RunCli"):ISS.index("procedure SaveLanguage")]
    failed = re.search(r"if not Result then\n  begin\n(.+?)\n  end;\nend;", body, re.DOTALL)
    assert failed and "SuppressibleMsgBox" in failed[1] and body.count("MsgBox(") == 1


def test_autostart_is_a_choice_that_defaults_to_off():
    """預設不自動啟動；升級時也不能把使用者停用的常駐開回來。"""
    tasks = dict(re.findall(r'^Name: "(noautostart|resident)";.*Flags: ([\w ]+);', ISS, re.MULTILINE))
    assert tasks == {"noautostart": "exclusive", "resident": "exclusive unchecked"}
    assert "UsePreviousTasks=no" in ISS


def test_only_a_first_install_adds_to_path_by_default():
    """升級預設不勾：從設定 App 直接升級是安靜安裝，不能改到使用者先前沒有同意的 PATH。"""
    tasks = dict(re.findall(r'^Name: "(addpath|addpathlater)"; Description: "\{cm:AddPathTask\}"; (.+)$', ISS, re.MULTILINE))
    assert tasks == {"addpath": "Check: not IsUpgrade", "addpathlater": "Flags: unchecked; Check: IsUpgrade and not InPath"}


def test_uninstall_takes_the_folder_out_of_path():
    uninstall = ISS[ISS.index("procedure CurUninstallStepChanged"):]
    assert "RemoveFromPath;" in uninstall and "ChangesEnvironment=yes" in ISS


def test_settings_open_after_setup_unless_unticked():
    """全新安裝與升級的完成頁都預設勾選開啟設定；安靜安裝不開視窗。"""
    flags = re.findall(r'^Filename: "\{app\}\\fileatlasw\.exe"; Parameters: "app"; Description.*Flags: ([\w ]+);', ISS, re.MULTILINE)
    assert flags == ["nowait postinstall skipifsilent"] * 2


def test_project_page_is_reachable_from_the_wizard():
    assert '#define ProjectUrl "https://github.com/HoDZadkiel/FileAtlas"' in ISS
    assert "AddProjectButton;" in ISS[ISS.index("procedure InitializeWizard"):ISS.index("function NextButtonClick")]


def _languages() -> dict[str, dict[str, str]]:
    """[Languages] 的每一行：名稱 → MessagesFile、LicenseFile。"""
    return {name: {"messages": messages, "license": license_}
            for name, messages, license_ in re.findall(
                r'^Name: "(\w+)"; MessagesFile: "(.+?)"; LicenseFile: "(.+?)"$', ISS, re.MULTILINE)}


def _path(name: str) -> Path:
    return INNO.joinpath(*name.split("\\"))


def _section(isl: Path, section: str) -> dict[str, str]:
    raw = isl.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # 沒有 BOM 的話 Inno 用 ANSI 讀，非英文會變亂碼
    body = re.search(rf"^\[{section}\]$(.*?)(?=^\[|\Z)", raw.decode("utf-8-sig").replace("\r\n", "\n"),
                     re.MULTILINE | re.DOTALL)
    return dict(line.split("=", 1) for line in body[1].splitlines() if "=" in line and not line.startswith(";"))


def _product_isl(language: str) -> Path:
    """這個產品自己的文字：MessagesFile 的最後一個檔。"""
    return _path(_languages()[language]["messages"].split(",")[-1])


def _starter_configs() -> dict[str, Path]:
    return {lang: _path(source) for source, lang in re.findall(
        r'^Source: "([^"]+)"; DestDir: "\{#DataDir\}"; DestName: "fileatlas\.yaml"; Languages: (\w+); '
        r'Flags: onlyifdoesntexist uninsneveruninstall$', ISS, re.MULTILINE)}


def test_every_language_has_the_same_messages():
    """少一個 key 編譯不會失敗得很明顯，參數不一致則是執行到那一步才出錯。"""
    assert set(_languages()) == {"en", "zh_tw", "zh_cn", "ja"}
    reference = _section(_product_isl("zh_tw"), "CustomMessages")
    for language in _languages():
        for section in ("CustomMessages", "Messages"):
            expected = _section(_product_isl("zh_tw"), section)
            actual = _section(_product_isl(language), section)
            assert set(expected) <= set(actual)
            for key, text in expected.items():
                assert sorted(re.findall(r"%\d", text)) == sorted(re.findall(r"%\d", actual[key])), (language, key)
        assert set(_section(_product_isl(language), "CustomMessages")) == set(reference)
    # Inno 沒附簡體中文：自己寫的那份要和繁體中文涵蓋一樣多
    for section in ("Messages", "CustomMessages"):
        assert set(_section(INNO / "ChineseSimplified.isl", section)) == \
            set(_section(INNO / "ChineseTraditional.isl", section))


def test_every_referenced_message_exists():
    used = set(re.findall(r"\{cm:(\w+)", ISS)) | set(re.findall(r"CustomMessage\('(\w+)'\)", ISS))
    used |= set(re.findall(r"RunCli\('[^']+', '(\w+)'\)", ISS))
    assert used == set(_section(_product_isl("zh_tw"), "CustomMessages"))


def test_script_has_no_user_visible_chinese():
    """文字寫在 .iss 裡的話，其他語言的使用者會看到中文。註解與日誌不用翻。"""
    for line in ISS.splitlines():
        code = "" if line.lstrip().startswith(";") else line.split("//")[0]
        if "Log(" not in code and not code.lstrip().startswith("#error"):
            assert not re.search("[\u3000-\u9fff\uff00-\uffef]", code), line


def test_language_file_matches_what_the_app_reads():
    codes = [_section(_product_isl(n), "CustomMessages")["LanguageCode"] for n in ("zh_tw", "zh_cn", "en", "ja")]
    assert codes == ["zh-Hant", "zh-Hans", "en", "ja"]
    assert r"{#DataDir}\language" in ISS


def test_shortcuts_of_other_languages_are_removed_on_upgrade():
    """換語言升級不能留下兩個捷徑；刪到目前語言自己的名稱，沒勾桌面捷徑的升級就會弄丟它。"""
    script = (INNO / "lang" / "shortcuts.iss").read_text(encoding="utf-8-sig")
    deleted = re.findall(r'^Type: files; Name: "\{(\w+)\}\\(.+?)\.lnk"; Languages: (.+)$', script, re.MULTILINE)
    for key, places in (("SettingsShortcut", ("userprograms", "userdesktop")), ("CommandShortcut", ("userprograms",))):
        names = {n: _section(_product_isl(n), "CustomMessages")[key] for n in _languages()}
        for place in places:
            for name in names.values():
                others = {n for n, own in names.items() if own != name}
                assert any(p == place and f == name and set(langs.split()) == others for p, f, langs in deleted), name


def test_starter_config_is_valid_and_scans_nothing():
    """第一次安裝就可能勾選常駐：起始設定不能帶範例 target，否則會一直掃不存在的路徑。"""
    configs = _starter_configs()
    assert set(configs) == set(_languages())
    parsed = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in configs.values()]
    assert all(raw == parsed[0] for raw in parsed)  # 只有註解不同
    assert Settings(**parsed[0]).targets == []


TRIAL_WARNING = {"zh_tw": ("【試用版】", "不要指定整顆磁碟"), "zh_cn": ("【试用版】", "不要指定整个磁盘"),
                 "en": ("[Trial version]", "Do not select an entire drive"),
                 "ja": ("【試用版】", "ドライブ全体")}


def test_trial_warning_is_shown_where_users_pick_the_folder():
    """不看文件的人也會經過安裝完成畫面與設定檔；少了警告就可能直接填整顆磁碟。"""
    example = (INNO.parents[1] / "config" / "fileatlas.example.yaml").read_text(encoding="utf-8")
    assert all(part in example for part in TRIAL_WARNING["zh_tw"])
    for language, warning in TRIAL_WARNING.items():
        messages = _section(_product_isl(language), "Messages")
        for text in (messages["FinishedLabel"], messages["FinishedLabelNoIcons"],
                     _starter_configs()[language].read_text(encoding="utf-8")):
            assert all(part in text for part in warning), language


def test_disclaimer_must_be_accepted_before_installing():
    """完成頁的警告在檔案裝好之後才出現；風險要在安裝前就看到並同意。"""
    texts = {}
    for language, files in _languages().items():
        raw = _path(files["license"]).read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")  # 沒有 BOM 的話 Inno 用 ANSI 讀，中文會變亂碼
        texts[language] = raw.decode("utf-8-sig").replace("\r\n", "\n").strip()
        assert "Apache License 2.0" in texts[language]
    assert all(t in texts["zh_tw"] for t in ("試用版", "不要指定整顆磁碟", "備份", "不附任何明示或默示的保證"))
    assert len({len(t.split("\n\n")) for t in texts.values()}) == 1
    # 譯文逐行對應繁體中文版，只多一行「以繁體中文版為準」
    for language, prevails in (("zh_cn", "繁体中文版为准"), ("en", "Traditional Chinese version prevails"),
                               ("ja", "繁体字中国語版が優先")):
        lines = texts[language].split("\n")
        assert len(lines) == len(texts["zh_tw"].split("\n")) + 1 and prevails in lines[-1]


def test_install_location_is_checked_on_every_path():
    """安靜安裝與 /DIR 不會停在選擇位置的頁面；只在頁面上檢查的話，程式可能裝進資料庫的資料夾，移除時一起刪掉。"""
    prepare = ISS[ISS.index("function PrepareToInstall"):ISS.index("function RunCli")]
    page = ISS[ISS.index("function NextButtonClick"):ISS.index("function UpdateReadyMemo")]
    assert "DirProblem" in prepare and "DirProblem" in page


def test_the_program_folder_is_restricted_before_any_file_is_copied():
    """C:\\ 或資料磁碟底下新建的資料夾，預設所有帳號都能修改；先複製再收緊，中間仍可能被放進別的程式庫。"""
    assert re.search(r'^Name: "\{app\}"; AfterInstall: ProtectInstallDir$', ISS, re.MULTILINE)
    assert ISS.index("[Dirs]") < ISS.index("[Files]")  # Inno 也是先處理 [Dirs]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 的權限")
def test_the_restricted_folder_is_writable_only_by_this_user(tmp_path):
    """以安裝程式實際使用的 icacls 參數，套用在所有登入的帳號都能修改的資料夾。"""
    import subprocess

    from fileatlas.platform.acl import replaceable_by_others

    icacls = service.system_tool("icacls")
    folder = tmp_path / "FileAtlas"
    folder.mkdir()
    subprocess.run([icacls, str(tmp_path), "/grant", "*S-1-5-11:(OI)(CI)M"], check=True, capture_output=True)
    assert replaceable_by_others([folder]) == folder
    code = ISS[ISS.index("procedure RestrictDir"):ISS.index("procedure ProtectInstallDir")]
    user = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    grants = [user + ":(OI)(CI)F", *re.findall(r'"(\*S-[^"]+)"', code)]
    assert len(grants) == 4 and "':(OI)(CI)F\"" in code.replace(" ", "")
    listed = subprocess.run([icacls, str(folder)], check=True, capture_output=True, encoding="oem").stdout
    assert "(I)" in listed  # 安裝程式靠這個判斷還沒收緊
    subprocess.run([icacls, str(folder), "/inheritance:r", "/grant:r", *grants], check=True, capture_output=True)
    (folder / "a.dll").touch()
    assert replaceable_by_others([folder, folder / "a.dll"]) not in (folder, folder / "a.dll")
    assert "(I)" not in subprocess.run([icacls, str(folder)], check=True, capture_output=True, encoding="oem").stdout


def test_a_guessed_location_must_belong_to_this_user():
    """排程工作與執行中的行程可能是其他帳號的：照單全收的話，會裝進他準備好的資料夾。"""
    lost = ISS[ISS.index("function LostInstall"):ISS.index("function InitializeSetup")]
    assert lost.count("IsOurs(OwnerOf(") == 3  # 資料夾、unins000.exe、fileatlas.exe


def test_upgrade_shows_the_location_but_keeps_it():
    """整頁略過會讓人以為不能選位置；能改的話，升級後會留下兩份程式。"""
    assert re.search(r"^DisableDirPage=no$", ISS, re.MULTILINE)
    lock = ISS[ISS.index("procedure InitializeWizard"):ISS.index("function NextButtonClick")]
    assert "PrevAppDir" in lock and "DirEdit.ReadOnly := True" in lock and "DirBrowseButton.Enabled := False" in lock


def test_upgrade_checks_read_the_record_of_this_installer():
    """讀錯項目的話，擋不下降版，也不會顯示目前的版本。"""
    app_id = re.search(r"^AppId=\{(\{.+\})$", ISS, re.MULTILINE)[1]
    assert re.search(r"UninstallKey = '(.+?)'", ISS)[1].endswith(f"\\{app_id}_is1")


def test_direct_upgrade_reopens_the_settings_window():
    """安靜安裝不會執行完成頁的項目：少了這一行，按下升級後 FileAtlas 就消失了。"""
    assert re.search(r"^Filename: \"\{app\}\\fileatlasw\.exe\"; Parameters: \"app\"; Flags: nowait skipifnotsilent; "
                     r"Check: HasParam\('/REOPEN'\)$", ISS, re.MULTILINE)
    source = (INNO.parents[1] / "src" / "fileatlas" / "app" / "update.py").read_text(encoding="utf-8")
    assert '"/REOPEN"' in source


def test_finishing_an_upgrade_does_not_repeat_the_first_steps():
    """升級後設定都還在，完成頁再教「加入資料夾、建立 API key」會讓人以為資料不見了；試用版的提醒仍要保留。"""
    assert re.search(r"if \(CurPageID = wpFinished\) and not FirstInstall then\s+"
                     r"WizardForm\.FinishedLabel\.Caption := FmtMessage\(CustomMessage\('FinishedKept'\)", ISS)
    for language in _languages():
        first = _section(_product_isl(language), "Messages")
        kept = _section(_product_isl(language), "CustomMessages")["FinishedKept"]
        trial = first["FinishedLabelNoIcons"].split("%n%n", 1)[1]
        assert kept.endswith(trial) and "yaml" not in kept
