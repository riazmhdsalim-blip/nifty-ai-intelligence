"""Long-running read-only live market monitor with durable snapshot journaling."""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from uuid import uuid4

from .event_store import SQLiteEventStore
from .agents import AgentConfig
from .fifteen_minute_collector import fifteen_minute_analysis_from_payload
from .decision_pipeline import decision_to_payload, evaluate_snapshot, report_to_payload
from .instruments import resolve_nifty50_instruments
from .live_snapshot import LiveFeedSnapshotBuilder
from .models import MarketSnapshot
from .options import UpstoxOptionsClient
from .paper_trading import PaperSettings, PaperTradingEngine
from .validation import validate_snapshot
from .websocket_feed import UpstoxV3WebSocket, stream_with_reconnect

INDIA_TZ = ZoneInfo("Asia/Kolkata")
FEED_JOURNAL_INTERVAL_SECONDS = 60
JUDGE_EVALUATION_INTERVAL_SECONDS = 30


def _snapshot_payload(snapshot: MarketSnapshot) -> dict:
    def quote_payload(quote):
        return {
            "instrument_key": quote.instrument_key,
            "last_price": quote.last_price,
            "previous_close": quote.previous_close,
            "volume": quote.volume,
            "observed_at": quote.observed_at.isoformat(),
        }

    return {
        "snapshot_id": snapshot.snapshot_id,
        "created_at": snapshot.created_at.isoformat(),
        "market": snapshot.market,
        "index_quote": quote_payload(snapshot.index_quote),
        "india_vix": snapshot.india_vix,
        "constituent_quotes": [quote_payload(q) for q in snapshot.constituent_quotes],
        "required_data_complete": snapshot.required_data_complete,
        "data_quality_notes": list(snapshot.data_quality_notes),
    }


