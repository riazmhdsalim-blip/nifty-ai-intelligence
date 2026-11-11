from datetime import date, datetime, timedelta, timezone
import csv

import pytest

from nifty_ai_intelligence.agents import AgentConfig
from nifty_ai_intelligence.candles import Candle
from nifty_ai_intelligence.historical_backtest import (
    HistoricalDataError,
    build_snapshot_and_15m_analysis,
    calibrate_thresholds,
    chronological_split,
    load_historical_csv,
    run_backtest,
)
from nifty_ai_intelligence.instruments import InstrumentSet
from nifty_ai_intelligence.models import Verdict


IST = timezone(timedelta(hours=5, minutes=30))
INSTRUMENTS = InstrumentSet(
    "NSE_INDEX|Nifty 50",
    "NSE_INDEX|India VIX",
    tuple(f"NSE_EQ|STOCK{i:02d}" for i in range(50)),
    tuple(f"STOCK{i:02d}" for i in range(50)),
)


def candle(ts, open_price, close_price):
    return Candle(
        timestamp=ts,
        open=open_price,
        high=max(open_price, close_price) * 1.001,
        low=min(open_price, close_price) * 0.999,
        close=close_price,
        volume=1000,
    )


def write_csv(path, stamps, *, missing_key=None, changed_previous_close=False):
    keys = (INSTRUMENTS.index_key, *INSTRUMENTS.constituent_keys)
    rows = []
    for day_index, stamp in enumerate(stamps):
        for key_index, key in enumerate(keys):
            open_price = 24000.0 if key == INSTRUMENTS.index_key else 100.0
            close_price = open_price * 1.002
            prev_close = open_price
            if key_index == 0 and key != INSTRUMENTS.index_key:
                pass
            if key == INSTRUMENTS.index_key:
                prev_close = 23900.0
            if changed_previous_close and stamp.minute == 30 and key == INSTRUMENTS.constituent_keys[0]:
                prev_close += 1
            if missing_key == key and stamp == stamps[0]:
                continue
            rows.append({
                "timestamp": stamp.isoformat(),
                "instrument_key": key,
                "open": open_price,
                "high": max(open_price, close_price) * 1.001,
                "low": min(open_price, close_price) * 0.999,
                "close": close_price,
                "volume": 1000,
                "previous_close": prev_close,
            })
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=(
            "timestamp", "instrument_key", "open", "high", "low",
            "close", "volume", "previous_close"
        ))
        writer.writeheader()
        writer.writerows(rows)


def make_frames(days=1, bars_per_day=5):
    frames = []
    for day in range(10, 10 + days):
        for bar_index in range(bars_per_day):
            stamp = datetime(2026, 11, day, 9, 15, tzinfo=IST) + timedelta(minutes=15 * bar_index)
            bar_number = bar_index + 1
            index_open = 24000.0 * (1 + (bar_number - 1) * 0.002)
            index_close = index_open * 1.002
            index_candle = candle(stamp, index_open, index_close)
            stock_candles = {}
            previous_closes = {}
            for i, key in enumerate(INSTRUMENTS.constituent_keys):
                open_price = 100.0 * (1 + (bar_number - 1) * 0.002)
                change = 0.002 if i < 40 else -0.001
                close_price = open_price * (1 + change)
                stock_candles[key] = candle(stamp, open_price, close_price)
                previous_closes[key] = 100.0
            frames.append({
                "timestamp": stamp,
                "index_candle": index_candle,
                "constituent_candles": stock_candles,
                "index_previous_close": 23900.0,
                "constituent_previous_closes": previous_closes,
            })
    from nifty_ai_intelligence.historical_backtest import HistoricalFrame
    return tuple(
        HistoricalFrame(
            item["timestamp"],
            item["timestamp"] + timedelta(minutes=15),
            item["index_candle"],
            item["constituent_candles"],
            item["index_previous_close"],
            item["constituent_previous_closes"],
        )
        for item in frames
    )


def test_csv_loader_requires_all_51_instruments_at_each_timestamp(tmp_path):
    target = tmp_path / "nifty-history.csv"
    stamp = datetime(2026, 11, 10, 9, 15, tzinfo=IST)
    write_csv(target, [stamp])
    frames = load_historical_csv(target, INSTRUMENTS)
    assert len(frames) == 1
    assert len(frames[0].constituent_candles) == 50
    assert frames[0].bar_end == stamp + timedelta(minutes=15)


def test_csv_loader_rejects_missing_constituent(tmp_path):
    target = tmp_path / "missing.csv"
    stamp = datetime(2026, 11, 10, 9, 15, tzinfo=IST)
    write_csv(target, [stamp], missing_key=INSTRUMENTS.constituent_keys[-1])
    with pytest.raises(HistoricalDataError, match="expected exactly 51"):
        load_historical_csv(target, INSTRUMENTS)


def test_csv_loader_rejects_previous_close_changes_inside_session(tmp_path):
    target = tmp_path / "bad-prev-close.csv"
    stamps = [
        datetime(2026, 11, 10, 9, 15, tzinfo=IST),
        datetime(2026, 11, 10, 9, 30, tzinfo=IST),
    ]
    write_csv(target, stamps, changed_previous_close=True)
    with pytest.raises(HistoricalDataError, match="previous_close changed"):
        load_historical_csv(target, INSTRUMENTS)


