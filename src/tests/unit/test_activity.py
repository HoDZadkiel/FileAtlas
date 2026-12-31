"""判斷電腦有沒有人在用（D63），以及依此調整的讀取速度。"""

from __future__ import annotations

import subprocess

import pytest

from fileatlas.extractors.reader import BackgroundThrottle
from fileatlas.platform.activity import CHECK_SECONDS, Activity, detect


def logind(*sessions: dict):
    """假的 loginctl：每個 dict 是一個登入工作階段的屬性。"""
    def run(argv: list[str]) -> str:
        if argv[1] == "list-sessions":
            return "".join(f"{i} 1000 user seat0 tty{i}\n" for i in range(len(sessions)))
        return "".join(f"{k}={v}\n" for k, v in sessions[int(argv[2])].items())
    return run


DESKTOP = {"Type": "wayland", "Class": "user", "State": "active", "IdleHint": "no", "LockedHint": "no"}
SSH = {"Type": "tty", "Class": "user", "State": "active", "IdleHint": "no", "LockedHint": "no"}


@pytest.mark.parametrize(("sessions", "expected"), [
    ([DESKTOP], False),
    ([DESKTOP | {"IdleHint": "yes"}], True),
    ([DESKTOP | {"LockedHint": "yes"}], True),
    ([DESKTOP | {"IdleHint": "yes"}, DESKTOP | {"Type": "x11"}], False),  # 有一個桌面在用就不算閒置
    ([DESKTOP | {"IdleHint": "yes"}, SSH], True),  # 遠端登入不影響桌面
    ([SSH], None),  # 沒有桌面：無法判斷
    ([DESKTOP | {"Class": "greeter", "IdleHint": "yes"}], None),  # 登入畫面
    ([DESKTOP | {"State": "online", "IdleHint": "yes"}], None),  # 留在背景的使用者
    ([], None),
])
def test_linux_desktop(tmp_path, sessions, expected):
    assert detect(logind(*sessions), "linux", tmp_path) is expected


def supply(root, name, **files):
    (root / name).mkdir()
    for k, v in files.items():
        (root / name / k).write_text(v + "\n")


def test_idle_on_battery_counts_as_busy(tmp_path):
    idle = logind(DESKTOP | {"IdleHint": "yes"})
    supply(tmp_path, "hidpp_battery_0", type="Battery", scope="Device", status="Discharging")  # 無線滑鼠
    assert detect(idle, "linux", tmp_path) is True
    supply(tmp_path, "BAT0", type="Battery", status="Discharging")
    assert detect(idle, "linux", tmp_path) is False
    (tmp_path / "BAT0" / "status").write_text("Charging\n")
    assert detect(idle, "linux", tmp_path) is True


@pytest.mark.parametrize("exc", [FileNotFoundError(), subprocess.CalledProcessError(1, "loginctl"),
                                 subprocess.TimeoutExpired("loginctl", 5)])
def test_without_logind_it_is_unknown(tmp_path, exc):
    def run(argv):
        raise exc
    assert detect(run, "linux", tmp_path) is None


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_other_platforms_are_unknown_and_run_nothing(tmp_path, platform):
    assert detect(lambda argv: pytest.fail("不該執行指令"), platform, tmp_path) is None


def test_result_is_cached_and_a_broken_probe_is_unknown():
    now, calls = [0.0], []

    def probe():
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError
        return True

    a = Activity(probe, lambda: now[0])
    assert a.idle() is True and a.idle() is True and len(calls) == 1
    now[0] = CHECK_SECONDS
    assert a.idle() is None and len(calls) == 2


def test_reading_slows_down_when_someone_comes_back(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr("fileatlas.extractors.reader.time.sleep", slept.append)
    monkeypatch.setattr("fileatlas.extractors.reader.time.monotonic", lambda: 100.0)
    idle: list[bool | None] = [True]
    t = BackgroundThrottle(lambda: idle[0], None, busy_rate=1000)
    t.consume(10_000_000)
    assert slept == []  # 閒置：不限速
    for state in (False, None):  # 有人在用，或無法判斷
        idle[0] = state
        t.consume(1000)
        t.consume(1000)
    assert slept == pytest.approx([1.0, 2.0, 3.0])


def test_the_user_own_read_limit_still_applies(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr("fileatlas.extractors.reader.time.sleep", slept.append)
    monkeypatch.setattr("fileatlas.extractors.reader.time.monotonic", lambda: 100.0)
    t = BackgroundThrottle(lambda: True, 500, busy_rate=1000)
    t.consume(500)
    t.consume(1)
    assert slept == [1.0]
    busy = BackgroundThrottle(lambda: False, 500, busy_rate=1000)  # 使用者設得更慢時照使用者的
    busy.consume(500)
    busy.consume(1)
    assert slept == [1.0, 1.0]
