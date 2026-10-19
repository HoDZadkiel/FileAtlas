"""全量掃描策略：時段判斷與執行決策（純邏輯）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from fileatlas.config import FullScanPolicy
from fileatlas.surveyor.queue import decide_full, describe, in_window


def at(hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 1, 5, hh, mm, tzinfo=UTC)


@pytest.mark.parametrize(("window", "now", "inside"), [
    (None, at(12), True),
    ("01:00-06:00", at(1), True),
    ("01:00-06:00", at(6), False),  # 結束時間不含
    ("01:00-06:00", at(12), False),
    ("22:00-06:00", at(23), True),  # 跨午夜
    ("22:00-06:00", at(5, 59), True),
    ("22:00-06:00", at(12), False),
])
def test_window(window, now, inside):
    assert in_window(window, now) is inside


def test_recent_full_scan_downgrades_to_incremental():
    policy = FullScanPolicy(min_interval_hours=24)
    decision, note = decide_full(policy, at(12) - timedelta(hours=3), at(12), at(12))
    assert decision == "downgrade" and "3.0 小時" in note


def test_outside_window_is_deferred_and_inside_runs():
    policy = FullScanPolicy(window="01:00-06:00")
    assert decide_full(policy, None, at(12), at(12))[0] == "defer"
    assert decide_full(policy, None, at(2), at(2)) == ("run", None)


def test_interval_zero_disables_the_limit():
    policy = FullScanPolicy(min_interval_hours=0)
    assert decide_full(policy, at(11, 59), at(12), at(12)) == ("run", None)


def test_naive_last_full_timestamp_is_treated_as_utc():
    # SQLite 讀回的時間沒有時區
    policy = FullScanPolicy(min_interval_hours=24)
    assert decide_full(policy, datetime(2026, 1, 5, 11), at(12), at(12))[0] == "downgrade"  # noqa: DTZ001


@pytest.mark.parametrize("window", ["1:00-6:00", "01:00", "25:00-06:00", "03:00-03:00"])
def test_invalid_window_is_rejected(window):
    with pytest.raises(ValidationError):
        FullScanPolicy(window=window)


def test_describe_mentions_each_rule():
    text = describe(FullScanPolicy(window="01:00-06:00", min_interval_hours=12))
    assert "01:00-06:00" in text and "12 小時" in text
    assert "無限制" in describe(FullScanPolicy(min_interval_hours=0))
