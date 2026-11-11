"""Dhan-backed paper-only live monitor; preserves the shared snapshot and Judge pipeline."""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from .agents import AgentConfig
from .dhan_candles import DhanCandleDataClient
from .dhan_instruments import resolve_nifty50_instruments
from .dhan_market_quotes import DhanIndexQuoteClient
from .dhan_options import DhanOptionsClient
from .dhan_websocket import DhanV2WebSocket, stream_with_reconnect
from .decision_pipeline import decision_to_payload, evaluate_snapshot, report_to_payload
from .event_store import SQLiteEventStore
from .fifteen_minute_collector import (
    collect_latest_aligned_15m,
    fifteen_minute_payload,
)
from .monitor_helpers import _paper_position_supervisor, _snapshot_payload
from .live_snapshot import LiveFeedSnapshotBuilder
from .paper_trading import PaperSettings, PaperTradingEngine
from .validation import validate_snapshot

INDIA_TZ = ZoneInfo("Asia/Kolkata")
JUDGE_INTERVAL_SECONDS = 30
CANDLE_RETRY_SECONDS = 60
INDEX_QUOTE_REFRESH_SECONDS = 1.2


def should_refresh_index_quotes(
    now: datetime,
    last_attempt_at: datetime | None,
    *,
    refresh_seconds: float = INDEX_QUOTE_REFRESH_SECONDS,
) -> bool:
    """Throttle Dhan REST index snapshots to its documented one-request/second limit."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("index quote timestamps must be timezone-aware")
    if refresh_seconds < 1.0:
        raise ValueError("index quote refresh interval must be at least one second")
    if last_attempt_at is None:
        return True
    if last_attempt_at.tzinfo is None or last_attempt_at.utcoffset() is None:
        raise ValueError("last_attempt_at must be timezone-aware")
    return (now - last_attempt_at).total_seconds() >= refresh_seconds


def should_refresh_15m(
    boundary: datetime,
    last_boundary: datetime | None,
    last_attempt_at: datetime | None,
    now: datetime,
    *,
    retry_seconds: int = CANDLE_RETRY_SECONDS,
) -> bool:
    """Refresh once per new 15m boundary, with bounded retries after transient failures."""
    values = (boundary, now)
    if any(value.tzinfo is None or value.utcoffset() is None for value in values):
        raise ValueError("15-minute refresh timestamps must be timezone-aware")
    if retry_seconds < 1:
        raise ValueError("retry_seconds must be positive")
    if boundary != last_boundary:
        return True
    if last_attempt_at is None:
        return True
    if last_attempt_at.tzinfo is None or last_attempt_at.utcoffset() is None:
        raise ValueError("last_attempt_at must be timezone-aware")
    return (now - last_attempt_at).total_seconds() >= retry_seconds


async def run(*, client_id: str | None = None, access_token: str | None = None,
              database_path: str | None = None) -> None:
    """Run Dhan market data through the existing immutable snapshot and Judge pipeline."""
    dhan_client_id = (client_id or os.getenv("DHAN_CLIENT_ID", "")).strip()
    token = (access_token or os.getenv("DHAN_ACCESS_TOKEN", "")).strip()
    if not dhan_client_id or not token:
        raise SystemExit("Set DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN securely in the runtime environment.")
    instruments = await asyncio.to_thread(resolve_nifty50_instruments)
    if len(instruments.constituent_keys) != 50 or len(set(instruments.constituent_keys)) != 50:
        raise RuntimeError("Dhan resolver did not produce exactly 50 unique NIFTY constituents")
    if len(instruments.all_quote_keys) != 52 or len(set(instruments.all_quote_keys)) != 52:
        raise RuntimeError("Dhan resolver did not produce 52 unique NIFTY/VIX/constituent instruments")

    builder = LiveFeedSnapshotBuilder(instruments)  # shared schema; no provider-specific decision logic
    journal_path = database_path or os.getenv("NIFTY_EVENT_DB", ".data/agent_events.sqlite3")
    store = SQLiteEventStore(Path(journal_path))
    settings = PaperSettings.from_environment()
    options_client = DhanOptionsClient(dhan_client_id, token) if settings.enabled else None
    paper_engine = PaperTradingEngine(store, options_client, settings=settings)
    session_id = str(uuid4())
    store.append("monitor_started", session_id, {
        "provider": "dhan",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "instrument_count": len(instruments.all_quote_keys),
        "paper_trading_enabled": settings.enabled,
        "broker_order_submission": False,
    })
    feed = DhanV2WebSocket(dhan_client_id, token, mode=os.getenv("DHAN_FEED_MODE", "full"))
    index_quote_client = DhanIndexQuoteClient(dhan_client_id, token)
    # Probe the authenticated index-quote REST endpoint before waiting for
    # WebSocket ticks. This is important for post-market smoke tests, when the
    # equity feed may be quiet. Its receipt-time quote stamps are diagnostic
    # only; the full 52-instrument freshness gate still controls snapshots.
    last_index_quote_attempt_at: datetime | None = datetime.now(timezone.utc)
    try:
        startup_index_quotes = await asyncio.to_thread(
            index_quote_client.get_index_quotes, instruments
        )
        builder.ingest_quotes(startup_index_quotes)
        print(
            f"{datetime.now(INDIA_TZ).isoformat()} | "
            f"DHAN_INDEX_QUOTES_STARTUP_OK | instruments={len(startup_index_quotes)}"
        )
    except Exception as exc:
        # Keep running for independent WebSocket connection diagnostics. Missing
        # index quotes keep every market snapshot incomplete and fail closed.
        print(
            f"{datetime.now(INDIA_TZ).isoformat()} | "
            f"DHAN_INDEX_QUOTES_STARTUP_FAILED | {type(exc).__name__}"
        )
    last_judge_at: datetime | None = None
    last_candle_timestamp: datetime | None = None
    last_candle_check_boundary: datetime | None = None
    last_candle_attempt_at: datetime | None = None
    print("Dhan live monitor started. Existing Bull/Bear/Judge rules retained. Broker order submission is disabled.")

    supervisor = asyncio.create_task(_paper_position_supervisor(paper_engine)) if settings.enabled else None
    try:
        async for event in stream_with_reconnect(feed, instruments):
            builder.ingest(event)
            if should_refresh_index_quotes(
                datetime.now(timezone.utc), last_index_quote_attempt_at
            ):
                last_index_quote_attempt_at = datetime.now(timezone.utc)
                try:
                    index_quotes = await asyncio.to_thread(
                        index_quote_client.get_index_quotes, instruments
                    )
                    builder.ingest_quotes(index_quotes)
                    print(
                        f"{datetime.now(INDIA_TZ).isoformat()} | "
                        f"DHAN_INDEX_QUOTES_READY | instruments={len(index_quotes)}"
                    )
                except Exception as exc:
                    # NIFTY and India VIX remain missing/stale; snapshot validation fails closed.
                    print(
                        f"{datetime.now(INDIA_TZ).isoformat()} | "
                        f"DHAN_INDEX_QUOTES_NOT_READY | {type(exc).__name__}"
                    )
            snapshot_now = datetime.now(timezone.utc)
            if last_judge_at and (
                snapshot_now - last_judge_at
            ).total_seconds() < JUDGE_INTERVAL_SECONDS:
                continue
            last_judge_at = snapshot_now
            snapshot = builder.build(now=snapshot_now)
            errors = validate_snapshot(snapshot, now=snapshot_now)
            if errors:
                print(f"{datetime.now(INDIA_TZ).isoformat()} | DHAN_DATA_NOT_READY | issues={len(errors)}")
                continue

            store.append("market_snapshot", session_id, _snapshot_payload(snapshot))
            local_now = datetime.now(INDIA_TZ)
            # Refresh aligned 15m data only after a new 15-minute boundary has closed.
            minute = local_now.minute
            boundary = local_now.replace(minute=(minute // 15) * 15, second=0, microsecond=0)
            check_boundary = boundary.replace(tzinfo=INDIA_TZ)
            if should_refresh_15m(
                check_boundary, last_candle_check_boundary, last_candle_attempt_at, local_now
            ):
                last_candle_check_boundary = check_boundary
                last_candle_attempt_at = local_now
                try:
                    bar = await asyncio.to_thread(
                        collect_latest_aligned_15m,
                        lambda: DhanCandleDataClient(dhan_client_id, token),
                        instruments,
                        now=local_now,
                        expected_timestamp=None,
                        max_workers=5,
                    )
                    if bar.candle_timestamp != last_candle_timestamp:
                        store.append(
                            "fifteen_minute_analysis",
                            f"15m-{local_now.date().isoformat()}",
                            fifteen_minute_payload(bar),
                        )
                        last_candle_timestamp = bar.candle_timestamp
                        print(f"{datetime.now(INDIA_TZ).isoformat()} | DHAN_15M_ALIGNED | instruments={bar.instrument_count} | candle={bar.candle_timestamp.isoformat()}")
                except Exception as exc:
                    # Do not pass stale/missing 15m data to the Judge.
                    print(f"{datetime.now(INDIA_TZ).isoformat()} | DHAN_15M_NOT_READY | {type(exc).__name__}")

            aligned = None
            if last_candle_timestamp is not None:
                from .fifteen_minute_collector import fifteen_minute_analysis_from_payload
                events = store.read(f"15m-{local_now.date().isoformat()}")
                for item in reversed(events):
                    if item.event_type == "fifteen_minute_analysis":
                        try:
                            aligned = fifteen_minute_analysis_from_payload(item.payload)
                        except (KeyError, TypeError, ValueError):
                            aligned = None
                        break
            analysis = evaluate_snapshot(
                snapshot,
                config=AgentConfig(require_15m_confirmation=True),
                fifteen_minute_analysis=aligned,
            )
            store.append("bull_agent_report", session_id, report_to_payload(analysis.bull_report))
            store.append("bear_agent_report", session_id, report_to_payload(analysis.bear_report))
            store.append("judge_decision", session_id, decision_to_payload(analysis.judge_decision))
            outcomes = await asyncio.to_thread(
                paper_engine.process_snapshot, snapshot, analysis.judge_decision,
                now=datetime.now(timezone.utc),
            )
            for outcome in outcomes:
                if outcome.action in {"opened", "closed", "rejected", "error", "monitor_error"}:
                    print(f"{datetime.now(INDIA_TZ).isoformat()} | PAPER | {outcome.action.upper()} | {outcome.reason}")
            print(f"{datetime.now(INDIA_TZ).isoformat()} | DHAN_JUDGE | {analysis.judge_decision.verdict.value} | {analysis.judge_decision.reason}")
    finally:
        if supervisor is not None:
            supervisor.cancel()
            await asyncio.gather(supervisor, return_exceptions=True)


def main() -> int:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("Dhan paper monitor stopped by user.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
