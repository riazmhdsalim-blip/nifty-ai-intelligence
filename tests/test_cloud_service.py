from datetime import datetime, timedelta, timezone

from nifty_ai_intelligence.cloud_service import CloudRuntime


def test_pending_upstox_approval_is_not_requested_twice_same_day(monkeypatch, tmp_path):
    monkeypatch.setenv("NIFTY_EVENT_DB", str(tmp_path / "events.sqlite3"))
    runtime = CloudRuntime()
    today = datetime.now(timezone.utc).astimezone().date().isoformat()
    runtime.store.append(
        "token_approval_request",
        "cloud-runtime",
        {"local_date": today, "result": "requested"},
    )
    assert runtime._request_already_made(today) is True


def test_cloud_restart_requests_new_token_after_previous_approval(monkeypatch, tmp_path):
    monkeypatch.setenv("NIFTY_EVENT_DB", str(tmp_path / "events.sqlite3"))
    runtime = CloudRuntime()
    today = datetime.now(timezone.utc).astimezone().date().isoformat()
    requested_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    runtime.store.append(
        "token_approval_request",
        "cloud-runtime",
        {"local_date": today, "result": "requested"},
        occurred_at=requested_at,
    )
    runtime.store.append(
        "token_approved",
        "cloud-runtime",
        {"expires_at": (datetime.now(timezone.utc) + timedelta(hours=10)).isoformat()},
    )
    assert runtime._request_already_made(today) is False


def test_failed_upstox_approval_request_has_five_minute_retry_cooldown(monkeypatch, tmp_path):
    monkeypatch.setenv("NIFTY_EVENT_DB", str(tmp_path / "events.sqlite3"))
    runtime = CloudRuntime()
    today = datetime.now(timezone.utc).astimezone().date().isoformat()
    runtime.store.append(
        "token_approval_request",
        "cloud-runtime",
        {"local_date": today, "result": "failed"},
        occurred_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    assert runtime._request_already_made(today) is True

    runtime.store.append(
        "token_approval_request",
        "cloud-runtime",
        {"local_date": today, "result": "failed"},
        occurred_at=datetime.now(timezone.utc) - timedelta(minutes=6),
    )
    assert runtime._request_already_made(today) is False


from datetime import date
from nifty_ai_intelligence.cloud_service import validate_backtest_dates


def test_cloud_backtest_accepts_supported_31_calendar_day_window():
    start, end = validate_backtest_dates(
        date(2026, 10, 1), date(2026, 10, 31), today=date(2026, 11, 11)
    )
    assert (end - start).days == 30


def test_cloud_backtest_rejects_history_before_upstox_intraday_v3_availability():
    with pytest.raises(ValueError, match="January 2022"):
        validate_backtest_dates(
            date(2021, 12, 31), date(2022, 1, 5), today=date(2026, 11, 11)
        )


def test_cloud_backtest_rejects_more_than_31_calendar_days():
    with pytest.raises(ValueError, match="31 calendar days"):
        validate_backtest_dates(
            date(2026, 10, 1), date(2026, 11, 1), today=date(2026, 11, 11)
        )


def test_cloud_backtest_rejects_future_end_date():
    with pytest.raises(ValueError, match="future"):
        validate_backtest_dates(
            date(2026, 11, 10), date(2026, 11, 12), today=date(2026, 11, 11)
        )


def test_cloud_runtime_requires_active_token_before_backtest(monkeypatch, tmp_path):
    monkeypatch.setenv("NIFTY_EVENT_DB", str(tmp_path / "events.sqlite3"))
    runtime = CloudRuntime()
    with pytest.raises(RuntimeError, match="valid Upstox"):
        runtime.start_backtest(date(2026, 10, 1), date(2026, 10, 31))
