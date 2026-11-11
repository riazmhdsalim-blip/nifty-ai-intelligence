"""Build a single timestamped NIFTY 50 snapshot from one Upstox quote response."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping
from uuid import uuid4

from .instruments import InstrumentSet
from .models import InstrumentQuote, MarketSnapshot
from .upstox import quote_observation_time


class SnapshotBuildError(RuntimeError):
    """Raised when quote payloads cannot be converted into a safe snapshot."""


def _find_quote(data: Mapping[str, Any], instrument_key: str) -> Mapping[str, Any] | None:
    # Full Market Quotes V3 keys its response by EXCHANGE:SYMBOL, while the
    # requested instrument key uses EXCHANGE|SYMBOL. Upstox also returns the
    # original instrument key in each quote's instrument_token field.
    response_key = instrument_key.replace("|", ":", 1)
    direct = data.get(response_key)
    if isinstance(direct, dict):
        token = direct.get("instrument_token")
        if token in (None, instrument_key):
            return direct
    direct = data.get(instrument_key)
    if isinstance(direct, dict):
        return direct
    for candidate in data.values():
        if isinstance(candidate, dict) and candidate.get("instrument_token") == instrument_key:
            return candidate
    return None


def _to_instrument_quote(instrument_key: str, payload: Mapping[str, Any]) -> InstrumentQuote:
    last_price = payload.get("last_price")
    if last_price is None or float(last_price) <= 0:
        raise SnapshotBuildError(f"{instrument_key}: missing or invalid last_price")
    observed_at = quote_observation_time(payload)
    if observed_at is None:
        raise SnapshotBuildError(f"{instrument_key}: provider timestamp missing; refusing to invent freshness")
    ohlc = payload.get("ohlc") if isinstance(payload.get("ohlc"), dict) else {}
    previous_close = payload.get("prev_close_price", ohlc.get("prev_close_price", ohlc.get("close")))
    volume = payload.get("volume", ohlc.get("volume"))
    return InstrumentQuote(
        instrument_key=instrument_key,
        last_price=float(last_price),
        previous_close=float(previous_close) if previous_close is not None else None,
        volume=int(volume) if volume is not None else None,
        observed_at=observed_at,
    )


def build_market_snapshot(
    quote_data: Mapping[str, Any],
    instruments: InstrumentSet,
    *,
    created_at: datetime | None = None,
) -> MarketSnapshot:
    now = created_at or datetime.now(timezone.utc)
    notes: list[str] = []

    def required(key: str, label: str) -> InstrumentQuote:
        payload = _find_quote(quote_data, key)
        if payload is None:
            notes.append(f"Missing quote: {label} ({key})")
            # A placeholder is never considered valid; it lets the snapshot
            # explicitly record incompleteness while preserving the key.
            return InstrumentQuote(key, 0.01, None, None, now)
        try:
            return _to_instrument_quote(key, payload)
        except (SnapshotBuildError, TypeError, ValueError) as exc:
            notes.append(str(exc))
            return InstrumentQuote(key, 0.01, None, None, now)

    index_quote = required(instruments.index_key, "NIFTY 50")
    vix_quote = required(instruments.vix_key, "India VIX")
    constituents = tuple(required(key, symbol) for symbol, key in zip(instruments.symbols, instruments.constituent_keys))
    complete = not notes and len(constituents) == 50
    return MarketSnapshot(
        snapshot_id=str(uuid4()),
        created_at=now,
        market="NIFTY 50",
        index_quote=index_quote,
        constituent_quotes=constituents,
        india_vix=vix_quote.last_price if not any("India VIX" in note for note in notes) else None,
        required_data_complete=complete,
        data_quality_notes=tuple(notes),
    )
