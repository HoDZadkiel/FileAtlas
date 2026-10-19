"""刪除安全閥（純邏輯）。"""

from __future__ import annotations


def under_prefix(rel_path: str, prefix: str) -> bool:
    """rel_path 是否等於 prefix 或位於其底下；prefix 為 "" 代表根目錄（涵蓋全部）。"""
    return prefix == "" or rel_path == prefix or rel_path.startswith(prefix + "/")


def drop_unknown(rel_paths: list[str], unknown_prefixes: list[str]) -> list[str]:
    """剔除位於「無法列舉的子樹」底下的刪除候選：看不到不代表被刪了。"""
    return [p for p in rel_paths if not any(under_prefix(p, u) for u in unknown_prefixes)]


def is_suspicious(deleted_total: int, total_before: int, threshold: float) -> bool:
    """刪除數占掃描前總數的比例超過門檻即視為異常（例如掛載點消失）。"""
    return total_before > 0 and deleted_total / total_before > threshold
