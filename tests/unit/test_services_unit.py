from types import SimpleNamespace

import pytest

from fileatlas.services.auth import AuthContext, effective_access
from fileatlas.services.errors import BadRequest
from fileatlas.services.masking import Masker, filter_features
from fileatlas.services.shaping import decode_cursor, encode_cursor, estimate_tokens


def ctx(op="full", display="clear"):
    return AuthContext(1, "k", "test", None, op, display, False)


def target(max_mode, min_display):
    return SimpleNamespace(id=1, name="t", root_path="/r", max_mode=max_mode, min_display=min_display)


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
