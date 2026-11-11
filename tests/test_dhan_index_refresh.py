from datetime import datetime, timedelta, timezone

import pytest

from nifty_ai_intelligence.dhan_live_monitor import should_refresh_index_quotes

NOW = datetime(2026, 11, 11, 10, 0, tzinfo=timezone.utc)


def test_index_quotes_refresh_immediately_then_at_safe_interval():
    assert should_refresh_index_quotes(NOW, None)
    assert not should_refresh_index_quotes(NOW + timedelta(seconds=1), NOW)
    assert should_refresh_index_quotes(NOW + timedelta(seconds=1.2), NOW)


def test_index_quote_refresh_interval_cannot_exceed_quote_rate_limit():
    with pytest.raises(ValueError, match="at least one second"):
        should_refresh_index_quotes(NOW, None, refresh_seconds=0.5)


def test_index_quote_refresh_requires_timezone_aware_timestamps():
    with pytest.raises(ValueError, match="timezone-aware"):
        should_refresh_index_quotes(datetime(2026, 11, 11, 10, 0), None)

    with pytest.raises(ValueError, match="timezone-aware"):
        should_refresh_index_quotes(NOW, datetime(2026, 11, 11, 10, 0))
