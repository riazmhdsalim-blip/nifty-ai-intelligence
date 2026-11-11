from datetime import date, datetime, timezone

import pytest

from nifty_ai_intelligence.dhan_options import (
    DhanOptionsClient,
    select_nifty_expiry,
)
from nifty_ai_intelligence.options import OptionsDataError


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
    with pytest.raises(ValueError, match="DHAN_CLIENT_ID"):
        DhanOptionsClient("", "token", session=NoCallSession())


def test_selects_weekly_expiries_by_requested_offset():
    expiries = [
        "2026-11-10", "2026-11-17", "2026-11-24",
        "2026-12-01", "2026-12-08", "2026-12-29",
        "2027-01-26",
    ]
    today = date(2026, 11, 11)

    assert select_nifty_expiry(expiries, "current_week", today=today) == "2026-11-17"
    assert select_nifty_expiry(expiries, "next_week", today=today) == "2026-11-24"
    assert select_nifty_expiry(expiries, "far_week", today=today) == "2026-12-01"


def test_selects_last_listed_expiry_for_each_requested_month():
    expiries = [
        "2026-11-17", "2026-11-24",
        "2026-12-01", "2026-12-08", "2026-12-29",
        "2027-01-05", "2027-01-26",
    ]
    today = date(2026, 11, 11)

    assert select_nifty_expiry(expiries, "current_month", today=today) == "2026-11-24"
    assert select_nifty_expiry(expiries, "next_month", today=today) == "2026-12-29"
    assert select_nifty_expiry(expiries, "far_month", today=today) == "2027-01-26"


def test_expiry_selector_fails_closed_when_requested_expiry_is_unavailable():
    with pytest.raises(OptionsDataError, match="no expiry available"):
        select_nifty_expiry(["2026-11-17"], "next_week", today=date(2026, 11, 11))


def test_expiry_selector_rejects_unknown_selector():
    with pytest.raises(OptionsDataError, match="Unsupported"):
        select_nifty_expiry(["2026-11-17"], "random", today=date(2026, 11, 11))
