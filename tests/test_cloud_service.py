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
