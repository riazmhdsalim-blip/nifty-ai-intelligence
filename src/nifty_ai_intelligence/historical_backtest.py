"""Historical NIFTY signal backtesting and train-only threshold calibration.

The engine tests directional NIFTY spot-proxy returns, not option P&L. It enters
at the next 15-minute candle open after a signal is known and exits on a later
same-session close. It never uses future bars to generate a signal.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import isfinite
from pathlib import Path
from statistics import median
from typing import Iterable, Mapping, Sequence

from .agents import AgentConfig
from .candles import Candle
from .constituent_analysis import FifteenMinuteAnalysis, analyse_aligned_15m
from .decision_pipeline import evaluate_snapshot
from .instruments import InstrumentSet
from .models import InstrumentQuote, MarketSnapshot, Verdict


BAR_INTERVAL = timedelta(minutes=15)
CSV_COLUMNS = (
    "timestamp",
    "instrument_key",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "previous_close",
)


class HistoricalDataError(ValueError):
    """Raised when historical candles cannot form a complete, trustworthy dataset."""


@dataclass(frozen=True)
class HistoricalBar:
    timestamp: datetime
    instrument_key: str
    candle: Candle
    previous_close: float


@dataclass(frozen=True)
class HistoricalFrame:
    timestamp: datetime
    bar_end: datetime
    index_candle: Candle
    constituent_candles: Mapping[str, Candle]
    index_previous_close: float
    constituent_previous_closes: Mapping[str, float]


@dataclass(frozen=True)
class BacktestTrade:
    signal_time: datetime
    entry_time: datetime
    exit_time: datetime
    verdict: Verdict
    horizon_bars: int
    entry_price: float
    exit_price: float
    gross_return_pct: float
    net_return_pct: float
    maximum_favourable_excursion_pct: float
    maximum_adverse_excursion_pct: float


@dataclass(frozen=True)
class HorizonStatistics:
    horizon_bars: int
    trades: int
    wins: int
    losses: int
    breakeven: int
    win_rate_pct: float | None
    average_net_return_pct: float | None
    median_net_return_pct: float | None
    profit_factor: float | None
    average_favourable_excursion_pct: float | None
    average_adverse_excursion_pct: float | None


@dataclass(frozen=True)
class BacktestReport:
    first_session: date | None
    last_session: date | None
    sessions: int
    aligned_bars: int
    buy_call_signals: int
    buy_put_signals: int
    wait_signals: int
    skipped_trade_windows: int
    horizon_statistics: tuple[HorizonStatistics, ...]
    trades: tuple[BacktestTrade, ...]
    limitation: str = (
        "Directional NIFTY spot-proxy study only. Not option P&L; excludes option premium, "
        "Greeks, IV, bid/ask spread, brokerage, taxes, slippage, lot sizing, and overlapping-position capital constraints. "
        "Uses the current NIFTY 50 constituent list throughout the selected history; windows crossing a rebalance can have survivorship bias."
    )


@dataclass(frozen=True)
class CalibrationCandidate:
    config: AgentConfig
    trades: int
    average_return_pct: float | None
    win_rate_pct: float | None
    score: float | None


@dataclass(frozen=True)
class CalibrationResult:
    selected_config: AgentConfig | None
    candidates_tested: int
    eligible_candidates: int
    minimum_training_trades: int
    leaderboard: tuple[CalibrationCandidate, ...]
    note: str = "Calibration uses training data only. The holdout period must remain untouched."


def _aware_timestamp(value: str, row_number: int) -> datetime:
    try:
        stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise HistoricalDataError(f"row {row_number}: timestamp is invalid") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise HistoricalDataError(f"row {row_number}: timestamp must include a timezone")
    if stamp.minute % 15 != 0 or stamp.second != 0 or stamp.microsecond != 0:
        raise HistoricalDataError(f"row {row_number}: timestamp is not aligned to a 15-minute boundary")
    return stamp


def _positive_float(value: str, field: str, row_number: int) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise HistoricalDataError(f"row {row_number}: {field} is not numeric") from exc
    if not isfinite(result) or result <= 0:
        raise HistoricalDataError(f"row {row_number}: {field} must be finite and positive")
    return result


def load_historical_csv(
    csv_path: str | Path,
    instruments: InstrumentSet,
) -> tuple[HistoricalFrame, ...]:
    """Load one row per instrument per 15-minute timestamp with prior-day close attached.

    Required CSV columns: timestamp,instrument_key,open,high,low,close,volume,previous_close.
    Each timestamp must contain NIFTY 50 index + all 50 current constituents exactly once.
    Previous_close must be constant for each instrument throughout one trading session.
    """
    required_keys = {instruments.index_key, *instruments.constituent_keys}
    if len(required_keys) != 51 or len(instruments.constituent_keys) != 50:
        raise HistoricalDataError("InstrumentSet must contain the NIFTY index and 50 unique constituents")

    groups: dict[datetime, dict[str, HistoricalBar]] = {}
    prior_closes_by_day: dict[tuple[date, str], float] = {}
    try:
        handle = Path(csv_path).open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise HistoricalDataError(f"cannot open historical CSV: {exc}") from exc

    with handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not set(CSV_COLUMNS).issubset(set(reader.fieldnames)):
            raise HistoricalDataError("CSV is missing required columns: " + ", ".join(CSV_COLUMNS))
        for row_number, row in enumerate(reader, start=2):
            key = (row.get("instrument_key") or "").strip()
            if key not in required_keys:
                raise HistoricalDataError(f"row {row_number}: unexpected instrument key {key!r}")
            stamp = _aware_timestamp(row.get("timestamp") or "", row_number)
            try:
                volume = int(row.get("volume") or "")
                if volume < 0:
                    raise ValueError("negative volume")
            except (TypeError, ValueError, OverflowError) as exc:
                raise HistoricalDataError(f"row {row_number}: volume must be a non-negative integer") from exc
            candle = Candle(
                timestamp=stamp,
                open=_positive_float(row.get("open") or "", "open", row_number),
                high=_positive_float(row.get("high") or "", "high", row_number),
                low=_positive_float(row.get("low") or "", "low", row_number),
                close=_positive_float(row.get("close") or "", "close", row_number),
                volume=volume,
            )
            previous_close = _positive_float(
                row.get("previous_close") or "", "previous_close", row_number
            )
            session_date = stamp.date()
            previous_key = (session_date, key)
            known_previous = prior_closes_by_day.setdefault(previous_key, previous_close)
            if known_previous != previous_close:
                raise HistoricalDataError(
                    f"row {row_number}: previous_close changed within the same session for {key}"
                )
            instrument_rows = groups.setdefault(stamp, {})
            if key in instrument_rows:
                raise HistoricalDataError(
                    f"row {row_number}: duplicate {key} candle for {stamp.isoformat()}"
                )
            instrument_rows[key] = HistoricalBar(stamp, key, candle, previous_close)

    if not groups:
        raise HistoricalDataError("historical CSV contains no candle rows")

    frames: list[HistoricalFrame] = []
    for stamp in sorted(groups):
        rows = groups[stamp]
        missing = required_keys - set(rows)
        extra = set(rows) - required_keys
        if missing or extra or len(rows) != 51:
            raise HistoricalDataError(
                f"{stamp.isoformat()}: expected exactly 51 instruments; "
                f"missing={sorted(missing)} extra={sorted(extra)}"
            )
        bar_end = stamp + BAR_INTERVAL
        index_row = rows[instruments.index_key]
        stocks = {
            key: rows[key].candle for key in instruments.constituent_keys
        }
        stock_previous = {
            key: rows[key].previous_close for key in instruments.constituent_keys
        }
        frames.append(
            HistoricalFrame(
                stamp,
                bar_end,
                index_row.candle,
                stocks,
                index_row.previous_close,
                stock_previous,
            )
        )

    # A single session cannot have gaps hidden inside a sequence used as "next bar".
    return tuple(frames)


def build_snapshot_and_15m_analysis(
    frame: HistoricalFrame,
    instruments: InstrumentSet,
) -> tuple[MarketSnapshot, FifteenMinuteAnalysis]:
    """Convert one fully aligned completed historical bar into the live decision contracts."""
    if set(frame.constituent_candles) != set(instruments.constituent_keys):
        raise HistoricalDataError("frame does not contain exactly the configured 50 constituents")
    quotes = tuple(
        InstrumentQuote(
            instrument_key=key,
            last_price=frame.constituent_candles[key].close,
            previous_close=frame.constituent_previous_closes[key],
            volume=frame.constituent_candles[key].volume,
            # A closed bar's close is only known at bar_end; this is a derived
            # historical observation time, not a simulated pre-close timestamp.
            observed_at=frame.bar_end,
        )
        for key in instruments.constituent_keys
    )
    index_quote = InstrumentQuote(
        instrument_key=instruments.index_key,
        last_price=frame.index_candle.close,
        previous_close=frame.index_previous_close,
        volume=frame.index_candle.volume,
        observed_at=frame.bar_end,
    )
    snapshot = MarketSnapshot(
        snapshot_id=f"hist-{frame.timestamp.isoformat()}",
        created_at=frame.bar_end,
        market="NIFTY 50",
        index_quote=index_quote,
        constituent_quotes=quotes,
        india_vix=None,
        required_data_complete=True,
        data_quality_notes=(),
    )
    stock_by_symbol = {
        symbol: frame.constituent_candles[key]
        for symbol, key in zip(instruments.symbols, instruments.constituent_keys, strict=True)
    }
    analysis = analyse_aligned_15m(
        frame.index_candle,
        stock_by_symbol,
        expected_symbols=instruments.symbols,
    )
    return snapshot, analysis


def _statistics(horizon: int, trades: Sequence[BacktestTrade]) -> HorizonStatistics:
    returns = [trade.net_return_pct for trade in trades]
    wins = [value for value in returns if value > 0]
    losses = [value for value in returns if value < 0]
    gross_wins = sum(wins)
    gross_losses = abs(sum(losses))
    return HorizonStatistics(
        horizon_bars=horizon,
        trades=len(trades),
        wins=len(wins),
        losses=len(losses),
        breakeven=len(returns) - len(wins) - len(losses),
        win_rate_pct=(len(wins) / len(returns) * 100) if returns else None,
        average_net_return_pct=(sum(returns) / len(returns)) if returns else None,
        median_net_return_pct=median(returns) if returns else None,
        profit_factor=(gross_wins / gross_losses if gross_losses else None),
        average_favourable_excursion_pct=(
            sum(t.maximum_favourable_excursion_pct for t in trades) / len(trades) if trades else None
        ),
        average_adverse_excursion_pct=(
            sum(t.maximum_adverse_excursion_pct for t in trades) / len(trades) if trades else None
        ),
    )


def run_backtest(
    frames: Sequence[HistoricalFrame],
    instruments: InstrumentSet,
    *,
    config: AgentConfig = AgentConfig(require_15m_confirmation=True),
    holding_horizons: Sequence[int] = (1, 2, 4),
    round_trip_cost_bps: float = 0.0,
) -> BacktestReport:
    """Evaluate signal bars and simulate next-bar-open entry, same-session exits."""
    ordered = tuple(sorted(frames, key=lambda item: item.timestamp))
    if not ordered:
        raise HistoricalDataError("no historical frames supplied")
    if not holding_horizons or any(not isinstance(x, int) or x <= 0 for x in holding_horizons):
        raise ValueError("holding_horizons must contain positive whole-bar durations")
    if not isfinite(round_trip_cost_bps) or round_trip_cost_bps < 0 or round_trip_cost_bps > 500:
        raise ValueError("round_trip_cost_bps must be between 0 and 500")

    for previous, current in zip(ordered, ordered[1:]):
        if current.timestamp <= previous.timestamp:
            raise HistoricalDataError("historical frames contain duplicate or unordered timestamps")

    horizon_trades: dict[int, list[BacktestTrade]] = {h: [] for h in holding_horizons}
    calls = puts = waits = skipped = 0
    for index, frame in enumerate(ordered):
        snapshot, analysis = build_snapshot_and_15m_analysis(frame, instruments)
        decision = evaluate_snapshot(
            snapshot,
            now=frame.bar_end,
            config=config,
            fifteen_minute_analysis=analysis,
        ).judge_decision
        if decision.verdict == Verdict.BUY_CALL:
            calls += 1
        elif decision.verdict == Verdict.BUY_PUT:
            puts += 1
        else:
            waits += 1
            continue

        for horizon in holding_horizons:
            # Signal is known only after current bar closes. Entry is next bar open.
            end_index = index + horizon
            future = ordered[index + 1 : end_index + 1]
            if len(future) != horizon:
                skipped += 1
                continue
            same_session = all(item.timestamp.date() == frame.timestamp.date() for item in future)
            expected_timestamps = tuple(
                frame.timestamp + BAR_INTERVAL * step for step in range(1, horizon + 1)
            )
            contiguous = tuple(item.timestamp for item in future) == expected_timestamps
            if not same_session or not contiguous:
                skipped += 1
                continue

            entry_bar = future[0].index_candle
            exit_bar = future[-1].index_candle
            entry_price = entry_bar.open
            exit_price = exit_bar.close
            underlying_return = (exit_price / entry_price - 1.0) * 100.0
            gross_return = (
                underlying_return
                if decision.verdict == Verdict.BUY_CALL
                else -underlying_return
            )
            net_return = gross_return - (round_trip_cost_bps / 100.0)
            highs = [item.index_candle.high for item in future]
            lows = [item.index_candle.low for item in future]
            if decision.verdict == Verdict.BUY_CALL:
                favourable = (max(highs) / entry_price - 1.0) * 100.0
                adverse = max(0.0, (1.0 - min(lows) / entry_price) * 100.0)
            else:
                favourable = (1.0 - min(lows) / entry_price) * 100.0
                adverse = max(0.0, (max(highs) / entry_price - 1.0) * 100.0)

            horizon_trades[horizon].append(
                BacktestTrade(
                    signal_time=frame.bar_end,
                    entry_time=future[0].timestamp,
                    exit_time=future[-1].timestamp + BAR_INTERVAL,
                    verdict=decision.verdict,
                    horizon_bars=horizon,
                    entry_price=entry_price,
                    exit_price=exit_price,
                    gross_return_pct=gross_return,
                    net_return_pct=net_return,
                    maximum_favourable_excursion_pct=max(0.0, favourable),
                    maximum_adverse_excursion_pct=adverse,
                )
            )

    sessions = sorted({frame.timestamp.date() for frame in ordered})
    return BacktestReport(
        first_session=sessions[0] if sessions else None,
        last_session=sessions[-1] if sessions else None,
        sessions=len(sessions),
        aligned_bars=len(ordered),
        buy_call_signals=calls,
        buy_put_signals=puts,
        wait_signals=waits,
        skipped_trade_windows=skipped,
        horizon_statistics=tuple(_statistics(h, horizon_trades[h]) for h in holding_horizons),
        trades=tuple(trade for horizon in holding_horizons for trade in horizon_trades[horizon]),
    )


def chronological_split(
    frames: Sequence[HistoricalFrame],
    *,
    training_fraction: float = 0.70,
) -> tuple[tuple[HistoricalFrame, ...], tuple[HistoricalFrame, ...]]:
    """Split by whole trading sessions; later sessions are kept as untouched holdout."""
    if not 0.5 <= training_fraction < 1.0:
        raise ValueError("training_fraction must be at least 0.5 and less than 1")
    ordered = tuple(sorted(frames, key=lambda item: item.timestamp))
    days = sorted({item.timestamp.date() for item in ordered})
    if len(days) < 2:
        raise HistoricalDataError("at least two separate trading sessions are required for a holdout")
    split_at = max(1, min(len(days) - 1, int(len(days) * training_fraction)))
    train_days = set(days[:split_at])
    train = tuple(item for item in ordered if item.timestamp.date() in train_days)
    holdout = tuple(item for item in ordered if item.timestamp.date() not in train_days)
    if not train or not holdout:
        raise HistoricalDataError("chronological split produced an empty partition")
    return train, holdout


def calibrate_thresholds(
    training_frames: Sequence[HistoricalFrame],
    instruments: InstrumentSet,
    *,
    candidate_configs: Iterable[AgentConfig] | None = None,
    minimum_training_trades: int = 30,
    scoring_horizon: int = 1,
) -> CalibrationResult:
    """Select thresholds on the training partition only; do not pass holdout rows here."""
    if minimum_training_trades < 1:
        raise ValueError("minimum_training_trades must be positive")
    candidates = tuple(candidate_configs or (
        AgentConfig(
            min_index_move_pct=index_move,
            min_average_constituent_move_pct=average_move,
            min_breadth_fraction=breadth,
            require_15m_confirmation=True,
            min_15m_index_move_pct=intraday_move,
            min_15m_average_constituent_move_pct=intraday_average,
        )
        for index_move in (0.10, 0.15)
        for average_move in (0.05, 0.08)
        for breadth in (0.60, 0.70)
        for intraday_move in (0.05, 0.10)
        for intraday_average in (0.025, 0.05)
    ))
    if not candidates:
        raise ValueError("at least one candidate configuration is required")

    leaderboard: list[CalibrationCandidate] = []
    for config in candidates:
        report = run_backtest(
            training_frames,
            instruments,
            config=config,
            holding_horizons=(scoring_horizon,),
        )
        stats = report.horizon_statistics[0]
        eligible = stats.trades >= minimum_training_trades
        score = (
            stats.average_net_return_pct
            if eligible and stats.average_net_return_pct is not None
            else None
        )
        leaderboard.append(
            CalibrationCandidate(
                config=config,
                trades=stats.trades,
                average_return_pct=stats.average_net_return_pct,
                win_rate_pct=stats.win_rate_pct,
                score=score,
            )
        )
    eligible_rows = [item for item in leaderboard if item.score is not None]
    eligible_rows.sort(
        key=lambda item: (
            item.score if item.score is not None else float("-inf"),
            item.win_rate_pct if item.win_rate_pct is not None else float("-inf"),
            item.trades,
        ),
        reverse=True,
    )
    selected = eligible_rows[0].config if eligible_rows else None
    return CalibrationResult(
        selected_config=selected,
        candidates_tested=len(leaderboard),
        eligible_candidates=len(eligible_rows),
        minimum_training_trades=minimum_training_trades,
        leaderboard=tuple(eligible_rows + [item for item in leaderboard if item.score is None]),
    )


@dataclass(frozen=True)
class WalkForwardReport:
    training: BacktestReport
    holdout: BacktestReport
    calibration: CalibrationResult


def walk_forward_backtest(
    frames: Sequence[HistoricalFrame],
    instruments: InstrumentSet,
    *,
    training_fraction: float = 0.70,
    minimum_training_trades: int = 30,
    candidate_configs: Iterable[AgentConfig] | None = None,
    holding_horizons: Sequence[int] = (1, 2, 4),
) -> WalkForwardReport:
    """Calibrate on early sessions and score the chosen config on later unseen sessions."""
    training, holdout = chronological_split(frames, training_fraction=training_fraction)
    calibration = calibrate_thresholds(
        training,
        instruments,
        candidate_configs=candidate_configs,
        minimum_training_trades=minimum_training_trades,
    )
    if calibration.selected_config is None:
        raise HistoricalDataError(
            "no threshold candidate met the minimum training sample; collect more history "
            "or lower the minimum sample only with an explicit research justification"
        )
    train_report = run_backtest(
        training,
        instruments,
        config=calibration.selected_config,
        holding_horizons=holding_horizons,
    )
    holdout_report = run_backtest(
        holdout,
        instruments,
        config=calibration.selected_config,
        holding_horizons=holding_horizons,
    )
    return WalkForwardReport(train_report, holdout_report, calibration)
