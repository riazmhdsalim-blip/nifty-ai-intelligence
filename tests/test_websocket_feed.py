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
