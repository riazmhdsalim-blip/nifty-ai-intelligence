from datetime import datetime, timezone

from nifty_ai_intelligence.dhan_options import DhanOptionsClient


class NoCallSession:
    def __init__(self):
        self.calls = []

    def post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        raise AssertionError("market-status check must not call an unverified endpoint")


def test_dhan_market_status_fails_closed_without_network_call():
    session = NoCallSession()
    client = DhanOptionsClient("client", "token", session=session)

    assert client.get_market_status("NSE") == "UNKNOWN"
    assert session.calls == []


def test_dhan_market_status_rejects_unsupported_exchange():
    client = DhanOptionsClient("client", "token", session=NoCallSession())

    assert client.get_market_status("BSE") == "UNKNOWN"
    assert client.get_market_status("MCX") == "UNKNOWN"


def test_dhan_options_client_requires_credentials():
    try:
        DhanOptionsClient("", "token", session=NoCallSession())
    except ValueError as exc:
        assert "DHAN_CLIENT_ID" in str(exc)
    else:
        raise AssertionError("empty client ID must be rejected")