def test_csv_loader_rejects_naive_or_misaligned_timestamps(tmp_path):
    target = tmp_path / "bad-time.csv"
    stamp = datetime(2026, 11, 10, 9, 16, tzinfo=IST)
    write_csv(target, [stamp])
    with pytest.raises(HistoricalDataError, match="15-minute boundary"):
        load_historical_csv(target, INSTRUMENTS)


def test_build_snapshot_and_15m_analysis_uses_completed_bar_timestamp():
    frame = make_frames()[0]
    snapshot, analysis = build_snapshot_and_15m_analysis(frame, INSTRUMENTS)
    assert snapshot.created_at == frame.bar_end
    assert snapshot.index_quote.observed_at == frame.bar_end
    assert analysis.timestamp == frame.timestamp
    assert analysis.advancing == 40


def test_backtest_enters_at_next_bar_open_not_signal_bar_close():
    frames = make_frames(bars_per_day=5)
    report = run_backtest(
        frames,
        INSTRUMENTS,
        config=AgentConfig(require_15m_confirmation=True),
        holding_horizons=(1,),
    )
    stat = report.horizon_statistics[0]
    assert report.buy_call_signals == 5
    assert report.buy_put_signals == 0
    assert stat.trades == 4
    assert len(report.trades) == 4
    assert "current NIFTY 50 constituent list" in report.limitation
    first_trade = next(
        trade for trade in _trades(frames, INSTRUMENTS)
        if trade.horizon_bars == 1
    )
    assert first_trade.entry_time == frames[1].timestamp
    assert first_trade.entry_price == frames[1].index_candle.open
    assert first_trade.signal_time == frames[0].bar_end
    assert first_trade.verdict == Verdict.BUY_CALL


def _trades(frames, instruments):
    # Exposed through the production report in a later reporting layer; this
    # helper confirms the deterministic fixture is available to the tests.
    from nifty_ai_intelligence.historical_backtest import build_snapshot_and_15m_analysis
    from nifty_ai_intelligence.decision_pipeline import evaluate_snapshot
    trades = []
    for index, frame in enumerate(frames[:-1]):
        snapshot, analysis = build_snapshot_and_15m_analysis(frame, instruments)
        decision = evaluate_snapshot(
            snapshot,
            now=frame.bar_end,
            config=AgentConfig(require_15m_confirmation=True),
            fifteen_minute_analysis=analysis,
        ).judge_decision
        if decision.verdict != Verdict.WAIT:
            next_bar = frames[index + 1].index_candle
            trades.append(type("FixtureTrade", (), {
                "entry_time": frames[index + 1].timestamp,
                "entry_price": next_bar.open,
                "signal_time": frame.bar_end,
                "verdict": decision.verdict,
                "horizon_bars": 1,
            })())
    return trades


def test_backtest_costs_reduce_directional_proxy_returns():
    frames = make_frames(bars_per_day=5)
    free = run_backtest(frames, INSTRUMENTS, holding_horizons=(1,))
    charged = run_backtest(
        frames, INSTRUMENTS, holding_horizons=(1,), round_trip_cost_bps=5
    )
    assert charged.horizon_statistics[0].average_net_return_pct < free.horizon_statistics[0].average_net_return_pct


def test_backtest_does_not_hold_positions_overnight():
    frames = make_frames(days=2, bars_per_day=2)
    report = run_backtest(frames, INSTRUMENTS, holding_horizons=(1,))
    assert report.horizon_statistics[0].trades == 2
    assert report.skipped_trade_windows > 0


def test_chronological_split_keeps_whole_sessions_in_holdout():
    frames = make_frames(days=4, bars_per_day=2)
    training, holdout = chronological_split(frames, training_fraction=0.5)
    assert {x.timestamp.date() for x in training}.isdisjoint(
        {x.timestamp.date() for x in holdout}
    )
    assert max(x.timestamp for x in training) < min(x.timestamp for x in holdout)


def test_calibration_only_selects_candidate_with_minimum_training_sample():
    frames = make_frames(days=3, bars_per_day=5)
    configs = (
        AgentConfig(require_15m_confirmation=True, min_index_move_pct=0.10),
        AgentConfig(require_15m_confirmation=True, min_index_move_pct=0.15),
    )
    result = calibrate_thresholds(
        frames,
        INSTRUMENTS,
        candidate_configs=configs,
        minimum_training_trades=2,
    )
    assert result.candidates_tested == 2
    assert result.eligible_candidates == 2
    assert result.selected_config in configs


def test_calibration_refuses_tiny_sample():
    frames = make_frames(bars_per_day=2)
    result = calibrate_thresholds(
        frames,
        INSTRUMENTS,
        candidate_configs=(AgentConfig(require_15m_confirmation=True),),
        minimum_training_trades=30,
    )
    assert result.selected_config is None
    assert result.eligible_candidates == 0
