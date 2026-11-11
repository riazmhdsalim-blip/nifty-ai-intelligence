"""Lightweight helpers shared by provider-specific market monitors."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .models import MarketSnapshot

INDIA_TZ = ZoneInfo("Asia/Kolkata")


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


async def _paper_position_supervisor(engine) -> None:
    """Monitor paper positions independently of live constituent snapshot health."""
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
