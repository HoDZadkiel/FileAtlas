"""刪除安全閥（純邏輯）。"""

from __future__ import annotations


def drop_unknown(rel_paths: list[str], unknown_prefixes: list[str]) -> list[str]:
    """剔除位於「無法列舉的子樹」底下的刪除候選：看不到不代表被刪了。prefix 為 "" 代表根目錄（涵蓋全部）。"""
    unknown = set(unknown_prefixes)

    def hidden(p: str) -> bool:
        """自己或任一層上層讀不到。逐層查集合：兩邊都可能有幾十萬筆，不能兩兩比對。"""
        while p:
            if p in unknown:
                return True
            p = p.rpartition("/")[0]
        return "" in unknown

    return [p for p in rel_paths if not hidden(p)]


def is_suspicious(deleted_total: int, total_before: int, threshold: float) -> bool:
    """刪除數占掃描前總數的比例超過門檻即視為異常（例如掛載點消失）。"""
    return total_before > 0 and deleted_total / total_before > threshold
