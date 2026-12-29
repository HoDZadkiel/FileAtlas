import unicodedata

from fileatlas.platform.names import normalize_name, restore_name, split_ext


def test_nfd_name_is_stored_as_nfc_and_original_is_recoverable():
    # macOS / SMB 常見的 NFD 檔名：存成 NFC 才能跨平台一致搜尋，但必須能還原原始名稱去開檔
    nfd = unicodedata.normalize("NFD", "café.txt")
    n = normalize_name(nfd)
    assert n.name == "café.txt" and n.name != nfd
    assert n.encoding_ok
    assert restore_name(n.name, n.raw) == nfd


def test_plain_name_has_no_raw_copy():
    n = normalize_name("報告.pdf")
    assert n.raw is None and restore_name(n.name, n.raw) == "報告.pdf"


def test_undecodable_name_is_flagged_and_roundtrips():
    # POSIX 上無法解碼的位元組會以 surrogateescape 出現；不能直接存進 UTF-8 欄位
    original = "bad\udcff.txt"
    n = normalize_name(original)
    assert not n.encoding_ok
    n.name.encode("utf-8")  # 存放用名稱必須是合法 UTF-8
    assert restore_name(n.name, n.raw) == original


def test_split_ext():
    assert split_ext("photo.JPG") == "jpg"
    assert split_ext("archive.tar.gz") == "gz"
    assert split_ext(".env") == ""  # 隱藏檔不是副檔名
    assert split_ext("Makefile") == ""


def test_extension_that_grows_when_lowercased_is_not_an_extension():
    # 「İ」轉小寫後變成兩個字元；資料庫欄位只有 32 字元，PostgreSQL 會拒收
    assert split_ext("a." + "İ" * 20) == ""
    assert split_ext("a." + "X" * 32) == "x" * 32
