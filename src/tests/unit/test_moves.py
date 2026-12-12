from itertools import count

from fileatlas.surveyor.moves import Rec, match_moves

_ids = count(1)


def rec(path: str, kind: str = "file", size: int = 10, mtime: int = 1, h: str | None = None, ino: str | None = None):
    return Rec(next(_ids), path, path.rsplit("/", 1)[-1], kind, size, mtime, h, "dev" if ino else None, ino)


def pairs(matches, deleted, added):
    old = {r.id: r.rel_path for r in deleted}
    new = {r.id: r.rel_path for r in added}
    return {(old[m.old_id], new[m.new_id], m.method, m.via_parent_move) for m in matches}


def test_rename_matched_by_hash():
    d, a = [rec("a.txt", h="H1")], [rec("b.txt", h="H1")]
    assert pairs(match_moves(d, a, use_inode=False), d, a) == {("a.txt", "b.txt", "hash", False)}


def test_inode_match_requires_content_evidence_because_inodes_get_reused():
    # 刪掉 old.log 後新建的 new.log 拿到同一個 inode，但內容完全不同：不是搬移
    d, a = [rec("old.log", size=10, mtime=1, h="H1", ino="42")], [rec("new.log", size=99, mtime=5, h="H2", ino="42")]
    assert match_moves(d, a, use_inode=True) == []


def test_inode_match_works_without_hash_when_size_and_mtime_equal():
    # 雲端佔位檔沒有 hash，但改名會保留 size 與 mtime
    d, a = [rec("a.mp4", size=5, mtime=7, ino="9")], [rec("b.mp4", size=5, mtime=7, ino="9")]
    assert pairs(match_moves(d, a, use_inode=True), d, a) == {("a.mp4", "b.mp4", "inode", False)}


def test_unstable_inodes_are_ignored_when_disabled():
    d, a = [rec("a.mp4", size=5, mtime=7, ino="9")], [rec("b.mp4", size=5, mtime=7, ino="9")]
    assert match_moves(d, a, use_inode=False) == []


def test_ambiguous_duplicates_are_not_guessed():
    # 兩份一樣的檔案同時被搬走、又出現兩份：無法確定誰對誰，寧可記成刪除 + 新增
    d = [rec("x/copy1.jpg", h="H"), rec("x/copy2.jpg", h="H")]
    a = [rec("y/one.jpg", h="H"), rec("y/two.jpg", h="H")]
    assert match_moves(d, a, use_inode=False) == []


def test_duplicates_resolved_when_names_are_unique():
    d = [rec("x/a.jpg", h="H"), rec("x/b.jpg", h="H")]
    a = [rec("y/a.jpg", h="H"), rec("y/b.jpg", h="H")]
    got = pairs(match_moves(d, a, use_inode=False), d, a)
    assert {(o, n) for o, n, *_ in got} == {("x/a.jpg", "y/a.jpg"), ("x/b.jpg", "y/b.jpg")}


def test_directory_move_detected_by_children_votes_and_children_flagged():
    d = [rec("photos", "dir"), rec("photos/1.jpg", h="A"), rec("photos/2.jpg", h="B"),
         rec("photos/sub", "dir"), rec("photos/sub/3.jpg", h="C")]
    a = [rec("archive", "dir"), rec("archive/2024", "dir"), rec("archive/2024/1.jpg", h="A"),
         rec("archive/2024/2.jpg", h="B"), rec("archive/2024/sub", "dir"), rec("archive/2024/sub/3.jpg", h="C")]
    got = pairs(match_moves(d, a, use_inode=False), d, a)
    assert ("photos", "archive/2024", "parent", False) in got
    assert ("photos/sub", "archive/2024/sub", "parent", True) in got
    assert ("photos/1.jpg", "archive/2024/1.jpg", "hash", True) in got
    # archive 本身是新建的資料夾，不是任何舊資料夾搬過來的
    assert not any(n == "archive" for _, n, *_ in got)


def test_directory_not_moved_when_only_some_files_came_from_it():
    # 新資料夾裡只有 1/3 的檔案來自 old：這是「挑幾個檔案搬過去」，不是整個資料夾搬移
    d = [rec("old", "dir"), rec("old/a", h="A")]
    a = [rec("new", "dir"), rec("new/a", h="A"), rec("new/b", h="B2"), rec("new/c", h="C2")]
    got = pairs(match_moves(d, a, use_inode=False), d, a)
    assert got == {("old/a", "new/a", "hash", False)}


def test_files_without_hash_follow_their_moved_parent():
    # 敏感檔不算 hash，但所在資料夾整個搬走時應一起被認出
    d = [rec("cfg", "dir"), rec("cfg/app.yaml", h="Y"), rec("cfg/.env", h=None), rec("cfg/empty", "dir")]
    a = [rec("conf", "dir"), rec("conf/app.yaml", h="Y"), rec("conf/.env", h=None), rec("conf/empty", "dir")]
    got = pairs(match_moves(d, a, use_inode=False), d, a)
    assert ("cfg/.env", "conf/.env", "parent", True) in got
    assert ("cfg/empty", "conf/empty", "parent", True) in got
