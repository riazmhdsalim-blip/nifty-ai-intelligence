from datetime import datetime, timezone, timedelta

import pytest

from nifty_ai_intelligence.candles import Candle
from nifty_ai_intelligence.constituent_analysis import (
    ConstituentAnalysisError,
    analyse_aligned_15m,
)


STAMP = datetime(2026, 11, 11, 9, 15, tzinfo=timezone(timedelta(hours=5, minutes=30)))
SYMBOLS = tuple(f"STOCK{i:02d}" for i in range(50))


def make_candle(open_price=100.0, close_price=100.0, stamp=STAMP):
    high = max(open_price, close_price) + 1
    low = min(open_price, close_price) - 1
    return Candle(stamp, open_price, high, low, close_price, 1000)


def sample():
    index = make_candle(25000, 25050)
    stocks = {
        symbol: make_candle(100, 102 if i < 30 else 98 if i < 45 else 100)
        for i, symbol in enumerate(SYMBOLS)
    }
    return index, stocks


def test_aligned_50_stock_analysis_counts_breadth_and_movers():
    index, stocks = sample()
    result = analyse_aligned_15m(index, stocks, expected_symbols=SYMBOLS)
    assert (result.advancing, result.declining, result.unchanged) == (30, 15, 5)
    assert result.breadth == "positive"
    assert result.index_change_pct == pytest.approx(0.2)
    assert result.equal_weight_average_change_pct == pytest.approx(0.6)
    assert len(result.strongest) == len(result.weakest) == 5


def test_missing_or_extra_constituent_fails_closed():
    index, stocks = sample()
    del stocks[SYMBOLS[0]]
    with pytest.raises(ConstituentAnalysisError, match="set mismatch"):
        analyse_aligned_15m(index, stocks, expected_symbols=SYMBOLS)


def test_timestamp_mismatch_fails_closed():
    index, stocks = sample()
    stocks[SYMBOLS[0]] = make_candle(100, 101, STAMP + timedelta(minutes=15))
    with pytest.raises(ConstituentAnalysisError, match="not aligned"):
        analyse_aligned_15m(index, stocks, expected_symbols=SYMBOLS)


def test_constituent_list_must_be_exactly_50_unique_symbols():
    index, stocks = sample()
    with pytest.raises(ConstituentAnalysisError, match="exactly 50"):
        analyse_aligned_15m(index, stocks, expected_symbols=SYMBOLS[:-1])


def test_unchanged_tolerance_is_applied():
    index, stocks = sample()
    stocks = {symbol: make_candle(100, 100.005) for symbol in SYMBOLS}
    result = analyse_aligned_15m(index, stocks, expected_symbols=SYMBOLS)
    assert result.unchanged == 50
    assert result.advancing == result.declining == 0
