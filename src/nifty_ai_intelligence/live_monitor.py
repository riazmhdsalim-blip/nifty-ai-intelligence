"""Long-running read-only live market monitor with durable snapshot journaling."""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .event_store import SQLiteEventStore
from .decision_pipeline import decision_to_payload, evaluate_snapshot, report_to_payload
from .instruments import resolve_nifty50_instruments
from .live_snapshot import LiveFeedSnapshotBuilder
from .models import MarketSnapshot
from .validation import validate_snapshot
from .websocket_feed import UpstoxV3WebSocket, stream_with_reconnect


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
    print("Read-only NIFTY 50 live monitor started. No orders can be placed by this process.")
    async for event in stream_with_reconnect(client, instruments.all_quote_keys):
        builder.ingest(event)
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
        snapshot = builder.build()
        errors = validate_snapshot(snapshot)
        if errors:
            print(
                f"{datetime.now().astimezone().isoformat()} | DATA_NOT_READY | "
                f"updated={len(event.feeds)} | issues={len(errors)}"
            )
            continue

        store.append("market_snapshot", session_id, _snapshot_payload(snapshot))
        analysis = evaluate_snapshot(snapshot)
        store.append("bull_agent_report", session_id, report_to_payload(analysis.bull_report))
        store.append("bear_agent_report", session_id, report_to_payload(analysis.bear_report))
        store.append("judge_decision", session_id, decision_to_payload(analysis.judge_decision))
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


def main() -> int:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("Live monitor stopped by user.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
