import json
import time
from types import SimpleNamespace

import pytest

from fileatlas.config import TargetConfig
from fileatlas.perms import PRESETS, Perms
from fileatlas.services.auth import AuthContext, TargetAccess, effective_access, location_pattern
from fileatlas.services.errors import BadRequest
from fileatlas.services.masking import Masker, filter_features
from fileatlas.services.shaping import decode_cursor, encode_cursor, estimate_tokens


def ctx(op="full", display="clear", perms=None):
    return AuthContext(1, "k", "test", None, perms or PRESETS[op], display, False)


def target(max_mode, min_display, **caps):
    cfg = TargetConfig(name="t", root="/r", max_mode=max_mode, min_display=min_display, **caps)
    return SimpleNamespace(id=1, name="t", root_path="/r", max_mode=max_mode, min_display=min_display,
                           config=cfg.model_dump(mode="json"))


@pytest.mark.parametrize(
    ("key_op", "key_disp", "t_max", "t_min", "expected"),
    [
        ("full", "clear", "observe", "clear", ("observe", "clear")),  # target 上限壓低操作模式
        ("observe", "clear", "full", "clear", ("observe", "clear")),  # key 自己較嚴格
        ("organize", "clear", "full", "masked", ("organize", "masked")),  # target 強制遮罩
        ("organize", "masked", "full", "clear", ("organize", "masked")),  # key 自己要求遮罩
    ],
)
def test_effective_access_takes_the_stricter_side(key_op, key_disp, t_max, t_min, expected):
    acc = effective_access(ctx(key_op, key_disp), target(t_max, t_min))
    assert (acc.op_mode, acc.display_mode) == expected


def test_each_permission_is_capped_separately():
    # key 只能移除、不能改名；target 允許改名但只到安全移除：兩邊都要有才算
    acc = effective_access(ctx(perms=Perms(False, "permanent")),
                           target("full", "clear", max_remove="permanent", allow_permanent_remove=True))
    assert acc.perms == Perms(False, "permanent") and acc.op_mode == "custom"
    acc = effective_access(ctx(perms=Perms(True, "permanent")), target("full", "clear", max_rename=False))
    assert acc.perms == Perms(False, "safe")


def test_permanent_cap_needs_an_explicit_opt_in():
    with pytest.raises(ValueError, match="allow_permanent_remove"):
        TargetConfig(name="t", root="/r", max_mode="full", max_remove="permanent")


@pytest.mark.parametrize(("perms", "allowed"), [
    (Perms(False, "none"), {"mkdir", "move", "rename", "remove"}),  # 只是建議，什麼都能提
    (Perms(True, "none"), {"mkdir", "move", "rename"}),
    (Perms(False, "safe"), {"remove"}),
    (Perms(True, "safe"), {"mkdir", "move", "rename", "remove"}),
])
def test_which_ops_each_permission_set_allows(perms, allowed):
    assert {op for op in ("mkdir", "move", "rename", "remove") if perms.allows(op)} == allowed


def test_pseudonyms_are_stable_keep_extension_and_differ_across_targets():
    m = Masker(b"s" * 32)
    assert m.name(1, 42, "file", "pdf") == m.name(1, 42, "file", "pdf")
    assert m.name(1, 42, "file", "pdf").endswith(".pdf") and m.name(1, 42, "file", "pdf").startswith("f_")
    assert m.name(1, 42, "dir", "") .startswith("d_")
    # 同一個 entry id 在不同 target 下不同；換密鑰也不同（無法跨部署對照）
    assert m.name(1, 42, "file", "") != m.name(2, 42, "file", "")
    assert Masker(b"t" * 32).name(1, 42, "file", "") != m.name(1, 42, "file", "")


def test_masked_features_use_whitelist_so_unknown_plugins_are_dropped():
    feats = {
        "pdf": {"pages": 3, "title": "機密", "author": "某人"},
        "text": {"line_count": 10, "snippet": "內容"},
        "third_party_ocr": {"text": "掃描出的全文"},
    }
    assert filter_features(feats) == {"pdf": {"pages": 3}, "text": {"line_count": 10}}


def test_tampered_cursor_is_bad_request():
    assert decode_cursor(encode_cursor({"offset": 20})) == {"offset": 20}
    with pytest.raises(BadRequest):
        decode_cursor("!!!not-base64!!!")


