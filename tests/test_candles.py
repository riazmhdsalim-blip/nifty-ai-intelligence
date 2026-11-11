from datetime import date, datetime, timezone

import pytest

from nifty_ai_intelligence.candles import CandleDataError, UpstoxCandleDataClient


class FakeResponse:
    status_code = 200
    text = ""

    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.last_call = None

    def get(self, *args, **kwargs):
        self.last_call = (args, kwargs)
        return self.response


def candle_row(stamp="2026-11-10T09:15:00+05:30"):
    return [stamp, 100, 105, 99, 103, 1200, 50]


def test_historical_candle_v3_url_and_parsing():
    session = FakeSession(FakeResponse({"status": "success", "data": {"candles": [candle_row()]}}))
    client = UpstoxCandleDataClient("test-token", session=session)
    candles = client.get_historical_candles(
        "NSE_INDEX|Nifty 50", 15, date(2026, 11, 10), date(2026, 11, 10)
    )
    args, kwargs = session.last_call
    assert "/v3/historical-candle/NSE_INDEX%7CNifty%2050/minutes/15/" in args[0]
    assert candles[0].timestamp == datetime(2026, 11, 10, 9, 15, tzinfo=timezone(
        __import__("datetime").timedelta(hours=5, minutes=30)
    ))
    assert candles[0].volume == 1200
    assert candles[0].open_interest == 50
    assert kwargs["headers"]["Authorization"] == "Bearer test-token"


def test_intraday_candle_v3_endpoint():
    session = FakeSession(FakeResponse({"status": "success", "data": {"candles": []}}))
    client = UpstoxCandleDataClient("test-token", session=session)
    assert client.get_intraday_candles("NSE_INDEX|Nifty 50", 1) == ()
    assert "/v3/historical-candle/intraday/NSE_INDEX%7CNifty%2050/minutes/1" in session.last_call[0][0]


@pytest.mark.parametrize("interval", [0, 2, 30, 300])
def test_only_required_intervals_are_allowed(interval):
    client = UpstoxCandleDataClient("test-token", session=FakeSession(FakeResponse({})))
    with pytest.raises(ValueError):
        client.get_intraday_candles("NSE_INDEX|Nifty 50", interval)


def test_historical_window_over_one_month_is_rejected():
    client = UpstoxCandleDataClient("test-token", session=FakeSession(FakeResponse({})))
    with pytest.raises(ValueError, match="one month"):
        client.get_historical_candles(
            "NSE_INDEX|Nifty 50", 5, date(2026, 1, 1), date(2026, 2, 10)
        )


def test_invalid_ohlc_candle_fails_closed():
    session = FakeSession(FakeResponse({"status": "success", "data": {"candles": [
        ["2026-11-10T09:15:00+05:30", 100, 95, 99, 103, 1200, 0]
    ]}}))
    client = UpstoxCandleDataClient("test-token", session=session)
    with pytest.raises(CandleDataError, match="invalid candle row"):
        client.get_intraday_candles("NSE_INDEX|Nifty 50", 1)


def test_candle_rows_are_sorted_and_duplicate_times_rejected():
    rows = [candle_row("2026-11-10T09:20:00+05:30"), candle_row("2026-11-10T09:15:00+05:30")]
    session = FakeSession(FakeResponse({"status": "success", "data": {"candles": rows}}))
    client = UpstoxCandleDataClient("test-token", session=session)
    candles = client.get_intraday_candles("NSE_INDEX|Nifty 50", 5)
    assert candles[0].timestamp < candles[1].timestamp

    duplicate = FakeSession(FakeResponse({"status": "success", "data": {"candles": [rows[0], rows[0]]}}))
    client = UpstoxCandleDataClient("test-token", session=duplicate)
    with pytest.raises(CandleDataError, match="duplicate"):
        client.get_intraday_candles("NSE_INDEX|Nifty 50", 5)


def test_historical_daily_candle_v3_endpoint():
    session = FakeSession(FakeResponse({"status": "success", "data": {"candles": [candle_row("2026-11-09T00:00:00+05:30")]}}))
    client = UpstoxCandleDataClient("test-token", session=session)
    candles = client.get_historical_daily_candles(
        "NSE_INDEX|Nifty 50", date(2026, 11, 1), date(2026, 11, 11)
    )
    url = session.last_call[0][0]
    assert "/v3/historical-candle/NSE_INDEX%7CNifty%2050/days/1/2026-11-11/2026-11-01" in url
    assert candles[0].timestamp.tzinfo is not None


def test_v3_15_minute_historical_window_over_one_month_is_rejected():
    client = UpstoxCandleDataClient("test-token", session=FakeSession(FakeResponse({})))
    with pytest.raises(ValueError, match="one month"):
        client.get_historical_candles(
            "NSE_INDEX|Nifty 50", 15, date(2026, 1, 1), date(2026, 2, 10)
        )


def test_generic_v3_history_accepts_custom_interval_ranges():
    session = FakeSession(FakeResponse({"status": "success", "data": {"candles": []}}))
    client = UpstoxCandleDataClient("test-token", session=session)
    assert client.get_historical_data(
        "NSE_INDEX|Nifty 50", "minutes", 30, date(2026, 1, 1), date(2026, 3, 1)
    ) == ()
    assert "/minutes/30/" in session.last_call[0][0]
