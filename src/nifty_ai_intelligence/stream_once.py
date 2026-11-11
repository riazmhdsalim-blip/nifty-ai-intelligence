"""Resolve instruments and print a live Upstox V3 feed health summary."""
from __future__ import annotations

import asyncio
import os

from .instruments import resolve_nifty50_instruments
from .websocket_feed import UpstoxV3WebSocket, stream_with_reconnect


async def main() -> None:
    instruments = await asyncio.to_thread(resolve_nifty50_instruments)
    token = os.getenv("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        raise SystemExit("Set UPSTOX_ACCESS_TOKEN locally; do not share it.")
    client = UpstoxV3WebSocket(token, mode=os.getenv("UPSTOX_FEED_MODE", "full"))
    async for event in stream_with_reconnect(client, instruments.all_quote_keys):
        print(
            f"{event.received_at.isoformat()} | {event.message_type} | "
            f"updates={len(event.feeds)} | provider_ts={event.provider_timestamp_ms}"
        )


if __name__ == "__main__":
    asyncio.run(main())
