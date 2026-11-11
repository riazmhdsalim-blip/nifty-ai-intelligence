"""Cloud scheduler for aligned 15-minute NIFTY constituent analysis."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .candles import UpstoxCandleDataClient
from .event_store import SQLiteEventStore
from .fifteen_minute_collector import (
    AlignedCandleCollectionError,
    collect_latest_aligned_15m,
    fifteen_minute_payload,
)
from .instruments import resolve_nifty50_instruments

LOGGER = logging.getLogger("nifty_ai_intelligence.candles")
INDIA_TZ = ZoneInfo("Asia/Kolkata")
SESSION_OPEN = clock_time(9, 15)
SESSION_CLOSE = clock_time(15, 30)
CANDLE_INTERVAL_MINUTES = 15
CLOSE_DELAY_SECONDS = 45
MAX_COLLECTION_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 30


def latest_expected_bar_start(now: datetime) -> datetime | None:
    """Return the latest 15-minute bar start whose close + safety delay has passed."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(INDIA_TZ)
    if local.weekday() >= 5:
        return None
    effective = local - timedelta(seconds=CLOSE_DELAY_SECONDS)
    session_start = datetime.combine(local.date(), SESSION_OPEN, tzinfo=INDIA_TZ)
    session_end = datetime.combine(local.date(), SESSION_CLOSE, tzinfo=INDIA_TZ)
    if effective < session_start + timedelta(minutes=CANDLE_INTERVAL_MINUTES):
        return None
    if effective >= session_end:
        bar_end = session_end
    else:
        elapsed_minutes = int((effective - session_start).total_seconds() // 60)
        completed_bars = min(25, elapsed_minutes // CANDLE_INTERVAL_MINUTES)
        if completed_bars < 1:
            return None
        bar_end = session_start + timedelta(minutes=completed_bars * CANDLE_INTERVAL_MINUTES)
    return bar_end - timedelta(minutes=CANDLE_INTERVAL_MINUTES)


def _was_processed(store: SQLiteEventStore, local_date: str, bar_start: datetime) -> bool:
    target = bar_start.isoformat()
    for event in store.read(f"15m-{local_date}"):
        if event.event_type in {"fifteen_minute_analysis", "fifteen_minute_collection_failed"}:
            if event.payload.get("expected_timestamp") == target:
                return True
    return False


async def run_fifteen_minute_monitor(
    access_token: str,
    database_path: str,
    expires_at: datetime,
) -> None:
    """Collect every completed 15-minute bar while the approved token is valid."""
    if not access_token.strip():
        raise ValueError("access_token is required")
    if expires_at.tzinfo is None or expires_at.utcoffset() is None:
        raise ValueError("expires_at must be timezone-aware")
    store = SQLiteEventStore(Path(database_path))
    instruments = await asyncio.to_thread(resolve_nifty50_instruments)
    session_id = f"15m-session-{datetime.now(INDIA_TZ).date().isoformat()}"
    store.append(
        "fifteen_minute_monitor_started",
        session_id,
        {
            "started_at": datetime.now(timezone.utc).isoformat(),
            "instrument_count": 51,
            "interval_minutes": 15,
            "workers": 8,
        },
    )

    attempts_by_bar: dict[str, int] = {}
    while datetime.now(timezone.utc) < expires_at:
        now = datetime.now(INDIA_TZ)
        expected_start = latest_expected_bar_start(now)
        if expected_start is None:
            await asyncio.sleep(15)
            continue

        local_date = expected_start.date().isoformat()
        expected_key = expected_start.isoformat()
        if _was_processed(store, local_date, expected_start):
            await asyncio.sleep(15)
            continue

        attempts = attempts_by_bar.get(expected_key, 0) + 1
        attempts_by_bar[expected_key] = attempts
        try:
            result = await asyncio.to_thread(
                collect_latest_aligned_15m,
                lambda: UpstoxCandleDataClient(access_token),
                instruments,
                now=datetime.now(timezone.utc),
                expected_timestamp=expected_start,
                max_workers=8,
                max_closed_bar_lag_minutes=20,
            )
            payload = fifteen_minute_payload(result)
            payload["expected_timestamp"] = expected_key
            payload["collected_at"] = datetime.now(timezone.utc).isoformat()
            payload["session_id"] = session_id
            store.append("fifteen_minute_analysis", f"15m-{local_date}", payload)
            LOGGER.info(
                "15-minute NIFTY analysis stored: %s | index=%+.3f%% | breadth=%d/%d",
                expected_key,
                result.analysis.index_change_pct,
                result.analysis.advancing,
                result.analysis.declining,
            )
        except Exception as exc:
            if attempts >= MAX_COLLECTION_ATTEMPTS:
                store.append(
                    "fifteen_minute_collection_failed",
                    f"15m-{local_date}",
                    {
                        "expected_timestamp": expected_key,
                        "failed_at": datetime.now(timezone.utc).isoformat(),
                        "attempts": attempts,
                        "error_type": type(exc).__name__,
                    },
                )
                LOGGER.error(
                    "15-minute aligned collection failed for %s after %s attempts (%s).",
                    expected_key,
                    attempts,
                    type(exc).__name__,
                )
            else:
                LOGGER.warning(
                    "15-minute collection attempt %s/%s failed for %s (%s); retrying.",
                    attempts,
                    MAX_COLLECTION_ATTEMPTS,
                    expected_key,
                    type(exc).__name__,
                )
                await asyncio.sleep(RETRY_DELAY_SECONDS)
                continue

        await asyncio.sleep(15)

