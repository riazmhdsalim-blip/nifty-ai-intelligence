"""Collect a strict common, completed 15-minute candle across NIFTY and all 50 stocks.

Each instrument has its own provider candle request. Workers create their own client
sessions so the HTTP session is never shared across threads. The collector fails
closed if any request fails or a complete common timestamp is unavailable.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Callable, Protocol

from .candles import Candle
from .constituent_analysis import FifteenMinuteAnalysis, StockMove, analyse_aligned_15m


class InstrumentSetLike(Protocol):
    """Minimum instrument-set shape required by the provider-neutral collector."""
    index_key: str
    constituent_keys: tuple[str, ...]
    symbols: tuple[str, ...]


class AlignedCandleCollectionError(RuntimeError):
    """Raised when the full NIFTY + 50 stock candle set cannot be aligned safely."""


@dataclass(frozen=True)
class CollectedFifteenMinuteBar:
    analysis: FifteenMinuteAnalysis
    instrument_count: int
    candle_timestamp: datetime


def collect_latest_aligned_15m(
    client_factory: Callable[[], object],
    instruments: InstrumentSetLike,
    *,
    now: datetime | None = None,
    expected_timestamp: datetime | None = None,
    max_workers: int = 8,
    max_closed_bar_lag_minutes: int = 20,
) -> CollectedFifteenMinuteBar:
    """Fetch index + 50 equities from a provider adapter and align completed 15m bars."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if expected_timestamp is not None and (
        expected_timestamp.tzinfo is None or expected_timestamp.utcoffset() is None
    ):
        raise ValueError("expected_timestamp must be timezone-aware")
    if max_workers < 1 or max_workers > 10:
        raise ValueError("max_workers must be between 1 and 10")
    if max_closed_bar_lag_minutes <= 0:
        raise ValueError("max_closed_bar_lag_minutes must be positive")
    if len(instruments.constituent_keys) != 50 or len(set(instruments.constituent_keys)) != 50:
        raise ValueError("InstrumentSet must contain exactly 50 unique NIFTY constituents")
    if len(instruments.symbols) != 50 or len(set(instruments.symbols)) != 50:
        raise ValueError("InstrumentSet must contain exactly 50 unique constituent symbols")

    keys = (instruments.index_key, *instruments.constituent_keys)
    responses: dict[str, tuple[Candle, ...]] = {}
    failures: list[str] = []

    def fetch_one(key: str) -> tuple[str, tuple[Candle, ...]]:
        client = client_factory()
        return key, client.get_intraday_candles(key, 15)

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(fetch_one, key): key for key in keys}
        for future in as_completed(futures):
            key = futures[future]
            try:
                response_key, candles = future.result()
                if response_key != key:
                    failures.append(f"{key}: client returned a mismatched instrument key")
                elif not candles:
                    failures.append(f"{key}: no intraday 15-minute candles returned")
                else:
                    responses[key] = candles
            except Exception as exc:
                failures.append(f"{key}: {type(exc).__name__}")

    if failures:
        raise AlignedCandleCollectionError(
            "15-minute collection incomplete; " + "; ".join(sorted(failures))
        )
    if set(responses) != set(keys):
        raise AlignedCandleCollectionError("15-minute collection did not return every required instrument")

    duration = timedelta(minutes=15)
    max_lag = timedelta(minutes=max_closed_bar_lag_minutes)
    common_timestamps: set[datetime] | None = None
    candle_index: dict[str, dict[datetime, Candle]] = {}
    for key, candles in responses.items():
        by_timestamp: dict[datetime, Candle] = {}
        for candle in candles:
            stamp = candle.timestamp
            if stamp + duration > current:
                continue  # Ignore an in-progress candle.
            if current - (stamp + duration) > max_lag:
                continue  # Ignore old candles when one or more symbols stopped updating.
            by_timestamp[stamp] = candle
        if not by_timestamp:
            raise AlignedCandleCollectionError(
                f"{key}: no recent completed 15-minute candle available"
            )
        candle_index[key] = by_timestamp
        available = set(by_timestamp)
        common_timestamps = available if common_timestamps is None else common_timestamps & available

    common = common_timestamps or set()
    if expected_timestamp is not None:
        target = expected_timestamp
        # Compare aware datetimes by instant; preserve exact interval alignment.
        if target not in common:
            raise AlignedCandleCollectionError(
                f"expected completed 15-minute candle {target.isoformat()} is not available for every instrument"
            )
        selected_timestamp = target
    else:
        if not common:
            raise AlignedCandleCollectionError(
                "NIFTY and all 50 constituents have no common completed 15-minute timestamp"
            )
        selected_timestamp = max(common)

    index_candle = candle_index[instruments.index_key][selected_timestamp]
    by_symbol = {
        symbol: candle_index[key][selected_timestamp]
        for symbol, key in zip(instruments.symbols, instruments.constituent_keys, strict=True)
    }
    analysis = analyse_aligned_15m(
        index_candle,
        by_symbol,
        expected_symbols=instruments.symbols,
    )
    return CollectedFifteenMinuteBar(
        analysis=analysis,
        instrument_count=len(keys),
        candle_timestamp=selected_timestamp,
    )


