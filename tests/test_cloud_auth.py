from datetime import datetime, timedelta, timezone

import pytest
import requests

from nifty_ai_intelligence.cloud_auth import (
    TokenApprovalError,
    request_token_approval,
    validate_approved_token,
)


NOW = datetime(2026, 11, 11, 4, 0, tzinfo=timezone.utc)


def _payload(**overrides):
    data = {
        "message_type": "access_token",
        "client_id": "app-123",
        "user_id": "user-456",
        "access_token": "x" * 40,
        "issued_at": str(int((NOW - timedelta(minutes=1)).timestamp() * 1000)),
        "expires_at": str(int((NOW + timedelta(hours=23)).timestamp() * 1000)),
    }
    data.update(overrides)
    return data


def test_valid_approved_token_is_parsed_without_modifying_token():
    result = validate_approved_token(
        _payload(), expected_client_id="app-123", now=NOW
    )
    assert result.access_token == "x" * 40
    assert result.expires_at == NOW + timedelta(hours=23)


@pytest.mark.parametrize(
    ("overrides", "client_id"),
    [
        ({"client_id": "other-app"}, "app-123"),
        ({"message_type": "other"}, "app-123"),
        ({"access_token": ""}, "app-123"),
        ({"expires_at": str(int((NOW - timedelta(seconds=1)).timestamp() * 1000))}, "app-123"),
        ({"issued_at": str(int((NOW + timedelta(minutes=1)).timestamp() * 1000))}, "app-123"),
    ],
)
def test_invalid_notifier_payload_is_rejected(overrides, client_id):
    with pytest.raises(TokenApprovalError):
        validate_approved_token(
            _payload(**overrides), expected_client_id=client_id, now=NOW
        )


class FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        expiry = datetime.now(timezone.utc) + timedelta(hours=10)
        return {
            "status": "success",
            "data": {"authorization_expiry": str(int(expiry.timestamp() * 1000))},
        }


class FakeSession:
    def __init__(self):
        self.args = None

    def post(self, *args, **kwargs):
        self.args = (args, kwargs)
        return FakeResponse()


def test_request_token_approval_posts_client_secret_and_returns_expiry():
    session = FakeSession()
    expiry = request_token_approval("app-123", "secret-value", session=session)
    args, kwargs = session.args
    assert args[0].endswith("/app-123")
    assert kwargs["json"] == {"client_secret": "secret-value"}
    assert expiry.tzinfo == timezone.utc


def test_token_approval_requires_client_credentials():
    with pytest.raises(ValueError):
        request_token_approval("", "secret-value")


def test_cloud_http_app_imports_and_exposes_safe_health_routes():
    from nifty_ai_intelligence.cloud_service import app

    paths = {route.path for route in app.routes}
    assert "/healthz" in paths
    assert "/readyz" in paths
    assert "/upstox/notifier/{webhook_secret}" in paths
    assert "/admin/backtest" in paths
    assert "/admin/backtest/status" in paths
    assert "/admin/paper/status" in paths
    assert "/admin/paper/trades" in paths
    assert "/admin/paper/kill-switch" in paths
