"""Windows 安裝程式的冒煙測試（M16，D44）：真的安裝、升級、移除，逐項確認有建立、有清除。

    python src/scripts/smoke_installer.py <out>/fileatlas-<版本>-windows-x64-setup.exe

會在目前的使用者帳號安裝再移除，並註冊排程工作 FileAtlas。已經有安裝版、排程工作或同名資料夾時拒絕執行，
不會動到既有的資料（平常有在用 FileAtlas 的電腦請在另一個 Windows 使用者帳號或 Windows 沙箱執行）。
不設定 FILEATLAS_* 環境變數：要驗證安裝程式放的設定檔，就是程式預設會讀的那一份。
只用標準函式庫，不依賴專案的 Python 環境。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import winreg
import xml.etree.ElementTree as ET
from pathlib import Path

APP_ID = "{6D0B5C0E-3E0A-4B7B-9C51-0F6A2B8D7E44}"  # 與 deploy/inno/fileatlas.iss 相同
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1"
NOTIFY_KEY = r"Control Panel\NotifyIconSettings"
TASK = "FileAtlas"
ICON_TASK = f"{TASK} Icon"
PORT = 8765
LOCAL, ROAMING = Path(os.environ["LOCALAPPDATA"]), Path(os.environ["APPDATA"])
APP = LOCAL / "Programs" / "FileAtlas"
SHORTCUT_CLI = ROAMING / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "FileAtlas 命令列.lnk"
SHORTCUT = ROAMING / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "FileAtlas 設定.lnk"


def step(msg: str) -> None:
    print(f"== {msg}", flush=True)


def check(ok: object, msg: str) -> None:
    if not ok:
        raise SystemExit(f"失敗：{msg}")
    print(f"   ok：{msg}", flush=True)


def key_exists(path: str) -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, path))
        return True
    except FileNotFoundError:
        return False


def task_target(name: str = TASK) -> str | None:
    """排程工作要執行的程式；沒有這個工作時回傳 None。"""
    res = subprocess.run(["schtasks", "/Query", "/TN", name, "/XML"], capture_output=True, check=False)
    if res.returncode != 0:
        return None
    text = res.stdout.decode("mbcs", errors="replace")
    root = ET.fromstring(text[text.index("<Task"):])
    return root.findtext(".//{*}Command")


def responding() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/healthz", timeout=3) as r:  # 固定的本機網址
            return r.status == 200
    except OSError:
        return False


def wait_for(cond, what: str, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise SystemExit(f"失敗：等不到{what}")
        time.sleep(1)
    print(f"   ok：{what}", flush=True)


def task_running() -> bool:
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                          f"(Get-ScheduledTask -TaskName {TASK} -TaskPath '\\').State"],
                         capture_output=True, text=True, check=False)
    return res.stdout.strip() == "Running"


def processes() -> list[str]:
    """安裝資料夾裡還在執行的 FileAtlas 行程（PID）。"""
    script = ("Get-CimInstance Win32_Process -Filter \"Name='fileatlas.exe' OR Name='fileatlasw.exe'\" | "
              f"Where-Object {{ $_.ExecutablePath -like '{APP}\\*' }} | ForEach-Object {{ $_.ProcessId }}")
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, text=True, check=True)
    return sorted(res.stdout.split())


def other_pids() -> list[str]:
    """代替別份 FileAtlas 的 ping（PID）。"""
    script = ("Get-CimInstance Win32_Process -Filter \"Name='ping.exe'\" | "
              "Where-Object { $_.CommandLine -like '*-n 900 127.0.0.1*' } | ForEach-Object { $_.ProcessId }")
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, text=True, check=True)
    return res.stdout.split()


def install(setup: Path, *extra: str, expect: int = 0, env: dict[str, str] | None = None,
            cli_fails: bool = False) -> None:
    log = setup.with_name("smoke-install.log")
    res = subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LANG=zh_tw", f"/LOG={log}", *extra],
                         check=False, timeout=600, env={**os.environ, **(env or {})})
    check(res.returncode == expect, f"安裝程式結束代碼 {res.returncode}（日誌 {log}）")
    # 安靜安裝會略過訊息方塊，只在日誌留下內容：不檢查的話，誤報「失敗」也測不出來
    shown = "排除問題後可在命令列執行" in log.read_text(encoding="utf-8-sig")
    check(shown == cli_fails, "只在命令失敗時顯示錯誤")


def uninstall(*extra: str, app: Path = APP) -> None:
    exe = app / "unins000.exe"
    res = subprocess.run([str(exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", *extra], check=False, timeout=300)
    check(res.returncode == 0, f"移除程式結束代碼 {res.returncode}")
    wait_for(lambda: not app.exists(), "安裝資料夾已刪除", 30)  # 移除程式最後才刪掉自己


def closed_to_others(folder: Path) -> bool:
    """Users 只有讀取，也沒有 Authenticated Users、Everyone 的權限。"""
    script = ("(Get-Acl -LiteralPath $env:FA_DIR).Access | ForEach-Object { "
              "$_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value + ' ' + [int]$_.FileSystemRights }")
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, text=True, check=True, env={**os.environ, "FA_DIR": str(folder)})
    rights = dict(line.split() for line in res.stdout.splitlines() if line.strip())
    write = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000
    return not int(rights.get("S-1-5-32-545", 0)) & write and not {"S-1-5-11", "S-1-1-0"} & set(rights)


def add_tray_setting(name: str, exe: Path) -> str:
    path = rf"{NOTIFY_KEY}\{name}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as k:
        winreg.SetValueEx(k, "ExecutablePath", 0, winreg.REG_SZ, str(exe))
    return path


def user_path() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return winreg.QueryValueEx(k, "Path")[0]
    except FileNotFoundError:
        return ""


def in_path(app: Path = APP) -> bool:
    return str(app).lower() in user_path().lower().split(";")


def check_removed() -> None:
    check(task_target() is None, "排程工作已刪除")
    check(task_target(ICON_TASK) is None, "圖示的排程工作已刪除")
    check(not processes(), "沒有殘留的行程")
    check(not key_exists(UNINSTALL_KEY), "「應用程式與功能」的項目已刪除")
    check(not SHORTCUT.exists() and not SHORTCUT_CLI.exists(), "開始功能表捷徑已刪除")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("setup", type=Path, help="build_exe.py --installer 產出的安裝程式")
    args = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    setup = args.setup.resolve()
    data = LOCAL / "fileatlas"
    config, db = data / "fileatlas.yaml", data / "fileatlas.db"

    if any(k.startswith("FILEATLAS_") for k in os.environ):
        raise SystemExit("請先清掉 FILEATLAS_* 環境變數：會蓋掉要驗證的預設位置")
    for p in (APP, data):
        if p.exists():
            raise SystemExit(f"{p} 已存在：為了不動到既有資料，不執行測試")
    if key_exists(UNINSTALL_KEY) or task_target() or responding():
        raise SystemExit(f"已經有安裝版、排程工作 {TASK}，或 {PORT} 埠上有 FileAtlas：不執行測試")
    tray_ours = add_tray_setting("fileatlas-smoke-ours", APP / "fileatlasw.exe")
    tray_other = add_tray_setting("fileatlas-smoke-other", LOCAL / "Programs" / "FileAtlasOther" / "fileatlasw.exe")

    path_before = user_path()

    try:
        step("全新安裝（不勾自動啟動）")
        install(setup)
        check(in_path(), "已加入使用者的 PATH")
        res = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "$env:Path = [Environment]::GetEnvironmentVariable('Path', 'User'); fileatlas --help"],
                             capture_output=True, check=False)
        check(res.returncode == 0, "終端機可以直接執行 fileatlas")
        check((APP / "fileatlas.exe").is_file() and (APP / "fileatlasw.exe").is_file(), "程式檔")
        check(not any((APP / n).exists() for n in ("portable", "data", "fileatlas.yaml")), "不是攜帶模式、沒有夾帶資料")
        check(SHORTCUT.is_file() and SHORTCUT_CLI.is_file() and key_exists(UNINSTALL_KEY), "捷徑與「應用程式與功能」的項目")
        check("targets: []" in config.read_text(encoding="utf-8"), "建立起始設定檔")
        check(db.is_file(), "資料庫已建立")
        check(task_target() is None, "沒勾選就不建立排程工作")

        step("再次安裝並勾選自動啟動：設定保留、服務有回應")
        sample = Path(tempfile.mkdtemp(prefix="fileatlas-smoke-"))
        (sample / "a.txt").write_text("FileAtlas\n", encoding="utf-8")
        config.write_text(f"targets:\n  - name: smoke\n    root: {json.dumps(str(sample))}\n", encoding="utf-8")
        edited = config.read_bytes()
        res = subprocess.run([str(APP / "fileatlas.exe"), "scan", "smoke"], capture_output=True, check=False)
        check(res.returncode == 0, "安裝版讀得到這份設定檔裡的 target")
        install(setup, "/TASKS=resident")
        check(config.read_bytes() == edited, "設定檔沒有被覆蓋")
        check(not list(APP.glob("*.old")), "沒有留下舊版備份")
        check(user_path().lower().count(str(APP).lower()) == 1, "升級不會重複加入 PATH")
        check(Path(task_target() or "") == APP / "fileatlasw.exe", "排程工作指向安裝資料夾")
        check(Path(task_target(ICON_TASK) or "") == APP / "fileatlasw.exe", "登入時會放系統匣圖示")
        wait_for(responding, "常駐服務有回應")

        step("升級中途失敗：舊版還原，服務啟動回來")
        marker = APP / "_internal" / "old-version-only.txt"
        marker.write_text("舊版才有的檔案", encoding="utf-8")
        with (APP / "fileatlas.example.yaml").open("rb"):  # 開著的檔案不能被取代，安裝程式會放棄並復原
            install(setup, expect=5)
        check(marker.is_file() and (APP / "fileatlas.exe").is_file() and (APP / "fileatlasw.exe").is_file(),
              "舊版的檔案都還在")
        check(not list(APP.glob("*.old")), "沒有留下備份")
        wait_for(responding, "服務重新啟動（舊版）")

        step("服務執行中升級：換掉檔案後自動啟動回來")
        before = processes()
        stale = APP / "_internal" / "old-version-only.txt"
        stale.write_text("舊版才有的檔案", encoding="utf-8")
        subprocess.run(["schtasks", "/Delete", "/TN", ICON_TASK, "/F"], check=True, capture_output=True)  # 舊版沒有圖示
        install(setup)
        check(Path(task_target(ICON_TASK) or "") == APP / "fileatlasw.exe", "從沒有圖示的舊版升級會補上")
        check(not stale.exists() and not list(APP.glob("*.old")), "舊版的程式庫檔案與備份已清掉")
        check(config.read_bytes() == edited, "設定檔沒有被覆蓋")
        wait_for(responding, "服務重新啟動")
        check(before and not set(before) & set(processes()), "是新的行程")

        step("移除（預設保留資料）")
        uninstall()
        check_removed()
        check(not responding(), "服務已停止")
        check(user_path().rstrip(";") == path_before.rstrip(";"), "PATH 恢復成安裝前的內容")
        check(config.read_bytes() == edited and db.is_file(), "設定與資料庫保留")
        check(not key_exists(tray_ours), "這個程式的系統匣設定已刪除")
        check(key_exists(tray_other), "其他程式的系統匣設定沒有動到")

        step("別份 FileAtlas 的排程工作不受安裝與移除影響；/DELETEDATA 刪除資料")
        other = r"C:\Windows\System32\where.exe"  # 只是用來辨識，不會執行
        subprocess.run(["schtasks", "/Create", "/TN", TASK, "/TR", other, "/SC", "ONCE", "/ST", "00:00", "/F"],
                       check=True, capture_output=True)
        install(setup)
        uninstall("/DELETEDATA")
        check(task_target() == other, "別份的排程工作還在")

        step("改由安裝版常駐，但設定失敗：別份的服務啟動回來")
        subprocess.run(["schtasks", "/Create", "/TN", TASK, "/TR", r"C:\Windows\System32\ping.exe -n 900 127.0.0.1",
                        "/SC", "ONCE", "/ST", "00:00", "/F"], check=True, capture_output=True)
        subprocess.run(["schtasks", "/Run", "/TN", TASK], check=True, capture_output=True)
        wait_for(task_running, "別份的服務執行中", 30)
        before = other_pids()
        install(setup, "/TASKS=resident", env={"FILEATLAS_CONFIG": str(LOCAL / "fileatlas-smoke-missing.yaml")},
                cli_fails=True)
        check((task_target() or "").endswith("ping.exe"), "排程工作沒有被改掉")
        wait_for(task_running, "別份的服務又在執行", 30)
        check(before and not set(before) & set(other_pids()), "確實停止過再啟動")
        subprocess.run(["schtasks", "/End", "/TN", TASK], check=True, capture_output=True)
        uninstall("/DELETEDATA")
        subprocess.run(["schtasks", "/Delete", "/TN", TASK, "/F"], check=True, capture_output=True)
        check_removed()
        check(not data.exists(), "設定與資料已刪除")

        step("自訂安裝位置：擋下不安全的位置，升級留在原位置")
        base = Path(tempfile.mkdtemp(prefix="fileatlas-smoke-dir-"))
        used, custom = base / "used", base / "我的 程式"
        used.mkdir()
        (used / "mine.txt").write_text("使用者的檔案", encoding="utf-8")
        for bad in (data, LOCAL, used):  # 資料庫的資料夾、它的上層、已有其他檔案
            install(setup, f"/DIR={bad}", expect=1)
        check(not data.exists() and [p.name for p in used.iterdir()] == ["mine.txt"], "被擋下時沒有寫入任何檔案")
        install(setup, f"/DIR={custom}")
        check((custom / "fileatlas.exe").is_file() and not APP.exists(), "安裝到自訂位置")
        install(setup)
        check((custom / "fileatlas.exe").is_file() and not APP.exists(), "升級留在自訂位置")
        uninstall("/DELETEDATA", app=custom)
        check_removed()
        check(not data.exists(), "設定與資料已刪除")

        step("使用者資料夾以外的位置：只有自己可以修改；上層會被別人換掉時擋下")
        outside = Path(os.environ["SystemDrive"] + "\\") / f"fileatlas-smoke-{os.getpid()}"
        check(not outside.exists(), f"{outside} 還不存在")
        custom = outside / "FileAtlas"
        install(setup, f"/DIR={custom}")
        for folder in (outside, custom, custom / "_internal"):
            check(closed_to_others(folder), f"其他帳號不能修改 {folder}")
        install(setup)
        check((custom / "fileatlas.exe").is_file(), "升級留在原位置")
        uninstall("/DELETEDATA", app=custom)
        check_removed()
        wait_for(lambda: not outside.exists(), "一起建立的上層資料夾也刪除了", 30)
        outside.mkdir()  # 直接建立的資料夾，所有登入的帳號都能修改
        install(setup, f"/DIR={custom}", expect=1)
        check(not custom.exists() and not data.exists(), "被擋下時沒有寫入任何檔案")
        outside.rmdir()
        for tmp in (sample, base):  # 失敗時留著，方便查看
            shutil.rmtree(tmp)
    finally:
        for k in (tray_ours, tray_other):
            if key_exists(k):
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, k)
    step("全部通過")


if __name__ == "__main__":
    main()