async def _paper_position_supervisor(engine: PaperTradingEngine) -> None:
    """Monitor existing paper positions independently of live constituent snapshot health."""
    while True:
        try:
            outcomes = await asyncio.to_thread(
                engine.manage_open_positions,
                now=datetime.now(timezone.utc),
            )
            for outcome in outcomes:
                if outcome.action in {"closed", "monitor_error"}:
                    print(
                        f"{datetime.now(INDIA_TZ).isoformat()} | PAPER POSITION | "
                        f"{outcome.action.upper()} | {outcome.reason} | "
                        f"position={outcome.position_id or '-'} | "
                        f"pnl={outcome.pnl if outcome.pnl is not None else '-'}"
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(
                f"{datetime.now(INDIA_TZ).isoformat()} | PAPER POSITION MONITOR ERROR | "
                f"{type(exc).__name__}"
            )
        await asyncio.sleep(engine.settings.management_interval_seconds)


async def run(*, access_token: str | None = None, database_path: str | None = None) -> None:
    token = (access_token or os.getenv("UPSTOX_ACCESS_TOKEN", "")).strip()
    if not token:
        raise SystemExit(
            "Set UPSTOX_ACCESS_TOKEN in your local environment. Never paste it into chat or GitHub."
        )

    instruments = await asyncio.to_thread(resolve_nifty50_instruments)
    builder = LiveFeedSnapshotBuilder(instruments)
    journal_path = database_path or os.getenv("NIFTY_EVENT_DB", ".data/agent_events.sqlite3")
    store = SQLiteEventStore(Path(journal_path))
    paper_settings = PaperSettings.from_environment()
    paper_engine = PaperTradingEngine(
        store,
        UpstoxOptionsClient(token) if paper_settings.enabled else None,
        settings=paper_settings,
    )
    last_feed_journal_at: datetime | None = None
    last_judge_evaluation_at: datetime | None = None
    session_id = str(uuid4())
    store.append(
        "monitor_started",
        session_id,
        {"started_at": datetime.now(timezone.utc).isoformat(), "instrument_count": len(instruments.all_quote_keys)},
    )

    client = UpstoxV3WebSocket(
        token,
        mode=os.getenv("UPSTOX_FEED_MODE", "full"),
    )
    print("NIFTY 50 live monitor started. Broker order submission is disabled; paper trading uses simulated fills only.")
    paper_manager_task = (
        asyncio.create_task(_paper_position_supervisor(paper_engine))
        if paper_settings.enabled else None
    )
    try:
        async for event in stream_with_reconnect(client, instruments.all_quote_keys):
            builder.ingest(event)
            if (
                last_feed_journal_at is None
                or (event.received_at - last_feed_journal_at).total_seconds() >= FEED_JOURNAL_INTERVAL_SECONDS
            ):
                store.append(
                    "market_feed_message",
                    session_id,
                    {
                        "message_type": event.message_type,
                        "provider_timestamp_ms": event.provider_timestamp_ms,
                        "instrument_updates": len(event.feeds),
                        "received_at": event.received_at.isoformat(),
                    },
                )
                last_feed_journal_at = event.received_at

            if (
                last_judge_evaluation_at is not None
                and (event.received_at - last_judge_evaluation_at).total_seconds() < JUDGE_EVALUATION_INTERVAL_SECONDS
            ):
                continue
            last_judge_evaluation_at = event.received_at
            snapshot = builder.build(now=event.received_at)
            errors = validate_snapshot(snapshot)
            if errors:
                print(
                    f"{datetime.now().astimezone().isoformat()} | DATA_NOT_READY | "
                    f"updated={len(event.feeds)} | issues={len(errors)}"
                )
                continue

            store.append("market_snapshot", session_id, _snapshot_payload(snapshot))
            local_date = datetime.now(INDIA_TZ).date().isoformat()
            candle_events = store.read(f"15m-{local_date}")
            aligned_15m = None
            for candle_event in reversed(candle_events):
                if candle_event.event_type == "fifteen_minute_analysis":
                    try:
                        aligned_15m = fifteen_minute_analysis_from_payload(candle_event.payload)
                    except (KeyError, TypeError, ValueError):
                        aligned_15m = None
                    break
            analysis = evaluate_snapshot(
                snapshot,
                config=AgentConfig(require_15m_confirmation=True),
                fifteen_minute_analysis=aligned_15m,
            )
            store.append("bull_agent_report", session_id, report_to_payload(analysis.bull_report))
            store.append("bear_agent_report", session_id, report_to_payload(analysis.bear_report))
            store.append("judge_decision", session_id, decision_to_payload(analysis.judge_decision))
            paper_outcomes = await asyncio.to_thread(
                paper_engine.process_snapshot,
                snapshot,
                analysis.judge_decision,
                now=datetime.now(timezone.utc),
            )
            for outcome in paper_outcomes:
                if outcome.action in {"opened", "closed", "rejected", "error", "monitor_error"}:
                    print(
                        f"{datetime.now(INDIA_TZ).isoformat()} | PAPER | "
                        f"{outcome.action.upper()} | {outcome.reason} | "
                        f"position={outcome.position_id or '-'} | "
                        f"pnl={outcome.pnl if outcome.pnl is not None else '-'}"
                    )
            print(
                f"{datetime.now().astimezone().isoformat()} | JUDGE | "
                f"{analysis.judge_decision.verdict.value} | "
                f"rule_strength={analysis.judge_decision.confidence} | "
                f"reason={analysis.judge_decision.reason}"
            )
            print(
                f"{datetime.now().astimezone().isoformat()} | SNAPSHOT_READY | "
                f"id={snapshot.snapshot_id} | NIFTY={snapshot.index_quote.last_price:.2f} | "
                f"VIX={snapshot.india_vix:.2f} | constituents={len(snapshot.constituent_quotes)}"
            )

    finally:
        if paper_manager_task is not None:
            paper_manager_task.cancel()
            await asyncio.gather(paper_manager_task, return_exceptions=True)


def main() -> int:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("Live monitor stopped by user.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
