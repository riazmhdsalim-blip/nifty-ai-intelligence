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


def test_dhan_expiry_selector_supports_weekly_monthly_and_exact_dates():
    from datetime import date
    from nifty_ai_intelligence.dhan_options import _select_expiry

    expiries = ["2026-11-12", "2026-11-19", "2026-11-26", "2026-12-03", "2026-12-10", "2026-12-31"]
    today = date(2026, 11, 11)
    assert _select_expiry(expiries, "current_week", today) == "2026-11-12"
    assert _select_expiry(expiries, "next_week", today) == "2026-11-19"
    assert _select_expiry(expiries, "far_week", today) == "2026-11-26"
    assert _select_expiry(expiries, "current_month", today) == "2026-11-26"
    assert _select_expiry(expiries, "next_month", today) == "2026-12-31"
    assert _select_expiry(expiries, "2026-12-10", today) == "2026-12-10"


def test_dhan_expiry_selector_fails_closed_for_missing_month_or_date():
    import pytest
    from datetime import date
    from nifty_ai_intelligence.dhan_options import _select_expiry
    from nifty_ai_intelligence.options import OptionsDataError

    expiries = ["2026-11-12", "2026-11-19"]
    with pytest.raises(OptionsDataError, match="enough monthly expiries"):
        _select_expiry(expiries, "next_month", date(2026, 11, 11))
    with pytest.raises(OptionsDataError, match="requested expiry"):
        _select_expiry(expiries, "2026-12-10", date(2026, 11, 11))
