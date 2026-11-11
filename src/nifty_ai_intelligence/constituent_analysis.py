"""Strictly aligned 15-minute NIFTY 50 constituent breadth analysis.

This module reports equal-weight constituent moves, not index-weighted contribution.
It intentionally fails closed when any constituent or the index candle is missing
or timestamps do not match.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Mapping

from .candles import Candle


class ConstituentAnalysisError(ValueError):
    """Raised when the requested constituent interval is incomplete or inconsistent."""


@dataclass(frozen=True)
class StockMove:
    symbol: str
    open: float
    close: float
    change_pct: float


@dataclass(frozen=True)
class FifteenMinuteAnalysis:
    timestamp: datetime
    index_open: float
    index_close: float
    index_change_pct: float
    advancing: int
    declining: int
    unchanged: int
    equal_weight_average_change_pct: float
    strongest: tuple[StockMove, ...]
    weakest: tuple[StockMove, ...]

    @property
    def breadth(self) -> str:
        if self.advancing > self.declining:
            return "positive"
        if self.declining > self.advancing:
            return "negative"
        return "balanced"


def analyse_aligned_15m(
    index_candle: Candle,
    constituent_candles: Mapping[str, Candle],
    *,
    expected_symbols: tuple[str, ...],
    movers_count: int = 5,
    unchanged_tolerance_pct: float = 0.01,
) -> FifteenMinuteAnalysis:
    """Analyse one completed, common 15-minute interval for the index and all 50 stocks."""
    if len(expected_symbols) != 50 or len(set(expected_symbols)) != 50:
        raise ConstituentAnalysisError("expected_symbols must contain exactly 50 unique NIFTY constituents")
    if set(constituent_candles) != set(expected_symbols):
        missing = sorted(set(expected_symbols) - set(constituent_candles))
        extra = sorted(set(constituent_candles) - set(expected_symbols))
        raise ConstituentAnalysisError(f"constituent set mismatch; missing={missing}; extra={extra}")
    if movers_count < 1:
        raise ValueError("movers_count must be at least 1")
    if unchanged_tolerance_pct < 0:
        raise ValueError("unchanged_tolerance_pct cannot be negative")

    timestamp = index_candle.timestamp
    mismatched = sorted(
        symbol for symbol, candle in constituent_candles.items()
        if candle.timestamp != timestamp
    )
    if mismatched:
        raise ConstituentAnalysisError(
            "15-minute timestamps are not aligned for: " + ", ".join(mismatched)
        )

    moves = []
    for symbol in expected_symbols:
        candle = constituent_candles[symbol]
        change = (candle.close - candle.open) / candle.open * 100.0
        moves.append(StockMove(symbol, candle.open, candle.close, change))

    advancing = sum(move.change_pct > unchanged_tolerance_pct for move in moves)
    declining = sum(move.change_pct < -unchanged_tolerance_pct for move in moves)
    unchanged = len(moves) - advancing - declining
    average = sum(move.change_pct for move in moves) / len(moves)
    index_change = (index_candle.close - index_candle.open) / index_candle.open * 100.0

    return FifteenMinuteAnalysis(
        timestamp=timestamp,
        index_open=index_candle.open,
        index_close=index_candle.close,
        index_change_pct=index_change,
        advancing=advancing,
        declining=declining,
        unchanged=unchanged,
        equal_weight_average_change_pct=average,
        strongest=tuple(sorted(moves, key=lambda move: (-move.change_pct, move.symbol))[:movers_count]),
        weakest=tuple(sorted(moves, key=lambda move: (move.change_pct, move.symbol))[:movers_count]),
    )
