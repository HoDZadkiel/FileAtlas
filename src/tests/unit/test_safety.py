from fileatlas.surveyor.safety import drop_unknown, is_suspicious


def test_prefix_matching_respects_path_boundaries():
    # ab/c：名稱前綴相同但不是子目錄
    assert drop_unknown(["a/b", "a", "ab/c"], ["a"]) == ["ab/c"]
    assert drop_unknown(["anything"], [""]) == []


def test_candidates_under_unreadable_subtree_are_not_deleted():
    # 讀不到的資料夾，裡面的東西「看不到」不等於「被刪了」
    cands = ["locked/a.txt", "locked/sub", "free/b.txt"]
    assert drop_unknown(cands, ["locked"]) == ["free/b.txt"]


def test_threshold_is_strictly_greater_than():
    assert not is_suspicious(30, 100, 0.30)
    assert is_suspicious(31, 100, 0.30)


def test_first_scan_or_empty_index_is_never_suspicious():
    assert not is_suspicious(0, 0, 0.30)
