import json
from datetime import datetime, timezone

import pytest

from nifty_ai_intelligence.instruments import InstrumentResolutionError, load_nifty50_symbols
from nifty_ai_intelligence.snapshot import build_market_snapshot
from nifty_ai_intelligence.instruments import InstrumentSet
from nifty_ai_intelligence.upstox import UpstoxMarketDataClient, UpstoxAPIError, _parse_timestamp


class FakeResponse:
    def __init__(self, payload, status_code=200, content=None):
        self._payload = payload
        self.status_code = status_code
        self.content = content if content is not None else json.dumps(payload).encode()
    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}")
    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.last_call = None
    def get(self, *args, **kwargs):
        self.last_call = (args, kwargs)
        return self.response


def test_quote_client_uses_read_only_v3_endpoint_and_bearer_token():
    session = FakeSession(FakeResponse({"status": "success", "data": {"NSE_INDEX|Nifty 50": {}}}))
    client = UpstoxMarketDataClient("test-token", session=session)
    result = client.get_full_market_quotes(["NSE_INDEX|Nifty 50"])
    assert "NSE_INDEX|Nifty 50" in result
    args, kwargs = session.last_call
    assert args[0].startswith("https://api.upstox.com/v3/market-quote/quotes?instrument_key=")
    assert "NSE_INDEX%7CNifty%2050" in args[0]
    assert kwargs["headers"]["Content-Type"] == "application/json"
    assert kwargs["headers"]["Authorization"] == "Bearer test-token"


def test_quote_client_rejects_more_than_500_instruments():
    client = UpstoxMarketDataClient("test-token", session=FakeSession(FakeResponse({})))
    with pytest.raises(ValueError):
        client.get_full_market_quotes([f"NSE_EQ|{i}" for i in range(501)])


def test_quote_client_rejects_missing_token():
    with pytest.raises(ValueError):
        UpstoxMarketDataClient("")


def test_timestamp_parser_supports_epoch_milliseconds():
    assert _parse_timestamp("1794366877000") == datetime.fromtimestamp(1794366877, tz=timezone.utc)


def test_constituent_loader_requires_exactly_50_symbols():
    class CsvResponse:
        content = b"Symbol,Company Name\n" + b"".join(f"S{i},Company {i}\n".encode() for i in range(49))
        def raise_for_status(self): pass
    class CsvSession:
        def get(self, *args, **kwargs): return CsvResponse()
    with pytest.raises(InstrumentResolutionError):
        load_nifty50_symbols(CsvSession(), "https://example.test/nifty.csv")


def test_snapshot_missing_quote_is_marked_incomplete():
    instruments = InstrumentSet(
        "NSE_INDEX|Nifty 50", "NSE_INDEX|India VIX",
        tuple(f"NSE_EQ|TEST{i}" for i in range(50)),
        tuple(f"TEST{i}" for i in range(50)),
    )
    snapshot = build_market_snapshot({}, instruments)
    assert snapshot.required_data_complete is False
    assert len(snapshot.data_quality_notes) == 52



def test_snapshot_matches_v3_exchange_colon_response_keys():
    from datetime import timedelta

    instruments = InstrumentSet(
        "NSE_INDEX|Nifty 50", "NSE_INDEX|India VIX",
        tuple(f"NSE_EQ|TEST{i}" for i in range(50)),
        tuple(f"TEST{i}" for i in range(50)),
    )
    observed = datetime.now(timezone.utc)
    data = {}
    for key in instruments.all_quote_keys:
        response_key = key.replace("|", ":", 1)
        data[response_key] = {
            "instrument_token": key,
            "last_price": 100.0,
            "prev_close_price": 99.0,
            "volume": 1000,
            "timestamp": observed.isoformat(),
        }
    snapshot = build_market_snapshot(data, instruments, created_at=observed + timedelta(seconds=1))
    assert snapshot.required_data_complete is True
    assert snapshot.index_quote.last_price == 100.0
    assert snapshot.india_vix == 100.0
    assert snapshot.data_quality_notes == ()
