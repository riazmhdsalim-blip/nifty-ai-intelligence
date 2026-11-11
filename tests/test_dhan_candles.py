from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from nifty_ai_intelligence.dhan_candles import DhanCandleDataClient
from nifty_ai_intelligence.candles import CandleDataError

IST = ZoneInfo("Asia/Kolkata")


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse(self.payload)


def test_dhan_intraday_client_requests_15m_index_candles_and_parses_epoch():
    stamp = int(datetime(2026, 11, 11, 9, 15, tzinfo=IST).timestamp())
    session = FakeSession({
        "status": "success",
        "data": {
            "open": [25000], "high": [25020], "low": [24990],
            "close": [25010], "volume": [0], "timestamp": [stamp],
        },
    })
    client = DhanCandleDataClient("client", "token", session=session)
    now = datetime(2026, 11, 11, 9, 32, tzinfo=IST)
    candles = client.get_intraday_candles("IDX_I|13", 15, now=now)

    assert len(candles) == 1
    assert candles[0].timestamp == datetime(2026, 11, 11, 9, 15, tzinfo=IST)
    assert candles[0].close == 25010
    url, request = session.calls[0]
    assert url.endswith("/charts/intraday")
    assert request["json"]["exchangeSegment"] == "IDX_I"
    assert request["json"]["instrument"] == "INDEX"
    assert request["json"]["interval"] == "15"
    assert request["json"]["fromDate"] == "2026-11-11 09:15:00"


def test_dhan_intraday_client_maps_nse_equity_instrument():
    session = FakeSession({
        "status": "success",
        "data": {"open": [], "high": [], "low": [], "close": [], "volume": [], "timestamp": []},
    })
    client = DhanCandleDataClient("client", "token", session=session)
    client.get_intraday_candles("NSE_EQ|1333", 15, now=datetime(2026, 11, 11, 10, 0, tzinfo=IST))
    assert session.calls[0][1]["json"]["instrument"] == "EQUITY"


def test_dhan_intraday_client_rejects_misaligned_response_arrays():
    session = FakeSession({
        "status": "success",
        "data": {"open": [1], "high": [], "low": [1], "close": [1], "volume": [1], "timestamp": [1]},
    })
    client = DhanCandleDataClient("client", "token", session=session)
    with pytest.raises(CandleDataError, match="inconsistent lengths"):
        client.get_intraday_candles("IDX_I|13", 15, now=datetime(2026, 11, 11, 10, 0, tzinfo=IST))


def test_dhan_intraday_client_rejects_unsupported_segment():
    client = DhanCandleDataClient("client", "token", session=FakeSession({}))
    with pytest.raises(ValueError, match="supports NSE_EQ and IDX_I"):
        client.get_intraday_candles("NSE_FNO|123", 15, now=datetime(2026, 11, 11, 10, 0, tzinfo=IST))



def test_request_pacer_enforces_shared_minimum_interval(monkeypatch):
    import nifty_ai_intelligence.dhan_candles as module

    clock = {"now": 100.0, "slept": []}

    def monotonic():
        return clock["now"]

    def sleep(seconds):
        clock["slept"].append(seconds)
        clock["now"] += seconds

    monkeypatch.setattr(module.time_module, "monotonic", monotonic)
    monkeypatch.setattr(module.time_module, "sleep", sleep)
    pacer = module._RequestPacer(minimum_interval=0.21)

    pacer.wait()
    pacer.wait()

    assert clock["slept"] == [pytest.approx(0.21)]
