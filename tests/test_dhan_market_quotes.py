from datetime import datetime, timezone

import pytest

from nifty_ai_intelligence.dhan_instruments import DhanInstrument, DhanInstrumentSet
from nifty_ai_intelligence.dhan_market_quotes import (
    DHAN_OHLC_URL,
    DhanIndexQuoteClient,
    DhanMarketQuoteError,
)

NOW = datetime(2026, 11, 11, 10, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.response


def instruments():
    return DhanInstrumentSet(
        DhanInstrument("IDX_I", "13", "NIFTY 50", "INDEX"),
        DhanInstrument("IDX_I", "21", "INDIA VIX", "INDEX"),
        tuple(
            DhanInstrument("NSE_EQ", str(1000 + i), f"STOCK{i:02d}", "EQUITY")
            for i in range(50)
        ),
    )


def success_payload():
    return {
        "status": "success",
        "data": {
            "IDX_I": {
                "13": {
                    "last_price": 25010.5,
                    "ohlc": {"open": 24950, "high": 25020, "low": 24930, "close": 24900},
                },
                "21": {
                    "last_price": 14.75,
                    "ohlc": {"open": 14.2, "high": 15, "low": 14, "close": 14.5},
                },
            }
        },
    }


def test_index_quotes_use_documented_ohlc_endpoint_and_normalize_both_indices():
    session = FakeSession(FakeResponse(success_payload()))
    client = DhanIndexQuoteClient("client", "token", session=session)

    quotes = client.get_index_quotes(instruments(), observed_at=NOW)

    assert set(quotes) == {"IDX_I|13", "IDX_I|21"}
    assert quotes["IDX_I|13"].last_price == pytest.approx(25010.5)
    assert quotes["IDX_I|13"].previous_close == pytest.approx(24900)
    assert quotes["IDX_I|21"].last_price == pytest.approx(14.75)
    assert quotes["IDX_I|21"].previous_close == pytest.approx(14.5)
    assert quotes["IDX_I|13"].observed_at == NOW
    assert quotes["IDX_I|13"].volume is None

    args, kwargs = session.calls[0]
    assert args[0] == DHAN_OHLC_URL
    assert kwargs["json"] == {"IDX_I": [13, 21]}
    assert kwargs["headers"]["client-id"] == "client"
    assert kwargs["headers"]["access-token"] == "token"


def test_index_quotes_fail_closed_when_one_index_is_missing():
    payload = success_payload()
    del payload["data"]["IDX_I"]["21"]
    client = DhanIndexQuoteClient(
        "client", "token", session=FakeSession(FakeResponse(payload))
    )

    with pytest.raises(DhanMarketQuoteError, match="missing Security ID 21"):
        client.get_index_quotes(instruments(), observed_at=NOW)


@pytest.mark.parametrize(
    "row",
    [
        {"last_price": 0, "ohlc": {"close": 100}},
        {"last_price": 100, "ohlc": {"close": 0}},
        {"last_price": "bad", "ohlc": {"close": 100}},
        {"last_price": 100, "ohlc": {}},
    ],
)
def test_index_quotes_reject_invalid_prices_or_missing_close(row):
    payload = success_payload()
    payload["data"]["IDX_I"]["13"] = row
    client = DhanIndexQuoteClient(
        "client", "token", session=FakeSession(FakeResponse(payload))
    )

    with pytest.raises(DhanMarketQuoteError):
        client.get_index_quotes(instruments(), observed_at=NOW)


def test_index_quotes_reject_failed_data_api_entitlement():
    client = DhanIndexQuoteClient(
        "client", "token", session=FakeSession(FakeResponse({}, status_code=403))
    )

    with pytest.raises(DhanMarketQuoteError, match="Data API entitlement"):
        client.get_index_quotes(instruments(), observed_at=NOW)


def test_index_quotes_require_timezone_aware_observation_time():
    client = DhanIndexQuoteClient(
        "client", "token", session=FakeSession(FakeResponse(success_payload()))
    )

    with pytest.raises(ValueError, match="timezone-aware"):
        client.get_index_quotes(instruments(), observed_at=datetime(2026, 11, 11, 10, 0))
