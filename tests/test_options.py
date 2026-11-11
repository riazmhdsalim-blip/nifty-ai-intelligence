from datetime import datetime, timezone

from nifty_ai_intelligence.options import UpstoxOptionsClient


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, *payloads):
        self.payloads = list(payloads)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse(self.payloads.pop(0))


def market_data(bid=99.95, ask=100.0):
    return {
        "ltp": 100.0,
        "volume": 5000,
        "oi": 25000,
        "close_price": 98.0,
        "bid_price": bid,
        "bid_qty": 500,
        "ask_price": ask,
        "ask_qty": 500,
        "prev_oi": 20000,
    }


def test_contract_client_extracts_lot_size_and_expiry():
    session = FakeSession({
        "status": "success",
        "data": [{
            "instrument_key": "NSE_FO|12345",
            "trading_symbol": "NIFTY 24000 CE 26 NOV 26",
            "expiry": "2026-11-26",
            "strike_price": 24000,
            "instrument_type": "CE",
            "lot_size": 25,
            "tick_size": 5,
            "freeze_quantity": 1800,
        }],
    })
    client = UpstoxOptionsClient("not-a-real-token", session=session)
    contracts = client.get_option_contracts(expiry_selector="current_week")
    assert contracts[0].instrument_key == "NSE_FO|12345"
    assert contracts[0].lot_size == 25
    assert contracts[0].tick_size == 0.05  # raw Upstox value 5 paise -> ₹0.05
    assert contracts[0].expiry == "2026-11-26"
    assert session.calls[0][1]["params"]["expiry_date"] == "current_week"


def test_option_chain_accepts_negative_put_delta_and_maps_live_depth():
    session = FakeSession({
        "status": "success",
        "data": [{
            "expiry": "2026-11-26",
            "strike_price": 24000,
            "underlying_spot_price": 24010,
            "call_options": {
                "instrument_key": "NSE_FO|12345",
                "market_data": market_data(),
                "option_greeks": {"delta": 0.65, "gamma": 0.001, "theta": -12, "vega": 5, "iv": 15},
            },
            "put_options": {
                "instrument_key": "NSE_FO|12346",
                "market_data": market_data(),
                "option_greeks": {"delta": -0.65, "gamma": 0.001, "theta": -10, "vega": 5, "iv": 16},
            },
        }],
    })
    client = UpstoxOptionsClient("not-a-real-token", session=session)
    chain = client.get_option_chain("2026-11-26")
    assert chain.quotes["NSE_FO|12345"].delta == 0.65
    assert chain.quotes["NSE_FO|12346"].delta == -0.65
    assert chain.quotes["NSE_FO|12346"].bid_quantity == 500
    assert chain.observed_at.tzinfo == timezone.utc
    assert "expiry_date" in session.calls[0][1]["params"]


def test_exchange_market_status_reads_normal_open():
    session = FakeSession({
        "status": "success",
        "data": {"exchange": "NSE", "status": "NORMAL_OPEN", "last_updated": 1794380000000},
    })
    client = UpstoxOptionsClient("not-a-real-token", session=session)
    assert client.get_market_status() == "NORMAL_OPEN"
    assert session.calls[0][0].endswith("/v2/market/status/NSE")
