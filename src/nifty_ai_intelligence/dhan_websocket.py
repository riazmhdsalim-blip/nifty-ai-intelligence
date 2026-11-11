"""DhanHQ v2 binary market-feed adapter; market-data only, no order endpoints."""
from __future__ import annotations

import asyncio
import logging
import os
import random
import struct
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import AsyncIterator, Mapping

import websockets

from .dhan_instruments import DhanInstrumentSet

LOGGER = logging.getLogger(__name__)
FEED_URL = "wss://api-feed.dhan.co"


class DhanFeedError(RuntimeError):
    """Raised for invalid Dhan feed authentication or packets."""


@dataclass(frozen=True)
class DhanFeedEvent:
    received_at: datetime
    provider_timestamp_ms: int | None
    message_type: str
    feeds: Mapping[str, dict]
    market_info: Mapping[str, object]


def websocket_subscribed_instruments(instruments: DhanInstrumentSet):
    """Return only equity instruments; index symbols use the documented REST OHLC adapter."""
    return tuple(instruments.constituents)


def decode_packet(packet: bytes, *, key_by_exchange_id: Mapping[tuple[int, str], str]) -> dict | None:
    """Decode Dhan's little-endian ticker/quote/full/previous-close packets."""
    if len(packet) < 8:
        raise DhanFeedError("Dhan packet shorter than its 8-byte header")
    code = packet[0]
    declared_length = struct.unpack_from("<H", packet, 1)[0]
    segment_code = packet[3]
    security_id = str(struct.unpack_from("<I", packet, 4)[0])
    key = key_by_exchange_id.get((segment_code, security_id))
    if key is None:
        return None
    if declared_length and declared_length != len(packet):
        raise DhanFeedError("Dhan packet length does not match its header")

    if code == 2:  # Ticker: LTP, last traded epoch seconds
        if len(packet) < 16:
            raise DhanFeedError("Truncated Dhan ticker packet")
        ltp = struct.unpack_from("<f", packet, 8)[0]
        ltt = struct.unpack_from("<I", packet, 12)[0]
        return {"key": key, "ltp": ltp, "ltt": ltt, "kind": "ticker"}

    if code == 6:  # Previous close packet
        if len(packet) < 16:
            raise DhanFeedError("Truncated Dhan previous-close packet")
        previous_close = struct.unpack_from("<f", packet, 8)[0]
        return {"key": key, "previous_close": previous_close, "kind": "previous_close"}

    if code in (4, 8):  # Quote or full packet
        minimum = 50 if code == 4 else 162
        if len(packet) < minimum:
            raise DhanFeedError("Truncated Dhan quote/full packet")
        ltp = struct.unpack_from("<f", packet, 8)[0]
        ltt = struct.unpack_from("<I", packet, 14)[0]
        volume = struct.unpack_from("<I", packet, 22)[0]
        return {
            "key": key, "ltp": ltp, "ltt": ltt, "volume": volume,
            "kind": "full" if code == 8 else "quote",
        }
    if code == 1:  # Index packet: payload layout is not specified in Dhan v2 docs.
        # Keep it opaque. Do not guess LTP/LTT/previous-close offsets from legacy formats.
        return {"key": key, "kind": "index_raw"}
    return None