def test_token_estimate_counts_cjk_heavier_than_ascii():
    # CJK 字元每字約 1 token，ASCII 約 4 字元 1 token；同字數下中文估計值應明顯較高
    assert estimate_tokens("文" * 400) > 3 * estimate_tokens("a" * 400)


@pytest.mark.parametrize(("root", "text", "expected"), [
    (r"D:\報表", str(PermissionError(13, "拒絕存取", r"D:\報表\薪資\a.txt")), r"[Errno 13] 拒絕存取: '<資料夾>\\薪資\\a.txt'"),
    (r"D:\報表", str(FileNotFoundError(2, "x", "\\\\?\\D:\\報表\\a")), r"[Errno 2] x: '<資料夾>\\a'"),
    ("D:/報表", r"找不到 d:\報表", "找不到 <資料夾>"),
    (r"\\nas\share\人事", r"無法讀取 \\?\UNC\nas\share\人事\a", r"無法讀取 <資料夾>\a"),
    ("/data", "/data/a 與 /database/b", "<資料夾>/a 與 /database/b"),  # 只是開頭相同的另一個資料夾
    ("/", "/etc/a", "/etc/a"),
])
def test_real_location_is_removed_from_system_messages(root, text, expected):
    """D46：系統錯誤訊息會帶完整路徑（還可能是 repr 或長路徑寫法），agent 拿到就能繞過 FileAtlas 直接開檔。"""
    assert location_pattern(root).sub("<資料夾>", text) == expected


@pytest.mark.parametrize("root", ["C:\\Users\\王\u3000小明\\資料", "/home/a\u200bb/資料", "/srv/it's/資料", "/srv/\u3000x"])
@pytest.mark.parametrize("form", [str, repr, ascii, lambda t: repr(repr(t)), json.dumps])
def test_real_location_with_special_characters_is_removed(root, form):
    """repr 會把全形空白等字元寫成 \\u3000：只比對原字串會漏掉整段位置。"""
    text = location_pattern(root).sub("<資料夾>", form(root + "/a.txt"))
    assert "<資料夾>" in text and "小明" not in text and "srv" not in text and "home" not in text


def test_other_absolute_paths_are_removed_from_system_messages():
    """錯誤訊息裡認不出是資料夾位置的絕對路徑（例如它的上層）也不給 agent。"""
    acc = effective_access_for("D:\\報表")
    for path in ("D:\\其他\\x", "\\\\nas\\share\\x", "/mnt/nas/x"):
        assert acc.public_text(f"[Errno 13] 拒絕存取: {path!r}") == "[Errno 13] 拒絕存取: '<路徑>'", path
    keep = "見 https://example.com/a，比例 1/2，docs/a.txt"
    assert acc.public_text(keep) == keep


@pytest.mark.parametrize("text, expected", [
    # repr：名稱含單引號時改用雙引號，兩種都有時寫成 \\'
    (repr("\\\\nas\\share\\John's files\\data\\a.txt") + " -> 'D:\\\\x'", "\"<路徑>\" -> '<路徑>'"),
    ("[Errno 13] x: " + repr("/mnt/Tom's \"old\" files/a") + "；下一步", "[Errno 13] x: '<路徑>'；下一步"),
    ("[Errno 13] x: '/mnt/Tom's files/a.txt'", "[Errno 13] x: '<路徑>'"),  # 沒有經過 repr
    ("找不到 /mnt/Tom's files/a.txt\n第二行", "找不到 <路徑>\n第二行"),
    ("找不到 D:\\Tom's \"old\" files\\a", "找不到 <路徑>"),
])
def test_paths_containing_quotes_are_removed_completely(text, expected):
    """資料夾名稱可以含引號：不能只遮到引號為止，把後半段留給 agent。"""
    assert effective_access_for("E:\\報表").public_text(text) == expected


@pytest.mark.parametrize("unit", ["'D:\\'", "\"/a'", "'/a' ", "\\", "/", "\\?", "D:", "D:\\", "'/", "D:\\報表"])
def test_hiding_the_location_takes_linear_time(unit):
    """訊息可能含掃描到的檔案裡的文字：比對時間不能隨長度平方增加，否則整個服務會停住。"""
    acc = effective_access_for("D:\\報表")
    t0 = time.perf_counter()
    acc.public_text(unit * 100_000)
    assert time.perf_counter() - t0 < 2


def effective_access_for(root: str) -> TargetAccess:
    return TargetAccess(1, "t", root, PRESETS["observe"], "clear", None, location_pattern(root))