def fifteen_minute_payload(bar: CollectedFifteenMinuteBar) -> dict:
    """Convert the aligned bar result into a JSON-safe journal payload."""
    result = bar.analysis
    return {
        "candle_timestamp": bar.candle_timestamp.isoformat(),
        "instrument_count": bar.instrument_count,
        "index_open": result.index_open,
        "index_close": result.index_close,
        "index_change_pct": result.index_change_pct,
        "advancing": result.advancing,
        "declining": result.declining,
        "unchanged": result.unchanged,
        "breadth": result.breadth,
        "equal_weight_average_change_pct": result.equal_weight_average_change_pct,
        "strongest": [
            {"symbol": item.symbol, "open": item.open, "close": item.close, "change_pct": item.change_pct}
            for item in result.strongest
        ],
        "weakest": [
            {"symbol": item.symbol, "open": item.open, "close": item.close, "change_pct": item.change_pct}
            for item in result.weakest
        ],
    }


def fifteen_minute_analysis_from_payload(payload: dict) -> FifteenMinuteAnalysis:
    """Rehydrate a previously journalled aligned bar without inventing missing values."""
    if not isinstance(payload, dict):
        raise ValueError("15-minute payload must be an object")

    def moves(field: str) -> tuple[StockMove, ...]:
        rows = payload.get(field)
        if not isinstance(rows, list):
            raise ValueError(f"{field} must be a list")
        result: list[StockMove] = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"{field} contains an invalid item")
            result.append(
                StockMove(
                    symbol=str(row["symbol"]),
                    open=float(row["open"]),
                    close=float(row["close"]),
                    change_pct=float(row["change_pct"]),
                )
            )
        return tuple(result)

    timestamp = datetime.fromisoformat(str(payload["candle_timestamp"]))
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("candle_timestamp must be timezone-aware")
    advancing = int(payload["advancing"])
    declining = int(payload["declining"])
    unchanged = int(payload["unchanged"])
    if min(advancing, declining, unchanged) < 0 or advancing + declining + unchanged != 50:
        raise ValueError("15-minute breadth counts must be non-negative and total 50")
    values = (
        float(payload["index_open"]),
        float(payload["index_close"]),
        float(payload["index_change_pct"]),
        float(payload["equal_weight_average_change_pct"]),
    )
    if not all(isfinite(value) for value in values) or min(values[:2]) <= 0:
        raise ValueError("15-minute OHLC/percentage values must be finite and prices positive")
    return FifteenMinuteAnalysis(
        timestamp=timestamp,
        index_open=values[0],
        index_close=values[1],
        index_change_pct=values[2],
        advancing=advancing,
        declining=declining,
        unchanged=unchanged,
        equal_weight_average_change_pct=values[3],
        strongest=moves("strongest"),
        weakest=moves("weakest"),
    )
