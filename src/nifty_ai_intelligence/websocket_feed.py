"""Authenticated Upstox Market Data Feed V3 WebSocket stream.

Read-only: this module only authorizes and subscribes to market data.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Mapping
from uuid import uuid4

import requests
import websockets
from google.protobuf.json_format import MessageToDict

from .instruments import InstrumentSet
from .proto import MarketDataFeedV3_pb2 as market_pb

LOGGER = logging.getLogger(__name__)
AUTHORIZE_URL = "https://api.upstox.com/v3/feed/market-data-feed/authorize"


class UpstoxWebSocketError(RuntimeError):
    """Raised when the feed cannot be authorized or decoded safely."""


@dataclass(frozen=True)
class FeedEvent:
    received_at: datetime
    provider_timestamp_ms: int | None
    message_type: str
    feeds: Mapping[str, Any]
    market_info: Mapping[str, Any]


class UpstoxV3WebSocket:
    def __init__(
        self,
        access_token: str,
        *,
        authorize_url: str = AUTHORIZE_URL,
        session: requests.Session | None = None,
        mode: str = "full",
        ping_interval: int = 20,
        ping_timeout: int = 20,
        open_timeout: int = 20,
    ):
        if not access_token or not access_token.strip():
            raise ValueError("UPSTOX_ACCESS_TOKEN is required")
        if mode not in {"ltpc", "full"}:
            raise ValueError("mode must be 'ltpc' or 'full'")
        self._token = access_token.strip()
        self._authorize_url = authorize_url
        self._session = session or requests.Session()
        self._mode = mode
        self._ping_interval = ping_interval
        self._ping_timeout = ping_timeout
        self._open_timeout = open_timeout

    def authorize(self) -> str:
        """Obtain a short-lived authorized WebSocket redirect URI."""
        response = self._session.get(
            self._authorize_url,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self._token}",
            },
            timeout=self._open_timeout,
        )
        if response.status_code in (401, 403):
            raise UpstoxWebSocketError("Upstox rejected the token or feed permissions")
        try:
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise UpstoxWebSocketError(f"Feed authorization failed: {exc}") from exc
        uri = payload.get("data", {}).get("authorized_redirect_uri") if isinstance(payload, dict) else None
        if not isinstance(uri, str) or not uri.startswith("wss://"):
            raise UpstoxWebSocketError("Authorization response did not contain a valid wss:// redirect URI")
        return uri

    @staticmethod
    def decode_message(message: bytes) -> FeedEvent:
        if not isinstance(message, (bytes, bytearray)):
            raise UpstoxWebSocketError("Expected a binary Protobuf market-data message")
        decoded = market_pb.FeedResponse()
        try:
            decoded.ParseFromString(bytes(message))
        except Exception as exc:
            raise UpstoxWebSocketError(f"Could not decode Protobuf feed message: {exc}") from exc
        payload = MessageToDict(decoded, preserving_proto_field_name=True)
        type_names = {0: "initial_feed", 1: "live_feed", 2: "market_info"}
        # Proto3 scalar enum defaults to zero; initial_feed is a valid first message.
        message_type = type_names.get(int(decoded.type), "unknown")
        return FeedEvent(
            received_at=datetime.now(timezone.utc),
            provider_timestamp_ms=int(decoded.currentTs) if decoded.currentTs else None,
            message_type=message_type,
            feeds=payload.get("feeds", {}),
            market_info=payload.get("marketInfo", {}),
        )

    async def stream(
        self,
        instrument_keys: tuple[str, ...] | list[str],
    ) -> AsyncIterator[FeedEvent]:
        keys = tuple(dict.fromkeys(k.strip() for k in instrument_keys if k and k.strip()))
        if not keys:
            raise ValueError("At least one instrument key is required")
        if len(keys) > 1500:
            raise ValueError("Upstox combined Full subscription limit is 1500 instrument keys")

        redirect_uri = await asyncio.to_thread(self.authorize)
        # websockets 12/13 follows the HTTP 302 redirect returned by Upstox.
        async with websockets.connect(
            redirect_uri,
            open_timeout=self._open_timeout,
            ping_interval=self._ping_interval,
            ping_timeout=self._ping_timeout,
            close_timeout=10,
            max_size=8 * 1024 * 1024,
        ) as websocket:
            request = {
                "guid": str(uuid4()),
                "method": "sub",
                "data": {"mode": self._mode, "instrumentKeys": list(keys)},
            }
            # Upstox requires the subscription request to be sent as bytes.
            await websocket.send(json.dumps(request).encode("utf-8"))
            async for message in websocket:
                yield self.decode_message(message)


async def stream_with_reconnect(
    client: UpstoxV3WebSocket,
    instrument_keys: tuple[str, ...] | list[str],
    *,
    max_retries: int = 8,
    base_delay_seconds: float = 1.0,
    max_delay_seconds: float = 30.0,
    stable_connection_seconds: float = 60.0,
) -> AsyncIterator[FeedEvent]:
    """Reconnect with bounded backoff; only a stable connection resets the retry budget."""
    if max_retries < 0 or base_delay_seconds < 0 or max_delay_seconds < 0:
        raise ValueError("retry count and backoff durations cannot be negative")
    if stable_connection_seconds <= 0:
        raise ValueError("stable_connection_seconds must be positive")
    attempt = 0
    while True:
        connected_at = time.monotonic()
        try:
            async for event in client.stream(instrument_keys):
                yield event
            # A clean close is also a disconnect; reconnect unless explicitly cancelled.
            raise UpstoxWebSocketError("WebSocket closed by server")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if time.monotonic() - connected_at >= stable_connection_seconds:
                attempt = 0
            attempt += 1
            LOGGER.warning("Upstox feed disconnected (attempt %s/%s): %s", attempt, max_retries, exc)
            if attempt > max_retries:
                raise UpstoxWebSocketError("Maximum WebSocket reconnect attempts exceeded") from exc
            delay = min(max_delay_seconds, base_delay_seconds * (2 ** (attempt - 1)))
            await asyncio.sleep(delay * random.uniform(0.8, 1.2))


async def run_feed_from_environment(instruments: InstrumentSet) -> None:
    token = os.getenv("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        raise SystemExit("Set UPSTOX_ACCESS_TOKEN locally. Never paste it into chat or GitHub.")
    client = UpstoxV3WebSocket(token, mode=os.getenv("UPSTOX_FEED_MODE", "full"))
    async for event in stream_with_reconnect(client, instruments.all_quote_keys):
        print(json.dumps({
            "received_at": event.received_at.isoformat(),
            "provider_timestamp_ms": event.provider_timestamp_ms,
            "message_type": event.message_type,
            "instrument_updates": len(event.feeds),
            "market_info": event.market_info,
        }, indent=2))
