from datetime import date, datetime, timedelta, timezone

import pytest

from nifty_ai_intelligence.candles import Candle
from nifty_ai_intelligence.historical_backtest import HistoricalDataError, load_historical_csv
from nifty_ai_intelligence.historical_download import (
    HistoricalDownloadError,
    _date_windows,
    download_upstox_historical_dataset,
)
from nifty_ai_intelligence.instruments import InstrumentSet


IST = timezone(timedelta(hours=5, minutes=30))
START = date(2026, 11, 10)
END = date(2026, 11, 11)


def instruments():
    return InstrumentSet(
        "NSE_INDEX|Nifty 50",
        "NSE_INDEX|India VIX",
        tuple(f"NSE_EQ|STOCK{i:02d}" for i in range(50)),
        tuple(f"STOCK{i:02d}" for i in range(50)),
    )


def daily(stamp, close):
    return Candle(stamp, close, close * 1.01, close * 0.99, close, 10000)


def intraday(stamp, open_price, close):
    return Candle(stamp, open_price, max(open_price, close) * 1.01,
                  min(open_price, close) * 0.99, close, 1000)


class FakeHistoryClient:
    def __init__(self, missing_key=None):
        self.missing_key = missing_key

    def get_historical_daily_candles(self, key, from_date, to_date):
        base = 24000.0 if key == "NSE_INDEX|Nifty 50" else 100.0
        return (
            daily(datetime(2026, 11, 9, 0, 0, tzinfo=IST), base),
            daily(datetime(2026, 11, 10, 0, 0, tzinfo=IST), base * 1.01),
            daily(datetime(2026, 11, 11, 0, 0, tzinfo=IST), base * 1.02),
        )

    def get_historical_candles(self, key, interval, from_date, to_date):
        assert interval == 15
        if key == self.missing_key:
            return ()
        base = 24000.0 if key == "NSE_INDEX|Nifty 50" else 100.0
        result = []
        for day in (10, 11):
            if from_date <= date(2026, 11, day) <= to_date:
                for minute in (15, 30):
                    stamp = datetime(2026, 11, day, 9, minute, tzinfo=IST)
                    result.append(intraday(stamp, base, base * 1.002))
        return tuple(result)


def test_date_windows_stay_below_one_month_limit():
    windows = _date_windows(date(2026, 1, 1), date(2026, 3, 31))
    assert len(windows) == 4
    assert all((end - start).days < 31 for start, end in windows)
    assert windows[0][0] == date(2026, 1, 1)
    assert windows[-1][1] == date(2026, 3, 31)


def test_downloads_and_validates_all_51_instrument_history(tmp_path):
    target = tmp_path / "historical.csv"
    result = download_upstox_historical_dataset(
        "fake-token",
        instruments(),
        START,
        END,
        target,
        client_factory=lambda: FakeHistoryClient(),
    )
    assert result.instruments == 51
    assert result.rows_written == 51 * 4
    assert target.exists()
    frames = load_historical_csv(target, instruments())
    assert len(frames) == 4
    assert frames[0].index_previous_close == 24000.0
    assert frames[2].index_previous_close == 24240.0


def test_incomplete_instrument_history_does_not_leave_partial_dataset(tmp_path):
    target = tmp_path / "incomplete.csv"
    with pytest.raises(HistoricalDownloadError, match="historical download incomplete"):
        download_upstox_historical_dataset(
            "fake-token",
            instruments(),
            START,
            END,
            target,
            client_factory=lambda: FakeHistoryClient(missing_key="NSE_EQ|STOCK49"),
        )
    assert not target.exists()


def test_download_requires_bounded_worker_count(tmp_path):
    with pytest.raises(ValueError, match="max_workers"):
        download_upstox_historical_dataset(
            "fake-token",
            instruments(),
            START,
            END,
            tmp_path / "bad.csv",
            max_workers=7,
            client_factory=lambda: FakeHistoryClient(),
        )
