from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from nifty_ai_intelligence.candles import Candle
from nifty_ai_intelligence.fifteen_minute_collector import (
    AlignedCandleCollectionError,
    collect_latest_aligned_15m,
    fifteen_minute_payload,
    fifteen_minute_analysis_from_payload,
)
from nifty_ai_intelligence.instruments import InstrumentSet


NOW = datetime(2026, 11, 11, 10, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
BAR = NOW - timedelta(minutes=15)


def instruments():
    return InstrumentSet(
        "NSE_INDEX|Nifty 50",
        "NSE_INDEX|India VIX",
        tuple(f"NSE_EQ|STOCK{i:02d}" for i in range(50)),
        tuple(f"STOCK{i:02d}" for i in range(50)),
    )


def make_candle(open_price=100.0, pct_change=0.1, timestamp=BAR):
    close = open_price * (1 + pct_change / 100)
    return Candle(timestamp, open_price, max(open_price, close) * 1.01,
                  min(open_price, close) * 0.99, close, 1000)


class FakeClient:
    def __init__(self, candles_by_key):
        self.candles_by_key = candles_by_key

    def get_intraday_candles(self, key, interval):
        assert interval == 15
        return self.candles_by_key[key]


def test_collects_one_common_completed_bar_for_index_and_all_50_stocks():
    inst = instruments()
    candles = {key: (make_candle(),) for key in (inst.index_key, *inst.constituent_keys)}
    result = collect_latest_aligned_15m(lambda: FakeClient(candles), inst, now=NOW)
    assert result.instrument_count == 51
    assert result.candle_timestamp == BAR
    assert result.analysis.advancing == 50
    assert result.analysis.declining == 0
    payload = fifteen_minute_payload(result)
    assert payload["breadth"] == "positive"
    assert payload["candle_timestamp"] == BAR.isoformat()
    assert len(payload["strongest"]) == 5


def test_ignores_in_progress_candle_and_uses_last_completed():
    inst = instruments()
    incomplete = NOW
    old = BAR - timedelta(minutes=15)
    candles = {
        key: (make_candle(timestamp=old), make_candle(pct_change=0.5, timestamp=incomplete))
        for key in (inst.index_key, *inst.constituent_keys)
    }
    result = collect_latest_aligned_15m(lambda: FakeClient(candles), inst, now=NOW)
    assert result.candle_timestamp == old


def test_missing_instrument_response_fails_closed():
    inst = instruments()
    candles = {key: (make_candle(),) for key in (inst.index_key, *inst.constituent_keys[:-1])}
    with pytest.raises(AlignedCandleCollectionError, match="collection incomplete"):
        collect_latest_aligned_15m(lambda: FakeClient(candles), inst, now=NOW)


def test_misaligned_timestamps_fail_closed():
    inst = instruments()
    candles = {key: (make_candle(),) for key in (inst.index_key, *inst.constituent_keys)}
    candles[inst.constituent_keys[-1]] = (make_candle(timestamp=BAR - timedelta(minutes=15)),)
    with pytest.raises(AlignedCandleCollectionError, match="no common completed"):
        collect_latest_aligned_15m(lambda: FakeClient(candles), inst, now=NOW)


def test_stale_candles_fail_closed():
    inst = instruments()
    stale = BAR - timedelta(minutes=45)
    candles = {key: (make_candle(timestamp=stale),) for key in (inst.index_key, *inst.constituent_keys)}
    with pytest.raises(AlignedCandleCollectionError, match="no recent completed"):
        collect_latest_aligned_15m(lambda: FakeClient(candles), inst, now=NOW)


def test_expected_timestamp_must_be_available_for_every_instrument():
    inst = instruments()
    candles = {key: (make_candle(),) for key in (inst.index_key, *inst.constituent_keys)}
    with pytest.raises(AlignedCandleCollectionError, match="expected completed"):
        collect_latest_aligned_15m(
            lambda: FakeClient(candles), inst, now=NOW,
            expected_timestamp=BAR - timedelta(minutes=15),
        )


@pytest.mark.parametrize("workers", [0, 11])
def test_worker_limit_is_bounded(workers):
    with pytest.raises(ValueError, match="max_workers"):
        collect_latest_aligned_15m(lambda: FakeClient({}), instruments(), now=NOW, max_workers=workers)


def test_fifteen_minute_journal_payload_round_trips():
    inst = instruments()
    candles = {key: (make_candle(),) for key in (inst.index_key, *inst.constituent_keys)}
    result = collect_latest_aligned_15m(lambda: FakeClient(candles), inst, now=NOW)
    payload = fifteen_minute_payload(result)
    restored = fifteen_minute_analysis_from_payload(payload)
    assert restored.timestamp == result.analysis.timestamp
    assert restored.index_change_pct == result.analysis.index_change_pct
    assert restored.advancing == result.analysis.advancing
    assert restored.strongest[0].symbol == result.analysis.strongest[0].symbol


def test_invalid_breadth_in_journal_payload_is_rejected():
    inst = instruments()
    candles = {key: (make_candle(),) for key in (inst.index_key, *inst.constituent_keys)}
    payload = fifteen_minute_payload(collect_latest_aligned_15m(lambda: FakeClient(candles), inst, now=NOW))
    payload["advancing"] = 49
    with pytest.raises(ValueError, match="total 50"):
        fifteen_minute_analysis_from_payload(payload)


def test_15m_refresh_retries_after_transient_failure_within_same_boundary():
    from nifty_ai_intelligence.dhan_live_monitor import should_refresh_15m

    boundary = datetime(2026, 11, 11, 10, 0, tzinfo=NOW.tzinfo)
    first_attempt = boundary + timedelta(seconds=5)
    before_retry = first_attempt + timedelta(seconds=59)
    retry_due = first_attempt + timedelta(seconds=60)

    assert should_refresh_15m(boundary, None, None, first_attempt)
    assert not should_refresh_15m(boundary, boundary, first_attempt, before_retry)
    assert should_refresh_15m(boundary, boundary, first_attempt, retry_due)


def test_15m_refresh_retries_immediately_on_new_boundary():
    from nifty_ai_intelligence.dhan_live_monitor import should_refresh_15m

    previous = datetime(2026, 11, 11, 10, 0, tzinfo=NOW.tzinfo)
    current = previous + timedelta(minutes=15)

    assert should_refresh_15m(current, previous, previous, current)