class DhanV2WebSocket:
    def __init__(self, client_id: str, access_token: str, *, mode: str = "full"):
        if not client_id.strip() or not access_token.strip():
            raise ValueError("DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN are required")
        if mode not in {"ticker", "quote", "full"}:
            raise ValueError("mode must be ticker, quote, or full")
        self.client_id = client_id.strip()
        self.access_token = access_token.strip()
        self.mode = mode

    async def stream(self, instruments: DhanInstrumentSet) -> AsyncIterator[DhanFeedEvent]:
        url = f"{FEED_URL}?version=2&token={self.access_token}&clientId={self.client_id}&authType=2"
        segment_codes = {"IDX_I": 0, "NSE_EQ": 1, "NSE_FNO": 2}
        # Dhan v2 documents response code 1 as an Index Packet but does not
        # document its payload layout. NIFTY and India VIX are therefore
        # obtained through the documented REST OHLC snapshot adapter.
        # Keep this WebSocket subscription on the 50 NSE cash constituents.
        subscribed_instruments = websocket_subscribed_instruments(instruments)
        by_id = {
            (segment_codes[x.exchange_segment], x.security_id): f"{x.exchange_segment}|{x.security_id}"
            for x in subscribed_instruments
        }
        request_code = {"ticker": 15, "quote": 17, "full": 21}[self.mode]
        async with websockets.connect(url, ping_interval=20, ping_timeout=40, open_timeout=20, max_size=4 * 1024 * 1024) as ws:
            all_items = [
                {"ExchangeSegment": x.exchange_segment, "SecurityId": x.security_id}
                for x in subscribed_instruments
            ]
            for offset in range(0, len(all_items), 100):
                batch = all_items[offset:offset + 100]
                await ws.send(__import__("json").dumps({
                    "RequestCode": request_code,
                    "InstrumentCount": len(batch),
                    "InstrumentList": batch,
                }))
            LOGGER.info(
                "Dhan WebSocket connected; subscribed to %s NSE equity instruments in %s mode",
                len(all_items), self.mode,
            )
            cache: dict[str, dict] = {}
            async for raw in ws:
                if not isinstance(raw, bytes):
                    continue
                # A WebSocket message can contain one or more concatenated packets.
                pos = 0
                changed: dict[str, dict] = {}
                while pos < len(raw):
                    if len(raw) - pos < 8:
                        raise DhanFeedError("Trailing partial Dhan packet")
                    size = struct.unpack_from("<H", raw, pos + 1)[0]
                    if size < 8 or pos + size > len(raw):
                        # Some feed packet headers carry payload length rather than total length.
                        size = {2: 16, 6: 16, 4: 50, 8: 162}.get(raw[pos], 0)
                    if not size or pos + size > len(raw):
                        raise DhanFeedError("Cannot determine Dhan packet boundary")
                    decoded = decode_packet(raw[pos:pos + size], key_by_exchange_id=by_id)
                    if decoded:
                        key = decoded.pop("key")
                        state = cache.setdefault(key, {})
                        state.update(decoded)
                        changed[key] = dict(state)
                    pos += size
                feeds = {}
                now = datetime.now(timezone.utc)
                for key, item in changed.items():
                    if item.get("ltp", 0) <= 0 or item.get("ltt", 0) <= 0 or item.get("previous_close", 0) <= 0:
                        continue
                    observed = datetime.fromtimestamp(item["ltt"], tz=timezone.utc)
                    feeds[key] = {
                        "ltpc": {
                            "ltp": item["ltp"],
                            "cp": item["previous_close"],
                            "ltt": int(observed.timestamp() * 1000),
                        },
                        "volume": item.get("volume", 0),
                        "fullFeed": {"marketFF": {"volume": item.get("volume", 0)}},
                    }
                if feeds:
                    yield DhanFeedEvent(now, int(now.timestamp() * 1000), "live_feed", feeds, {})


async def stream_with_reconnect(client: DhanV2WebSocket, instruments: DhanInstrumentSet, *, max_retries: int = 8) -> AsyncIterator[DhanFeedEvent]:
    attempt = 0
    while True:
        connected_at = time.monotonic()
        try:
            async for event in client.stream(instruments):
                yield event
            raise DhanFeedError("Dhan WebSocket closed by server")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if time.monotonic() - connected_at > 60:
                attempt = 0
            attempt += 1
            LOGGER.warning("Dhan market feed disconnected (%s/%s): %s", attempt, max_retries, type(exc).__name__)
            if attempt > max_retries:
                raise DhanFeedError("Maximum Dhan reconnect attempts exceeded") from exc
            await asyncio.sleep(min(30, 2 ** (attempt - 1)) * random.uniform(0.8, 1.2))


async def run_feed_from_environment(instruments: DhanInstrumentSet) -> None:
    client = DhanV2WebSocket(
        os.getenv("DHAN_CLIENT_ID", ""),
        os.getenv("DHAN_ACCESS_TOKEN", ""),
        mode=os.getenv("DHAN_FEED_MODE", "full"),
    )
    async for event in stream_with_reconnect(client, instruments):
        print(f"{event.received_at.isoformat()} | Dhan updates={len(event.feeds)}")
