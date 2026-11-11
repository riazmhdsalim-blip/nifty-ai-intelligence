from datetime import datetime, timezone

import pytest
from google.protobuf.json_format import MessageToDict

from nifty_ai_intelligence.proto import MarketDataFeedV3_pb2 as pb
from nifty_ai_intelligence.websocket_feed import UpstoxV3WebSocket, UpstoxWebSocketError


def test_decoder_reads_binary_live_feed():
    message = pb.FeedResponse()
    message.type = pb.live_feed
    message.currentTs = 1794366877000
    message.feeds["NSE_INDEX|Nifty 50"].ltpc.ltp = 24123.5
    message.feeds["NSE_INDEX|Nifty 50"].ltpc.cp = 24000.0
    event = UpstoxV3WebSocket.decode_message(message.SerializeToString())
    assert event.message_type == "live_feed"
    assert event.provider_timestamp_ms == 1794366877000
    assert "NSE_INDEX|Nifty 50" in event.feeds
    assert event.feeds["NSE_INDEX|Nifty 50"]["ltpc"]["ltp"] == 24123.5


def test_decoder_rejects_text_messages():
    with pytest.raises(UpstoxWebSocketError):
        UpstoxV3WebSocket.decode_message("not binary")


def test_websocket_requires_access_token():
    with pytest.raises(ValueError):
        UpstoxV3WebSocket("")


def test_websocket_rejects_unsupported_mode():
    with pytest.raises(ValueError):
        UpstoxV3WebSocket("token", mode="full_d30")


def test_websocket_authorization_requires_secure_redirect():
    class Response:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"data": {"authorized_redirect_uri": "http://not-secure.example"}}
    class Session:
        def get(self, *args, **kwargs): return Response()
    client = UpstoxV3WebSocket("token", session=Session())
    with pytest.raises(UpstoxWebSocketError):
        client.authorize()


def test_reconnect_budget_is_not_reset_by_single_feed_messages():
    import asyncio
    from datetime import datetime, timezone
    from nifty_ai_intelligence.websocket_feed import FeedEvent, stream_with_reconnect

    class FlappingClient:
        async def stream(self, instrument_keys):
            yield FeedEvent(datetime.now(timezone.utc), None, "live_feed", {}, {})
            raise ConnectionError("connection flapped")

    async def run():
        received = 0
        try:
            async for _ in stream_with_reconnect(
                FlappingClient(), ["NSE_INDEX|Nifty 50"],
                max_retries=1, base_delay_seconds=0, max_delay_seconds=0,
                stable_connection_seconds=60,
            ):
                received += 1
        except UpstoxWebSocketError as exc:
            assert "Maximum WebSocket reconnect" in str(exc)
        else:
            raise AssertionError("retry budget should stop repeated unstable connections")
        assert received == 2

    asyncio.run(run())
