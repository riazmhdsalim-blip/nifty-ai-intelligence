"""Fail-closed validation: bad or stale data must never produce a trade verdict."""
from __future__ import annotations
from datetime import datetime, timezone
from .models import MarketSnapshot

def validate_snapshot(snapshot: MarketSnapshot, *, now: datetime | None = None,
                      max_age_seconds: int = 10, expected_constituents: int = 50) -> tuple[str, ...]:
    errors: list[str] = []
    current = now or datetime.now(timezone.utc)
    if snapshot.created_at.tzinfo is None:
        errors.append("snapshot timestamp is not timezone-aware")
    else:
        age = (current - snapshot.created_at).total_seconds()
        if age < -2:
            errors.append("snapshot timestamp is unexpectedly in the future")
        elif age > max_age_seconds:
            errors.append(f"snapshot is stale ({age:.1f}s old)")
    if not snapshot.required_data_complete:
        errors.append("required market data is incomplete")
    if len(snapshot.constituent_quotes) != expected_constituents:
        errors.append(f"expected {expected_constituents} constituent quotes; received {len(snapshot.constituent_quotes)}")
    errors.extend(snapshot.data_quality_notes)
    for quote in (snapshot.index_quote, *snapshot.constituent_quotes):
        if quote.observed_at.tzinfo is None:
            errors.append(f"{quote.instrument_key}: quote timestamp is not timezone-aware")
        else:
            quote_age = (current - quote.observed_at).total_seconds()
            if quote_age < -2:
                errors.append(f"{quote.instrument_key}: quote timestamp is unexpectedly in the future")
            elif quote_age > max_age_seconds:
                errors.append(f"{quote.instrument_key}: quote is stale")
    return tuple(dict.fromkeys(errors))
