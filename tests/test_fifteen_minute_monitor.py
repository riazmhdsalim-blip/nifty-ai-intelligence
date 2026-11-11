from datetime import datetime, timedelta, timezone

import pytest

from nifty_ai_intelligence.fifteen_minute_monitor import latest_expected_bar_start
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")


def ist(day, hour, minute, second=0):
    return datetime(2026, 11, day, hour, minute, second, tzinfo=IST)


def test_no_bar_before_first_15_minute_candle_is_closed():
    assert latest_expected_bar_start(ist(11, 9, 30, 44)) is None


def test_first_bar_becomes_eligible_after_safety_delay():
    assert latest_expected_bar_start(ist(11, 9, 30, 45)) == ist(11, 9, 15)


def test_next_bar_schedule_tracks_quarter_hour_boundaries():
    assert latest_expected_bar_start(ist(11, 9, 45, 45)) == ist(11, 9, 30)
    assert latest_expected_bar_start(ist(11, 10, 0, 45)) == ist(11, 9, 45)


def test_close_of_session_selects_last_completed_bar():
    assert latest_expected_bar_start(ist(11, 15, 30, 45)) == ist(11, 15, 15)
    assert latest_expected_bar_start(ist(11, 16, 0, 0)) == ist(11, 15, 15)


def test_weekend_does_not_schedule_market_candles():
    # 14 November 2026 is a Saturday.
    assert latest_expected_bar_start(ist(14, 10, 0)) is None


def test_schedule_requires_timezone_aware_datetime():
    with pytest.raises(ValueError, match="timezone-aware"):
        latest_expected_bar_start(datetime(2026, 11, 11, 10, 0))
