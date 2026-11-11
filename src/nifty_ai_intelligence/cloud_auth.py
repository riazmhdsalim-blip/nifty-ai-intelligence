"""Upstox semi-automated daily access-token approval helpers."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import requests

TOKEN_REQUEST_URL = "https://api.upstox.com/v3/login/auth/token/request/{client_id}"


class TokenApprovalError(RuntimeError):
    """Raised when an Upstox token approval cannot be safely validated."""


@dataclass(frozen=True)
class ApprovedToken:
    access_token: str
    issued_at: datetime
    expires_at: datetime


def _epoch_millis(value: Any, field: str) -> datetime:
    try:
        milliseconds = int(value)
        stamp = datetime.fromtimestamp(milliseconds / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise TokenApprovalError(f"Invalid {field} timestamp in Upstox notification") from exc
    return stamp


def validate_approved_token(
    payload: Any,
    *,
    expected_client_id: str,
    now: datetime | None = None,
) -> ApprovedToken:
    """Validate a notifier payload without logging or persisting the credential."""
    if not isinstance(payload, dict):
        raise TokenApprovalError("Upstox notification must be a JSON object")
    if payload.get("message_type") != "access_token":
        raise TokenApprovalError("Unexpected Upstox notifier message type")
    if not expected_client_id or payload.get("client_id") != expected_client_id:
        raise TokenApprovalError("Upstox notifier client_id did not match this application")

    token = payload.get("access_token")
    if not isinstance(token, str) or len(token.strip()) < 20:
        raise TokenApprovalError("Upstox notifier did not contain a valid access token")

    issued_at = _epoch_millis(payload.get("issued_at"), "issued_at")
    expires_at = _epoch_millis(payload.get("expires_at"), "expires_at")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if issued_at > current.replace(microsecond=0):
        raise TokenApprovalError("Upstox token issue time is in the future")
    if expires_at <= current:
        raise TokenApprovalError("Upstox token has already expired")
    # Upstox documents a daily 03:30 expiry. Keep a generous ceiling to reject
    # malformed or unexpected notifications without assuming a fixed duration.
    if (expires_at - current).total_seconds() > 48 * 60 * 60:
        raise TokenApprovalError("Upstox token expiry is outside the accepted daily-token window")

    return ApprovedToken(token.strip(), issued_at, expires_at)


def request_token_approval(
    client_id: str,
    client_secret: str,
    *,
    session: requests.Session | None = None,
    timeout_seconds: float = 15,
) -> datetime:
    """Request Upstox's user-approved token flow; returns request expiry only."""
    if not client_id.strip() or not client_secret.strip():
        raise ValueError("UPSTOX_CLIENT_ID and UPSTOX_CLIENT_SECRET are required")
    client = session or requests.Session()
    response = client.post(
        TOKEN_REQUEST_URL.format(client_id=client_id.strip()),
        json={"client_secret": client_secret.strip()},
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        timeout=timeout_seconds,
    )
    try:
        response.raise_for_status()
        body = response.json()
    except (requests.RequestException, ValueError) as exc:
        # Do not include response bodies; they may contain sensitive provider details.
        raise TokenApprovalError("Upstox rejected or failed the token approval request") from exc
    if not isinstance(body, dict) or body.get("status") != "success":
        raise TokenApprovalError("Upstox did not confirm the token approval request")
    data = body.get("data")
    if not isinstance(data, dict):
        raise TokenApprovalError("Upstox approval response was missing request metadata")
    expiry = _epoch_millis(data.get("authorization_expiry"), "authorization_expiry")
    if expiry <= datetime.now(timezone.utc):
        raise TokenApprovalError("Upstox approval request is already expired")
    return expiry
