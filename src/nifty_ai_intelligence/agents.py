"""Independent deterministic Bull and Bear market-analysis agents.

This is the transparent rule-based baseline for the agent pipeline, not an LLM.
All outputs are derived from one immutable MarketSnapshot and (when enabled) the
same completed, aligned 15-minute analysis. Thresholds are initial defaults and
must be calibrated with historical/paper tests.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import isfinite

from .constituent_analysis import FifteenMinuteAnalysis
from .models import AgentReport, Direction, MarketSnapshot
from .validation import validate_snapshot


@dataclass(frozen=True)
class AgentConfig:
    min_index_move_pct: float = 0.10
    min_average_constituent_move_pct: float = 0.05
    min_breadth_fraction: float = 0.60
    unchanged_tolerance_pct: float = 0.01
    require_15m_confirmation: bool = False
    min_15m_index_move_pct: float = 0.05
    min_15m_average_constituent_move_pct: float = 0.025

    def __post_init__(self) -> None:
        values = (
            self.min_index_move_pct,
            self.min_average_constituent_move_pct,
            self.min_breadth_fraction,
            self.unchanged_tolerance_pct,
            self.min_15m_index_move_pct,
            self.min_15m_average_constituent_move_pct,
        )
        if not all(isfinite(value) for value in values):
            raise ValueError("agent thresholds must be finite")
        if self.min_index_move_pct <= 0 or self.min_average_constituent_move_pct <= 0:
            raise ValueError("minimum move thresholds must be positive")
        if not 0.5 < self.min_breadth_fraction <= 1:
            raise ValueError("min_breadth_fraction must be greater than 0.5 and at most 1")
        if self.unchanged_tolerance_pct < 0:
            raise ValueError("unchanged_tolerance_pct cannot be negative")
        if self.min_15m_index_move_pct <= 0 or self.min_15m_average_constituent_move_pct <= 0:
            raise ValueError("15-minute move thresholds must be positive")


@dataclass(frozen=True)
class _MarketMetrics:
    index_change_pct: float
    average_change_pct: float
    advancing: int
    declining: int
    unchanged: int
    gainers: tuple[tuple[str, float], ...]
    losers: tuple[tuple[str, float], ...]
    vix: float | None

    @property
    def total(self) -> int:
        return self.advancing + self.declining + self.unchanged


def _instrument_symbol(instrument_key: str) -> str:
    return instrument_key.rsplit("|", 1)[-1]


def _market_metrics(snapshot: MarketSnapshot, config: AgentConfig) -> _MarketMetrics:
    if len(snapshot.constituent_quotes) != 50:
        raise ValueError("Bull/Bear agents require exactly 50 constituent quotes")
    if (
        snapshot.index_quote.previous_close is None
        or not isfinite(snapshot.index_quote.previous_close)
        or snapshot.index_quote.previous_close <= 0
        or not isfinite(snapshot.index_quote.last_price)
        or snapshot.index_quote.last_price <= 0
    ):
        raise ValueError("NIFTY last price and previous close must be finite and positive")

    index_change = (
        (snapshot.index_quote.last_price - snapshot.index_quote.previous_close)
        / snapshot.index_quote.previous_close
        * 100.0
    )
    changes: list[tuple[str, float]] = []
    for quote in snapshot.constituent_quotes:
        if quote.previous_close is None or not isfinite(quote.previous_close) or quote.previous_close <= 0:
            raise ValueError(f"previous close is missing or invalid for {quote.instrument_key}")
        if not isfinite(quote.last_price) or quote.last_price <= 0:
            raise ValueError(f"last price is invalid for {quote.instrument_key}")
        change = (quote.last_price - quote.previous_close) / quote.previous_close * 100.0
        if not isfinite(change):
            raise ValueError(f"percentage change is invalid for {quote.instrument_key}")
        changes.append((_instrument_symbol(quote.instrument_key), change))

    advancing = sum(value > config.unchanged_tolerance_pct for _, value in changes)
    declining = sum(value < -config.unchanged_tolerance_pct for _, value in changes)
    unchanged = 50 - advancing - declining
    average = sum(value for _, value in changes) / 50
    return _MarketMetrics(
        index_change_pct=index_change,
        average_change_pct=average,
        advancing=advancing,
        declining=declining,
        unchanged=unchanged,
        gainers=tuple(sorted(changes, key=lambda item: (-item[1], item[0]))[:3]),
        losers=tuple(sorted(changes, key=lambda item: (item[1], item[0]))[:3]),
        vix=snapshot.india_vix,
    )


def _strength(index_change: float, average_change: float, breadth_fraction: float) -> int:
    """Transparent 0-100 rule-strength score; not a probability or win-rate estimate."""
    score = (
        40.0
        + 20.0 * min(abs(index_change) / 0.25, 1.0)
        + 25.0 * breadth_fraction
        + 15.0 * min(abs(average_change) / 0.25, 1.0)
    )
    return max(0, min(100, round(score)))


def _bar_age_error(analysis: FifteenMinuteAnalysis, now: datetime | None) -> str | None:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        return "analysis time must be timezone-aware"
    if analysis.timestamp.tzinfo is None or analysis.timestamp.utcoffset() is None:
        return "15-minute candle timestamp is not timezone-aware"
    bar_end = analysis.timestamp + timedelta(minutes=15)
    age = (current - bar_end).total_seconds()
    if age < -2:
        return "15-minute candle is not yet complete"
    if age > 20 * 60:
        return "15-minute confirmation is stale"
    return None


def _bar_evidence(analysis: FifteenMinuteAnalysis) -> tuple[str, ...]:
    return (
        f"Completed 15-minute NIFTY move: {analysis.index_change_pct:+.3f}%.",
        f"Completed 15-minute breadth: {analysis.advancing} advancing, {analysis.declining} declining, {analysis.unchanged} unchanged.",
        f"Completed 15-minute equal-weight average constituent move: {analysis.equal_weight_average_change_pct:+.3f}%.",
    )


def run_bull_agent(
    snapshot: MarketSnapshot,
    *,
    now: datetime | None = None,
    config: AgentConfig = AgentConfig(),
    fifteen_minute_analysis: FifteenMinuteAnalysis | None = None,
) -> AgentReport:
    """Build the bullish case and explicitly record contrary evidence."""
    errors = validate_snapshot(snapshot, now=now)
    if errors:
        return AgentReport(
            "Bull", snapshot.snapshot_id, Direction.NEUTRAL,
            ("Market snapshot failed validation; bullish analysis withheld.",),
            tuple(errors), 0, "No bullish conclusion is valid until all required data is fresh and complete.",
        )
    try:
        metrics = _market_metrics(snapshot, config)
    except ValueError as exc:
        return AgentReport(
            "Bull", snapshot.snapshot_id, Direction.NEUTRAL,
            ("Required previous-close data is unavailable; bullish analysis withheld.",),
            (str(exc),), 0, "Restore complete, valid previous-close data before assessing direction.",
        )

    if config.require_15m_confirmation and fifteen_minute_analysis is None:
        return AgentReport(
            "Bull", snapshot.snapshot_id, Direction.NEUTRAL,
            ("No completed aligned 15-minute candle set is available; bullish verdict withheld.",),
            ("15-minute confirmation is mandatory for the live Judge.",), 0,
            "A common completed 15-minute candle for NIFTY and all 50 constituents is required.",
        )

    breadth = metrics.advancing / metrics.total
    qualifies = (
        metrics.index_change_pct >= config.min_index_move_pct
        and breadth >= config.min_breadth_fraction
        and metrics.average_change_pct >= config.min_average_constituent_move_pct
    )
    contradictions = [
        f"Declining constituents: {metrics.declining}/50.",
        "Bottom performers: " + ", ".join(f"{symbol} {change:+.2f}%" for symbol, change in metrics.losers) + ".",
    ]
    evidence = [
        f"NIFTY change from previous close: {metrics.index_change_pct:+.3f}%.",
        f"Constituent breadth: {metrics.advancing} advancing, {metrics.declining} declining, {metrics.unchanged} unchanged out of 50.",
        f"Equal-weight average constituent change: {metrics.average_change_pct:+.3f}%.",
        "Top gainers: " + ", ".join(f"{symbol} {change:+.2f}%" for symbol, change in metrics.gainers) + ".",
    ]
    if metrics.index_change_pct <= 0:
        contradictions.append("NIFTY is not trading above its previous close.")

    if fifteen_minute_analysis is not None:
        age_error = _bar_age_error(fifteen_minute_analysis, now)
        evidence.extend(_bar_evidence(fifteen_minute_analysis))
        if age_error:
            qualifies = False
            contradictions.append(age_error)
        else:
            qualifies = qualifies and (
                fifteen_minute_analysis.index_change_pct >= config.min_15m_index_move_pct
                and fifteen_minute_analysis.advancing / 50 >= config.min_breadth_fraction
                and fifteen_minute_analysis.equal_weight_average_change_pct >= config.min_15m_average_constituent_move_pct
            )

    if metrics.vix is not None:
        evidence.append(f"India VIX reference value: {metrics.vix:.2f}; used as context only, not as a directional trigger.")

    score = _strength(metrics.index_change_pct, metrics.average_change_pct, breadth) if qualifies else 0
    return AgentReport(
        "Bull", snapshot.snapshot_id,
        Direction.BULLISH if qualifies else Direction.NEUTRAL,
        tuple(evidence), tuple(contradictions), score,
        f"Bull case invalidates if NIFTY falls below its previous close or advancing breadth falls below {config.min_breadth_fraction:.0%}.",
    )


def run_bear_agent(
    snapshot: MarketSnapshot,
    *,
    now: datetime | None = None,
    config: AgentConfig = AgentConfig(),
    fifteen_minute_analysis: FifteenMinuteAnalysis | None = None,
) -> AgentReport:
    """Build the bearish case independently and explicitly record contrary evidence."""
    errors = validate_snapshot(snapshot, now=now)
    if errors:
        return AgentReport(
            "Bear", snapshot.snapshot_id, Direction.NEUTRAL,
            ("Market snapshot failed validation; bearish analysis withheld.",),
            tuple(errors), 0, "No bearish conclusion is valid until all required data is fresh and complete.",
        )
    try:
        metrics = _market_metrics(snapshot, config)
    except ValueError as exc:
        return AgentReport(
            "Bear", snapshot.snapshot_id, Direction.NEUTRAL,
            ("Required previous-close data is unavailable; bearish analysis withheld.",),
            (str(exc),), 0, "Restore complete, valid previous-close data before assessing direction.",
        )

    if config.require_15m_confirmation and fifteen_minute_analysis is None:
        return AgentReport(
            "Bear", snapshot.snapshot_id, Direction.NEUTRAL,
            ("No completed aligned 15-minute candle set is available; bearish verdict withheld.",),
            ("15-minute confirmation is mandatory for the live Judge.",), 0,
            "A common completed 15-minute candle for NIFTY and all 50 constituents is required.",
        )

    breadth = metrics.declining / metrics.total
    qualifies = (
        metrics.index_change_pct <= -config.min_index_move_pct
        and breadth >= config.min_breadth_fraction
        and metrics.average_change_pct <= -config.min_average_constituent_move_pct
    )
    contradictions = [
        f"Advancing constituents: {metrics.advancing}/50.",
        "Strongest performers: " + ", ".join(f"{symbol} {change:+.2f}%" for symbol, change in metrics.gainers) + ".",
    ]
    evidence = [
        f"NIFTY change from previous close: {metrics.index_change_pct:+.3f}%.",
        f"Constituent breadth: {metrics.declining} declining, {metrics.advancing} advancing, {metrics.unchanged} unchanged out of 50.",
        f"Equal-weight average constituent change: {metrics.average_change_pct:+.3f}%.",
        "Top losers: " + ", ".join(f"{symbol} {change:+.2f}%" for symbol, change in metrics.losers) + ".",
    ]
    if metrics.index_change_pct >= 0:
        contradictions.append("NIFTY is not trading below its previous close.")

    if fifteen_minute_analysis is not None:
        age_error = _bar_age_error(fifteen_minute_analysis, now)
        evidence.extend(_bar_evidence(fifteen_minute_analysis))
        if age_error:
            qualifies = False
            contradictions.append(age_error)
        else:
            qualifies = qualifies and (
                fifteen_minute_analysis.index_change_pct <= -config.min_15m_index_move_pct
                and fifteen_minute_analysis.declining / 50 >= config.min_breadth_fraction
                and fifteen_minute_analysis.equal_weight_average_change_pct <= -config.min_15m_average_constituent_move_pct
            )

    if metrics.vix is not None:
        evidence.append(f"India VIX reference value: {metrics.vix:.2f}; used as context only, not as a directional trigger.")

    score = _strength(metrics.index_change_pct, metrics.average_change_pct, breadth) if qualifies else 0
    return AgentReport(
        "Bear", snapshot.snapshot_id,
        Direction.BEARISH if qualifies else Direction.NEUTRAL,
        tuple(evidence), tuple(contradictions), score,
        f"Bear case invalidates if NIFTY rises above its previous close or declining breadth falls below {config.min_breadth_fraction:.0%}.",
    )
