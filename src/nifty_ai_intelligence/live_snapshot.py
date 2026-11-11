"""Build immutable quote snapshots from normalized live-feed and REST updates."""
from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
from typing import Any, Mapping, Protocol
from uuid import uuid4

from .models import InstrumentQuote, MarketSnapshot


class InstrumentSetLike(Protocol):
    """Minimum instrument-set shape shared by Upstox and Dhan providers."""
    index_key: str
    vix_key: str
    constituent_keys: tuple[str, ...]
    symbols: tuple[str, ...]

    @property
    def all_quote_keys(self) -> tuple[str, ...]: ...


class FeedEventLike(Protocol):
    """Minimal event shape accepted by the provider-neutral snapshot builder."""
    feeds: Mapping[str, dict]


class FeedSnapshotError(RuntimeError):
    """Raised when a live-feed update cannot be interpreted safely."""


def _as_number(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise FeedSnapshotError(f"invalid {field}") from exc
    if not isfinite(number) or number <= 0:
        raise FeedSnapshotError(f"{field} must be finite and positive")
    return number


def _feed_ltpc(feed: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """Return LTPC data and its containing market payload for supported feed modes."""
    if isinstance(feed.get("ltpc"), dict):
        return feed["ltpc"], feed
    full = feed.get("fullFeed")
    if isinstance(full, dict):
        for name in ("indexFF", "marketFF"):
            section = full.get(name)
            if isinstance(section, dict) and isinstance(section.get("ltpc"), dict):
                return section["ltpc"], section
    first_level = feed.get("firstLevelWithGreeks")
    if isinstance(first_level, dict) and isinstance(first_level.get("ltpc"), dict):
        return first_level["ltpc"], first_level
    raise FeedSnapshotError("feed update does not contain a supported LTPC structure")


def _to_quote(key: str, feed: Mapping[str, Any]) -> InstrumentQuote:
    ltpc, detail = _feed_ltpc(feed)
    last_price = _as_number(ltpc.get("ltp"), "last traded price")
    previous_close = _as_number(ltpc.get("cp"), "previous close")
    raw_timestamp = ltpc.get("ltt")
    try:
        timestamp_ms = int(raw_timestamp)
        if timestamp_ms <= 0:
            raise ValueError("timestamp must be positive milliseconds")
        observed_at = datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise FeedSnapshotError("feed update has no valid exchange last-trade timestamp") from exc

    raw_volume = detail.get("vtt")
    if raw_volume is None:
        raw_volume = detail.get("volume")
    try:
        volume = int(raw_volume) if raw_volume is not None else None
    except (TypeError, ValueError, OverflowError) as exc:
        raise FeedSnapshotError("feed volume is invalid") from exc
    if volume is not None and volume < 0:
        raise FeedSnapshotError("feed volume cannot be negative")
    return InstrumentQuote(key, last_price, previous_close, volume, observed_at)


class LiveFeedSnapshotBuilder:
    """Accumulate live-feed timestamps and explicit REST observation timestamps."""

    def __init__(self, instruments: InstrumentSetLike):
        if len(instruments.constituent_keys) != 50 or len(set(instruments.constituent_keys)) != 50:
            raise ValueError("InstrumentSet must contain exactly 50 unique constituent keys")
        self.instruments = instruments
        self._quotes: dict[str, InstrumentQuote] = {}
        self._errors: dict[str, str] = {}

    def ingest(self, event: FeedEventLike) -> None:
        for key, raw_feed in event.feeds.items():
            if key not in self.instruments.all_quote_keys:
                continue
            if not isinstance(raw_feed, dict):
                self._errors[key] = "feed payload is not an object"
                continue
            try:
                self._quotes[key] = _to_quote(key, raw_feed)
                self._errors.pop(key, None)
            except FeedSnapshotError as exc:
                self._errors[key] = str(exc)

    def ingest_quotes(self, quotes: Mapping[str, InstrumentQuote]) -> None:
        """Merge already-normalized provider snapshots such as Dhan REST index quotes."""
        for key, quote in quotes.items():
            if key not in self.instruments.all_quote_keys:
                continue
            if not isinstance(quote, InstrumentQuote) or quote.instrument_key != key:
                self._errors[key] = "normalized quote key does not match its instrument"
                continue
            if quote.observed_at.tzinfo is None or quote.observed_at.utcoffset() is None:
                self._errors[key] = "normalized quote timestamp must be timezone-aware"
                continue
            if quote.previous_close is None or quote.previous_close <= 0:
                self._errors[key] = "normalized quote has no valid reference close"
                continue
            self._quotes[key] = quote
            self._errors.pop(key, None)

    def build(self, *, now: datetime | None = None, max_age_seconds: int = 10) -> MarketSnapshot:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("snapshot time must be timezone-aware")
        if max_age_seconds <= 0:
            raise ValueError("max_age_seconds must be positive")

        notes: list[str] = []
        ordered_keys = self.instruments.all_quote_keys
        for key in ordered_keys:
            quote = self._quotes.get(key)
            if quote is None:
                notes.append(f"Missing live feed quote: {key}")
            elif (current - quote.observed_at).total_seconds() > max_age_seconds:
                notes.append(f"Stale live feed quote: {key}")
            elif (current - quote.observed_at).total_seconds() < -2:
                notes.append(f"Future-dated live feed quote: {key}")
            if key in self._errors:
                notes.append(f"{key}: {self._errors[key]}")

        def get_or_placeholder(key: str) -> InstrumentQuote:
            quote = self._quotes.get(key)
            return quote if quote is not None else InstrumentQuote(key, 0.01, None, None, current)

        index_quote = get_or_placeholder(self.instruments.index_key)
        vix_quote = get_or_placeholder(self.instruments.vix_key)
        constituents = tuple(get_or_placeholder(key) for key in self.instruments.constituent_keys)
        return MarketSnapshot(
            snapshot_id=str(uuid4()),
            created_at=current,
            market="NIFTY 50",
            index_quote=index_quote,
            constituent_quotes=constituents,
            india_vix=vix_quote.last_price if self.instruments.vix_key in self._quotes else None,
            required_data_complete=not notes and len(constituents) == 50,
            data_quality_notes=tuple(notes),
        )
