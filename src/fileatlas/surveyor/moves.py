"""移動配對（純邏輯）：把本輪「消失的項目」與「新出現的項目」配對成搬移。

原則：寧可漏判（記成刪除 + 新增），也不誤判。依序：
1. inode：同一 (device, inode)，且檔案內容證據一致（hash 相同，或 size 與 mtime 都相同）。
   只看 inode 不夠：ext4 等檔案系統會很快重用剛釋放的 inode。
2. hash：size + hash_xx 相同，且一對一；多個候選時只配「檔名在兩邊都唯一」的那組，其餘不猜。
3. 資料夾：新資料夾底下已配對的檔案，有 ≥ 80% 指向同一個舊資料夾 → 資料夾搬移。
4. 跟著父資料夾：父資料夾已配對，且舊父資料夾下有同名同 kind 的項目 → 一起搬移
   （涵蓋空資料夾、沒有 hash 的敏感檔 / 雲端檔、搬移同時被修改的檔案）。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

DIR_VOTE_RATIO = 0.8


@dataclass(frozen=True, slots=True)
class Rec:
    id: int
    rel_path: str
    name: str
    kind: str
    size: int
    mtime_ns: int
    hash_xx: str | None
    device: str | None
    inode: str | None
    pending: bool = False  # 只列清單的掃描：是一般檔案，只是還沒讀內容、所以沒有 hash（D63）

    @property
    def parent(self) -> str:
        return self.rel_path.rpartition("/")[0]


@dataclass(frozen=True, slots=True)
class Match:
    old_id: int
    new_id: int
    method: str  # inode / hash / parent
    via_parent_move: bool


def _same_content(o: Rec, n: Rec) -> bool:
    if o.hash_xx and n.hash_xx:
        return o.hash_xx == n.hash_xx and o.size == n.size
    return o.size == n.size and o.mtime_ns == n.mtime_ns


def match_moves(deleted: list[Rec], added: list[Rec], use_inode: bool) -> list[Match]:
    pairs: dict[int, tuple[Rec, str]] = {}  # new_id -> (old, method)
    used_old: set[int] = set()

    def take(o: Rec, n: Rec, method: str) -> None:
        pairs[n.id] = (o, method)
        used_old.add(o.id)

    # 1. inode（只用於檔案）
    if use_inode:
        by_inode = {(r.device, r.inode): r for r in deleted if r.inode and r.kind == "file"}
        for n in added:
            o = by_inode.get((n.device, n.inode)) if n.inode and n.kind == "file" else None
            if o is not None and o.id not in used_old and _same_content(o, n):
                take(o, n, "inode")

    # 2. size + hash 一對一
    old_by_key: dict[tuple, list[Rec]] = defaultdict(list)
    new_by_key: dict[tuple, list[Rec]] = defaultdict(list)
    for r in deleted:
        if r.kind == "file" and r.hash_xx and r.id not in used_old:
            old_by_key[(r.size, r.hash_xx)].append(r)
    for r in added:
        if r.kind == "file" and r.hash_xx and r.id not in pairs:
            new_by_key[(r.size, r.hash_xx)].append(r)
    for key, news in new_by_key.items():
        olds = old_by_key.get(key, [])
        if len(olds) == 1 and len(news) == 1:
            take(olds[0], news[0], "hash")
            continue
        old_names = Counter(o.name for o in olds)
        new_names = Counter(n.name for n in news)
        old_by_name = {o.name: o for o in olds}  # 相同內容的檔案可能有幾十萬個，不能逐一尋找
        for n in news:
            if old_names[n.name] == 1 and new_names[n.name] == 1:
                take(old_by_name[n.name], n, "hash")

    # 3. 資料夾：依底下已配對檔案投票。檔案只投給所在的資料夾，再由深到淺把整個資料夾的票併入上一層；
    #    每個檔案各自走訪所有上層的話，深層資料夾裡放很多檔案就會讓掃描收不了尾
    old_dirs = {r.rel_path: r for r in deleted if r.kind == "dir"}
    new_dirs = {r.rel_path: r for r in added if r.kind == "dir"}
    files_under: Counter[str] = Counter()
    votes: dict[str, Counter[str]] = defaultdict(Counter)

    def vote(new_dir: str, new_name: str, old_path: str, count: int) -> None:
        # 名稱相同，兩邊的上層才對應得起來；舊的在根目錄底下就沒有上層資料夾可投
        old_dir, _, old_name = old_path.rpartition("/")
        if old_dir and old_name == new_name:
            votes[new_dir][old_dir] += count

    for n in added:
        # 沒有 hash 又沒配到的檔案（敏感檔、雲端檔）無從投票，也不計入分母。還沒讀內容的要計入：
        # 不計的話比例會被高估，把只是有幾個檔案搬進來的新資料夾當成整個搬過來的
        if n.kind != "file" or (not n.hash_xx and not n.pending and n.id not in pairs):
            continue
        parent, _, name = n.rel_path.rpartition("/")
        if parent not in new_dirs:
            continue
        files_under[parent] += 1
        if n.id in pairs:
            vote(parent, name, pairs[n.id][0].rel_path, 1)
    for path in sorted(new_dirs, key=lambda p: p.count("/"), reverse=True):
        parent, _, name = path.rpartition("/")
        if parent not in new_dirs or not files_under[path]:
            continue
        files_under[parent] += files_under[path]
        for old_path, count in votes.get(path, {}).items():
            vote(parent, name, old_path, count)
    for path in sorted(votes, key=lambda p: p.count("/")):
        old_path, count = votes[path].most_common(1)[0]
        cand = old_dirs.get(old_path)
        if cand is not None and cand.id not in used_old and count >= DIR_VOTE_RATIO * files_under[path]:
            take(cand, new_dirs[path], "parent")

    # 4. 跟著已配對的父資料夾
    new_to_old_path = {n_id: o.rel_path for n_id, (o, _) in pairs.items()}
    added_by_path = {r.rel_path: r for r in added}
    old_by_path = {r.rel_path: r for r in deleted}
    for n in sorted(added, key=lambda r: r.rel_path.count("/")):
        if n.id in pairs:
            continue
        parent = added_by_path.get(n.parent)
        if parent is None or parent.id not in pairs:
            continue
        o = old_by_path.get(f"{new_to_old_path[parent.id]}/{n.name}")
        if o is not None and o.kind == n.kind and o.id not in used_old:
            take(o, n, "parent")
            new_to_old_path[n.id] = o.rel_path

    # via_parent_move：父資料夾也是同一次搬移的一部分
    added_by_id = {r.id: r for r in added}
    result = []
    for n_id, (o, method) in pairs.items():
        parent = added_by_path.get(added_by_id[n_id].parent)
        via = parent is not None and parent.id in pairs and pairs[parent.id][0].rel_path == o.parent
        result.append(Match(o.id, n_id, method, via))
    return result
