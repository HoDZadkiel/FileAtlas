"""索引新不新的判斷規則（D62）與給 agent 的文字。資料庫部分在 integration/test_index_warning.py。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from fileatlas.services.freshness import _TEXT, GRACE, IndexState, is_overdue, next_due, view, warning


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """2026-01-05 是星期一。以系統時區表示：cron 用 worker 所在系統的時區。"""
    return datetime(2026, 1, day, hour, minute).astimezone()


@pytest.mark.parametrize(("cron", "finished", "due"), [
    ("0 3 * * *", at(5, 3, 20), at(6, 3)),  # 每天
    ("0 * * * *", at(5, 10, 5), at(5, 11)),  # 每小時
    ("0 3 * * sun", at(5, 9), at(11, 3)),  # 每週日
    ("0 3 * * mon-fri", at(9, 3, 20), at(12, 3)),  # 只有平日：星期五之後是下星期一
])
def test_overdue_follows_the_target_own_schedule(cron, finished, due):
    assert next_due(cron, finished) == due
    assert not is_overdue(cron, finished, due + GRACE)
    assert is_overdue(cron, finished, due + GRACE + timedelta(seconds=1))


def test_a_scan_running_across_the_scheduled_time_counts_for_it():
    # 02:50 手動開始、03:20 結束：03:00 的排程併入這一次，當天不算過期
    assert not is_overdue("0 3 * * *", at(5, 3, 20), at(5, 23))
    assert is_overdue("0 3 * * *", at(5, 2, 50), at(5, 23))


def test_numeric_weekday_means_the_same_as_the_worker_schedule():
    assert next_due("0 3 * * 0", at(6, 9)).weekday() == 0  # APScheduler 的 0 是星期一


def test_clock_set_back_and_invalid_cron_do_not_fail():
    assert not is_overdue("0 3 * * *", at(9, 3), at(5, 3))
    assert next_due("not a cron", at(5, 3)) is None and not is_overdue("not a cron", at(5, 3), at(30, 3))


def test_no_warning_means_only_the_time():
    assert view(IndexState(at(5, 3)), True).keys() == {"as_of"}


@pytest.mark.parametrize("code", _TEXT)
@pytest.mark.parametrize("can_scan", [True, False])
def test_every_code_has_text_and_never_claims_to_be_current(code, can_scan):
    first = code in ("never_scanned", "first_scan_running")
    text = warning(IndexState(None if first else at(5, 3), (code,)), can_scan)
    assert "最新" not in text and "None" not in text and "{" not in text
    if not can_scan:  # 沒有權限的 key 不要叫它去觸發
        assert "trigger_scan" not in text


def test_the_text_suggests_the_lightest_scan_that_helps():
    assert 'mode="list"' in warning(IndexState(at(5, 3), ("overdue",)), True)
    pending = warning(IndexState(at(5, 3), ("content_pending",)), True)
    assert 'mode="incremental"' in pending and 'mode="list"' not in pending


def test_web_gets_codes_without_the_agent_text():
    assert view(IndexState(at(5, 3), ("overdue",)), False, text=False).keys() == {"as_of", "codes"}


def test_a_failed_first_scan_does_not_promise_old_results():
    text = warning(IndexState(None, ("scan_failed", "never_scanned")), False)
    assert "還沒有完整的資料" in text and "None" not in text and text.count("查不到不代表") == 1
