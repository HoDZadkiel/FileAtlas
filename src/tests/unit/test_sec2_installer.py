"""安裝程式選擇資料夾與排程工作的規則：直接執行 deploy/inno/fileatlas.iss 裡的程式碼（見 tests/pascal.py），
資料夾、權限與 Windows API 都是真的，只有 Inno 的精靈、訊息與工作排程器是假的。

程式會在使用者登入時自動執行，所以這台電腦的其他帳號不能改寫安裝資料夾，也不能把它整個換掉。
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path
from types import SimpleNamespace

import pytest

from fileatlas.platform import acl, service
from tests.pascal import PascalError, Record, Ref, Script, _Exit

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 安裝程式")

ISS = (Path(__file__).resolve().parents[3] / "deploy" / "inno" / "fileatlas.iss").read_text(encoding="utf-8-sig")
EVERYONE_MODIFY = "*S-1-1-0:(OI)(CI)M"
SOMEONE_ELSE = "S-1-5-21-111-222-333-1001"  # 不存在的帳號


def icacls(path: Path, *args: str) -> None:
    subprocess.run([service.system_tool("icacls"), str(path), *args], check=True, capture_output=True)


def allow(path: Path, *sids: str) -> None:
    """只留使用者自己與 sids 完全控制；icacls 不接受沒有對應帳號的 SID。"""
    api, scope = _windows_api(), {}
    names = [Ref(scope, n) for n in ("sd", "present", "dacl", "defaulted")]
    sddl = "D:P" + "".join(f"(A;OICI;FA;;;{sid})" for sid in (me(), *sids))
    assert api["ConvertSddl"](sddl, 1, names[0], 0) and api["GetSecurityDescriptorDacl"](*names)
    assert api["SetNamedSecurityInfo"](str(path), 1, 0x80000004, None, None, names[2].value, None) == 0


def me() -> str:
    raw = acl._current_user()
    return "S-1-5-" + "-".join(str(int.from_bytes(raw[i:i + 4], "little")) for i in range(8, len(raw), 4))


def _windows_api() -> dict:
    """fileatlas.iss 宣告的外部函式；參數照 .iss 的宣告轉成 ctypes。"""
    k32, adv = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("advapi32", use_last_error=True)
    ptr, dword, text = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p

    class Attributes(ctypes.Structure):
        _fields_ = [("n", dword), ("sd", ptr), ("inherit", dword)]

    def fn(lib, name: str, result, *types):  # noqa: ANN001, ANN202
        f = getattr(lib, name)
        f.restype, f.argtypes = result, types
        return f

    def refs(f):  # noqa: ANN001, ANN202
        f.refs = True
        return f

    get_security = fn(adv, "GetFileSecurityW", ctypes.c_bool, text, dword, ptr, dword, ptr)
    to_descriptor = fn(adv, "ConvertStringSecurityDescriptorToSecurityDescriptorW", ctypes.c_bool, text, dword, ptr, ptr)
    get_dacl = fn(adv, "GetSecurityDescriptorDacl", ctypes.c_bool, ptr, ptr, ptr, ptr)
    set_security = fn(adv, "SetNamedSecurityInfoW", dword, text, ctypes.c_int, dword, ptr, ptr, ptr, ptr)
    create_dir = fn(k32, "CreateDirectoryW", ctypes.c_bool, text, ptr)
    create_file = fn(k32, "CreateFileW", ptr, text, dword, dword, ptr, dword, dword, ptr)
    final_path = fn(k32, "GetFinalPathNameByHandleW", dword, ptr, text, dword, dword)
    lookup = fn(adv, "LookupAccountSidW", ctypes.c_bool, ptr, ptr, ptr, ptr, ptr, ptr, ptr)
    close, free = fn(k32, "CloseHandle", ctypes.c_bool, ptr), fn(k32, "LocalFree", ptr, ptr)

    def val(x):  # noqa: ANN001, ANN202
        return x.value if isinstance(x, Ref) else x

    @refs
    def GetFileSecurity(path, info, buffer, size, needed):  # noqa: ANN001, ANN202, N802
        data, n = ctypes.create_string_buffer(max(val(size), 1)), dword()
        ok = get_security(val(path), info, data, val(size), ctypes.byref(n))
        if ok:
            buffer.value = bytearray(data.raw[:n.value])
        needed.value = n.value
        return ok

    @refs
    def ConvertSddl(sddl, revision, descriptor, size):  # noqa: ANN001, ANN202, N802
        p = ptr()
        ok = to_descriptor(val(sddl), revision, ctypes.byref(p), None)
        descriptor.value = p.value
        return ok

    @refs
    def GetSecurityDescriptorDacl(descriptor, present, dacl, defaulted):  # noqa: ANN001, ANN202, N802
        a, p, b = dword(), ptr(), dword()
        ok = get_dacl(val(descriptor), ctypes.byref(a), ctypes.byref(p), ctypes.byref(b))
        dacl.value = p.value
        return ok

    def CreateDirectory(path, attributes):  # noqa: ANN001, ANN202, N802
        a = Attributes(ctypes.sizeof(Attributes), attributes.descriptor, attributes.inherit)
        return create_dir(path, ctypes.byref(a))

    def OpenFile(*args):  # noqa: ANN002, ANN202, N802
        h = create_file(*args)
        return 0xFFFFFFFF if h == ptr(-1).value else h

    @refs
    def GetFinalPathNameByHandle(handle, path, size, flags):  # noqa: ANN001, ANN202, N802
        buf = ctypes.create_unicode_buffer(size)
        n = final_path(val(handle), buf, size, flags)
        path.value = buf.value.ljust(size, "\0")
        return n

    @refs
    def LookupAccountSid(system, sid, name, name_size, domain, domain_size, use):  # noqa: ANN001, ANN202, N802
        a, b, n, d, u = (ctypes.create_unicode_buffer(512), ctypes.create_unicode_buffer(512),
                         dword(512), dword(512), dword())
        return lookup(None, bytes(sid.value), a, ctypes.byref(n), b, ctypes.byref(d), ctypes.byref(u))

    return {"GetFileSecurity": GetFileSecurity, "ConvertSddl": ConvertSddl, "CreateDirectory": CreateDirectory,
            "GetSecurityDescriptorDacl": GetSecurityDescriptorDacl, "OpenFile": OpenFile,
            "SetNamedSecurityInfo": set_security, "GetFinalPathNameByHandle": GetFinalPathNameByHandle,
            "LookupAccountSid": LookupAccountSid, "CloseHandle": close, "LocalFree": free,
            "GetDriveType": k32.GetDriveTypeW, "DLLGetLastError": ctypes.get_last_error}


class Setup:
    """disk 當成一顆磁碟的根目錄：真正的上層（使用者的暫存資料夾）在每台電腦上的權限不同。"""

    def __init__(self, disk: Path, target: Path) -> None:
        self.disk, self.target, self.log, self.shown = disk, target, [], []
        self.silent = False
        self.local = disk / "Local"
        self.tasks: list[SimpleNamespace] = []
        edit = SimpleNamespace(text="", readonly=True, color=0)
        self.form = SimpleNamespace(prevappdir="", diredit=edit, selectdirbrowselabel=SimpleNamespace(caption=""),
                                    dirbrowsebutton=SimpleNamespace(enabled=False))
        self.script = Script(ISS, {**_windows_api(), **self._inno()})

    def _inno(self) -> dict:
        def refs(f):  # noqa: ANN001, ANN202
            f.refs = True
            return f

        def leave() -> None:
            raise _Exit

        def fail(text: str) -> None:
            raise PascalError(text)

        def parent(path: str) -> str:
            return path if Path(path) == self.disk else str(Path(path).parent)

        @refs
        def set_length(var, n) -> None:  # noqa: ANN001
            n = n.value if isinstance(n, Ref) else n
            cur = var.value
            var.value = cur[:n] + (bytearray(max(n - len(cur), 0)) if isinstance(cur, bytearray) else " " * (n - len(cur)))

        def constant(text: str) -> str:
            return text.replace("{localappdata}", str(self.local)).replace("{#DataDir}", str(self.local / "fileatlas"))

        def find(pattern: str, rec: Record) -> bool:
            try:
                rec.left = [".", "..", *os.listdir(pattern[:-1])]
            except OSError:
                return False
            return find_next(rec)

        def find_next(rec: Record) -> bool:
            if not rec.left:
                return False
            rec.name = rec.left.pop(0)
            return True

        def make(path: str) -> bool:
            try:
                os.mkdir(path)
            except OSError:
                return False
            return True

        def remove(path: str) -> bool:
            try:
                os.rmdir(path)
            except OSError:
                return False
            return True

        def quiet_box(text: str, *_: object) -> int:
            self.shown.append(text)
            return 1

        folder = SimpleNamespace(
            gettasks=lambda flags: SimpleNamespace(count=len(self.tasks), item=lambda i: self.tasks[i - 1]),
            deletetask=lambda name, flags: self.tasks.remove(next(t for t in self.tasks if t.name == name)))
        return {
            "UserSid": me, "Exit": leave, "RaiseException": fail, "Log": self.log.append, "SetLength": set_length,
            "Length": len, "Copy": lambda s, at, n: s[at - 1:at - 1 + n], "Pos": lambda sub, s: s.find(sub) + 1 if sub else 0,
            "Ord": lambda c: c if isinstance(c, int) else ord(c), "Lowercase": str.lower, "IntToStr": str, "StrToInt": int,
            "CompareText": lambda a, b: int(a.lower() != b.lower()), "SysErrorMessage": str,
            "DirExists": os.path.isdir, "FileExists": os.path.isfile, "ExtractFileDir": parent,
            "ExtractFileName": os.path.basename, "ExpandFileName": os.path.abspath, "ExpandConstant": constant,
            "AddBackslash": lambda p: p if not p or p.endswith("\\") else p + "\\",
            "RemoveBackslash": lambda p: p.rstrip("\\"), "RemoveQuotes": lambda p: p.strip('"'),
            "RemoveBackslashUnlessRoot": lambda p: p if len(p) == 3 else p.rstrip("\\"),
            "GetEnv": lambda n: str(self.disk / "Users" / "me") if n == "USERPROFILE" else os.environ.get(n, ""),
            "GetDateTimeString": lambda *_: "20260101", "CreateDir": make, "RemoveDir": remove,
            "FindFirst": find, "FindNext": find_next, "FindClose": lambda rec: None,
            "GetArrayLength": len, "SetArrayLength": refs(lambda var, n: var.value.__setitem__(
                slice(None), (var.value + [""] * n)[:n])),
            "CustomMessage": lambda key: key, "SetupMessage": str, "FmtMessage": lambda key, args: " ".join([key, *args]),
            "msgSelectDirBrowseLabel": "browse", "clWindow": 1, "clBtnFace": 2, "mbInformation": 0, "mbError": 1, "MB_OK": 0,
            "IDOK": 1, "MsgBox": quiet_box, "SuppressibleMsgBox": quiet_box, "WizardSilent": lambda: self.silent,
            "InstallDir": lambda: str(self.target), "WizardForm": self.form, "TaskFolder": folder,
        }

    def call(self, name: str, *args: object) -> object:
        return self.script.call(name, *args)

    def problem(self) -> str:
        """安裝前的兩次檢查；回傳訊息的 key，可以安裝時為空字串。"""
        text = self.call("DirProblem") or self.call("SecureInstallDir")
        return str(text).split(" ")[0]

    def installed(self, folder: Path) -> None:
        """讓 folder 看起來是安裝紀錄裡的位置。"""
        (folder / "_internal").mkdir(parents=True, exist_ok=True)
        for name in ("fileatlas.exe", "fileatlasw.exe", "unins000.exe"):
            (folder / name).write_bytes(b"MZ")
        self.form.prevappdir = str(folder)


@pytest.fixture
def disk(tmp_path):
    """一般資料磁碟的根目錄：其他帳號可以新增項目，也能修改裡面新建的資料夾，但不能刪除別人的。"""
    root = tmp_path / "disk"
    root.mkdir()
    icacls(root, "/inheritance:r", "/grant:r", f"*{me()}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F",
           "*S-1-5-11:(OI)(CI)(IO)M", "*S-1-5-11:(AD,WD,RX)")
    yield root
    icacls(root, "/reset", "/T", "/C", "/Q")


@pytest.fixture
def setup(disk):
    return Setup(disk, disk / "FileAtlas")


def others_can_write(path: Path) -> bool:
    return acl._others_have(acl._security(path), acl.WRITE, acl.TRUSTED | {acl._current_user()})


def test_a_new_folder_is_never_writable_by_others(setup, disk):
    """每一層都從建立的那一刻就限制權限，不是建立後再收緊。"""
    setup.target = disk / "New" / "Sub" / "FileAtlas"
    seen = []
    create = setup.script.builtins["createdirectory"]

    def spy(path, attributes):  # noqa: ANN001, ANN202
        ok = create(path, attributes)
        seen.append((path, others_can_write(Path(path))))
        return ok

    setup.script.builtins["createdirectory"] = spy
    assert setup.problem() == ""
    assert seen == [(str(p), False) for p in (disk / "New", disk / "New" / "Sub", setup.target)]
    (setup.target / "a.dll").touch()
    assert not others_can_write(setup.target / "a.dll")
    # [Dirs] 用這份清單登記，移除時才會連上層一起刪除
    assert [setup.call("NewDir", str(i)) for i in range(3)] == [p for p, _ in seen]
    assert not setup.call("HasNewDir", 3)


def test_folders_created_for_a_refused_install_are_removed(setup, disk):
    setup.target = disk / "New" / "FileAtlas"
    assert setup.problem() == ""
    setup.call("RemoveNewDirs")
    assert not (disk / "New").exists()


def test_a_folder_that_appears_after_the_check_is_not_trusted(setup, disk):
    """檢查之後才出現的資料夾不是這次建立的：不能接著用。"""
    assert setup.call("DirProblem") == ""
    setup.script.builtins["direxists"] = lambda p: os.path.isdir(p) and Path(p) != setup.target
    setup.target.mkdir()
    assert setup.call("SecureInstallDir").startswith("DirCannotProtect")


def test_every_other_grant_is_dropped_from_an_existing_folder(setup):
    """使用者以前把這個資料夾分享給別人：只去掉繼承的權限，明確給過的仍會留下。"""
    setup.target.mkdir()
    icacls(setup.target, "/grant", EVERYONE_MODIFY)
    assert setup.problem() == ""
    assert not others_can_write(setup.target)


def test_a_folder_without_inherited_entries_can_still_be_open_to_others(setup):
    setup.target.mkdir()
    icacls(setup.target, "/inheritance:r", "/grant:r", f"*{me()}:(OI)(CI)F", EVERYONE_MODIFY)
    assert setup.problem() == ""
    assert not others_can_write(setup.target)


def test_setup_stops_when_the_folder_cannot_be_restricted(setup):
    """資料夾屬於系統管理員、或磁碟沒有權限功能：只寫紀錄的話，程式會裝進別人能改的地方。"""
    setup.target.mkdir()
    setup.script.builtins["setnamedsecurityinfo"] = lambda *a: 5  # ERROR_ACCESS_DENIED
    assert setup.problem() == "DirCannotProtect"
    setup.script.builtins["setnamedsecurityinfo"] = lambda *a: 0  # 回報成功，實際上沒有改變
    assert setup.problem() == "DirCannotProtect"


@pytest.mark.parametrize("looks_installed", [False, True])
def test_a_folder_of_another_account_is_refused(setup, looks_installed):
    """有沒有 fileatlas.exe 都一樣：檔名不能證明是自己安裝的，擁有者也可以隨時改回權限。"""
    setup.target.mkdir()
    if looks_installed:
        setup.installed(setup.target)
    setup.script.builtins["usersid"] = SOMEONE_ELSE  # 從另一個帳號的角度看
    assert setup.problem() == "DirOtherOwner"


def test_unknown_owner_or_permissions_count_as_unsafe(setup, disk):
    setup.target.mkdir()

    def unreadable(path, *rest):  # noqa: ANN001, ANN002, ANN202
        path = path.value if isinstance(path, Ref) else path
        return False if Path(path) == hidden else real(path, *rest)

    unreadable.refs = True
    real = setup.script.builtins["getfilesecurity"]
    setup.script.builtins["getfilesecurity"] = unreadable
    hidden = setup.target
    assert setup.problem() == "DirOtherOwner"
    hidden = disk
    assert setup.problem() == "DirSharedParent"


def test_a_parent_that_others_can_replace_is_refused_for_a_new_install(setup, disk):
    """上層能被改名的話，整個安裝資料夾都可以換成別的；登入時就會執行換過的程式。"""
    apps = disk / "Apps"
    apps.mkdir()  # 沿用磁碟預設的權限：所有登入的帳號都能修改
    setup.target = apps / "FileAtlas"
    assert setup.problem() == "DirSharedParent"
    assert not setup.target.exists()


def test_an_upgrade_below_a_shared_parent_continues_with_a_warning(setup, disk):
    """程式本來就在那裡：擋下升級只會讓使用者留在舊版。安靜安裝不跳視窗，寫進紀錄。"""
    apps = disk / "Apps"
    apps.mkdir()
    setup.target = apps / "FileAtlas"
    setup.installed(setup.target)
    assert setup.problem() == ""
    assert not others_can_write(setup.target)  # 舊版沒有收緊的，升級時補上
    setup.call("WarnSharedParent")
    assert [t.split(" ")[0] for t in setup.shown] == ["UpgradeSharedParent"]
    setup.silent = True
    setup.call("WarnSharedParent")
    assert len(setup.shown) == 1 and any(t.startswith("UpgradeSharedParent") for t in setup.log)


def test_an_upgrade_is_refused_when_someone_else_put_a_file_in_the_folder(setup):
    setup.target.mkdir()
    setup.installed(setup.target)
    icacls(setup.target / "_internal", "/grant", EVERYONE_MODIFY)
    text = setup.call("SecureInstallDir")
    assert text == f"DirForeignItem {setup.target / '_internal'}"


def test_the_default_location_is_left_alone(setup):
    """使用者的 LocalAppData：不更動權限，也不因為上層或擁有者的特殊設定被擋。"""
    setup.target = setup.local / "Programs" / "FileAtlas"
    setup.local.mkdir()
    icacls(setup.local, "/grant", EVERYONE_MODIFY)
    assert setup.problem() == ""
    assert not setup.target.exists()  # 由 Inno 自己建立
    setup.target.mkdir(parents=True)
    setup.installed(setup.target)
    assert setup.problem() == ""
    assert not setup.shown


def test_a_link_must_be_replaced_by_its_real_location(setup, disk):
    """檢查的是連結指到的資料夾；登記連結的話，之後改指向別處就會執行那裡的程式。"""
    real = disk / "Real"
    real.mkdir()
    icacls(real, "/inheritance:r", "/grant:r", f"*{me()}:(OI)(CI)F")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(disk / "Link"), str(real)], check=True, capture_output=True)
    setup.target = disk / "Link" / "FileAtlas"
    assert setup.call("DirProblem") == f"DirIsLink {setup.target} {real / 'FileAtlas'}"
    setup.target = real / "FileAtlas"
    assert setup.problem() == ""


def test_the_data_folder_is_recognised_through_a_link(setup, disk):
    """移除程式時會刪除安裝資料夾：經過連結選到資料庫的位置，也要擋下。"""
    (setup.local / "fileatlas").mkdir(parents=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(disk / "Link"), str(setup.local)], check=True, capture_output=True)
    setup.target = disk / "Link" / "fileatlas" / "app"
    assert setup.problem() == "DirOverlap"


def test_an_account_that_no_longer_exists_does_not_block_the_drive(setup, disk):
    """重新安裝 Windows 後，資料磁碟的擁有者與權限仍是舊帳號的 SID：沒有人能用它登入，不能因此整顆磁碟都不能用。"""
    allow(disk, SOMEONE_ELSE)
    assert setup.problem() == ""
    # 同一個網域的帳號離線時也查不到，仍要當成別人
    allow(disk, me().rsplit("-", 1)[0] + "-99999")
    shutil.rmtree(setup.target)
    assert setup.problem() == "DirSharedParent"


def test_the_rules_match_the_service_page():
    """設定 App 的「服務」頁用 platform/acl.py 判斷；兩邊不同的話，剛裝好就會看到警告。"""
    script = Script(ISS, {})
    assert (script.globals["writerights"], script.globals["replacerights"], script.globals["rootreplacerights"]) == \
        (acl.WRITE, acl.REPLACE, acl.REPLACE & ~acl.DELETE)
    body = script.functions["isotheraccount"][2]
    trusted = {bytes(acl._sid(int(p[2]), *map(int, p[3:]))) for p in
               (s.split("-") for s in re.findall(r"'(S-1-\d+(?:-\d+)+)'", body[:body.index("end;")]))}
    assert trusted == acl.TRUSTED


def test_the_user_is_read_from_the_process_token(setup):
    """32 位元的安裝程式：TOKEN_USER 是 8 個位元組，後面接著 SID。"""
    raw = bytearray(8) + bytearray(acl._current_user())

    def token(handle, kind, buffer, size, needed):  # noqa: ANN001, ANN202
        buffer.value = raw
        return True

    token.refs = True
    setup.script.builtins.update(gettokeninformation=token, openprocesstoken=lambda *a: True, getcurrentprocess=0,
                                 closehandle=lambda h: True)
    del setup.script.builtins["usersid"]
    assert setup.call("UserSid") == me()


# ---- 尋找既有的 FileAtlas ----


def test_only_local_paths_are_opened(setup):
    """開啟網路位置會用使用者的帳號登入那台電腦；只是要找舊版，不需要連線。"""
    opened = []
    setup.script.builtins["fileexists"] = lambda p: opened.append(p) or False
    for path in (r"\\server\share\fileatlas.exe", r"\\?\UNC\server\share\fileatlas.exe", r"\\?\C:\x\fileatlas.exe",
                 "fileatlas.exe", "", rf"{os.environ['SystemDrive']}\Apps\fileatlas.exe"):
        setup.call("AddCopy", None, path)
    assert opened == [rf"{os.environ['SystemDrive']}\Apps\fileatlas.exe"]


def _lost(setup, *folders: Path) -> str:  # noqa: ANN001
    class Copies(list):
        count = len(folders)
        free = None

    setup.script.builtins["findcopies"] = Copies(map(str, folders))
    return str(setup.call("LostInstall"))


def test_a_lost_install_is_found_at_its_real_location(setup, disk):
    app = disk / "Apps" / "FileAtlas"
    app.mkdir(parents=True)
    icacls(disk / "Apps", "/inheritance:r", "/grant:r", f"*{me()}:(OI)(CI)F")
    setup.installed(app)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(disk / "Link"), str(disk / "Apps")], check=True, capture_output=True)
    assert _lost(setup, disk / "Link" / "FileAtlas") == str(app)
    icacls(disk / "Apps", "/grant", EVERYONE_MODIFY)  # 其他帳號能換掉的位置不能用猜的
    assert _lost(setup, app) == ""


# ---- 排程工作 ----


def _task(name: str, sid: str | None, path: str) -> SimpleNamespace:
    user = f"<UserId>{sid}</UserId>" if sid else "<GroupId>S-1-5-32-545</GroupId>"
    # 觸發條件的 UserId 可以寫任何人：只能看 Principal
    xml = ('<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><Triggers><LogonTrigger>'
           f"<UserId>{me()}</UserId></LogonTrigger></Triggers><Principals><Principal>{user}</Principal></Principals></Task>")
    action = SimpleNamespace(path=path)
    return SimpleNamespace(name=name, xml=xml, state=3,
                           definition=SimpleNamespace(actions=SimpleNamespace(item=lambda i: action)))


class _Dom:
    """Msxml2.DOMDocument.6.0：交給真正的 MSXML，才驗證得到 .iss 裡的 XPath。"""

    def __init__(self) -> None:
        self.xml = ""

    def loadxml(self, text: str) -> None:
        self.xml = text

    def selectsinglenode(self, xpath: str) -> SimpleNamespace:
        return SimpleNamespace(text=self._select(self.xml, xpath))

    @staticmethod
    @cache
    def _select(xml: str, xpath: str) -> str:
        code = ("$d = New-Object -ComObject Msxml2.DOMDocument.6.0; $d.async = $false; [void]$d.loadXML($env:FA_XML); "
                "$n = $d.selectSingleNode($env:FA_XPATH); if ($n) { $n.text }")
        out = subprocess.run([service.system_tool("powershell"), "-NoProfile", "-NonInteractive", "-Command", code],
                             env={**os.environ, "FA_XML": xml, "FA_XPATH": xpath}, capture_output=True, text=True, check=True)
        if not out.stdout.strip():
            raise AttributeError("text")
        return out.stdout.strip()


@pytest.fixture
def tasks(setup, disk):
    setup.script.builtins["createoleobject"] = lambda name: _Dom()
    setup.target = disk / "FileAtlas"
    return setup


def test_only_tasks_that_run_as_this_user_are_ours(tasks):
    """根資料夾由所有帳號共用：別人的同名工作不能拿來判斷安裝位置，也不能停止或刪除。"""
    mine = str(tasks.target / "fileatlasw.exe")
    tasks.tasks[:] = [_task("FileAtlas", SOMEONE_ELSE, mine), _task("FileAtlas Icon", None, mine)]
    assert tasks.call("TaskTarget", "FileAtlas") == tasks.call("TaskTarget", "FileAtlas Icon") == ""
    # 名稱被別人用掉時，服務會用加上代號的名稱
    tasks.tasks += [_task("FileAtlas (0a1b2c3d)", me(), mine), _task("FileAtlas Settings", me(), "x")]
    assert tasks.call("TaskTarget", "FileAtlas") == mine
    tasks.call("RemoveTask", "FileAtlas")
    assert [t.name for t in tasks.tasks] == ["FileAtlas", "FileAtlas Icon", "FileAtlas Settings"]


def test_uninstall_removes_the_icon_task_even_when_the_service_moved(tasks):
    """服務改由別份 FileAtlas 執行後，圖示的工作仍指向這裡：留下來的話，登入時會執行之後出現在同一位置的程式。"""
    here, other = str(tasks.target / "fileatlasw.exe"), r"C:\Other\fileatlasw.exe"
    tasks.tasks[:] = [_task("FileAtlas", me(), other), _task("FileAtlas Icon", me(), here)]
    tasks.call("RemoveTask", "FileAtlas Icon")
    tasks.call("RemoveTask", "FileAtlas")
    assert [t.name for t in tasks.tasks] == ["FileAtlas"]
    step = ISS[ISS.index("procedure CurUninstallStepChanged"):]
    assert "RemoveTask(IconTaskName);" in step and "RemoveTask(TaskName);" in step


def test_every_api_exists():
    """名稱寫錯時編譯不會失敗，安裝程式卻一啟動就出錯。"""
    declared = re.findall(r"external '(\w+)@(\w+)\.dll stdcall'", ISS)
    assert len(declared) >= 14
    for name, dll in declared:
        assert hasattr(ctypes.WinDLL(dll), name), name


def test_refusing_unlocks_the_location_so_another_can_be_chosen(setup):
    """升級時位置是鎖住的：原本的位置不能用卻不解鎖，使用者就沒有辦法繼續。"""
    setup.call("LockLocation", True)
    assert setup.form.diredit.readonly and not setup.form.dirbrowsebutton.enabled
    prepare = ISS[ISS.index("function PrepareToInstall"):ISS.index("function RunCli")]
    page = ISS[ISS.index("function NextButtonClick"):ISS.index("function UpdateReadyMemo")]
    assert "LockLocation(False)" in prepare and "LockLocation(False)" in page
    setup.call("LockLocation", False)
    assert not setup.form.diredit.readonly and setup.form.dirbrowsebutton.enabled


def test_the_folder_is_secured_before_anything_is_stopped_or_copied():
    prepare = ISS[ISS.index("function PrepareToInstall"):ISS.index("function RunCli")]
    order = [prepare.index(x) for x in ("DirProblem", "SecureInstallDir", "Exit;", "StopTask", "BackUpOldVersion")]
    assert order == sorted(order)
