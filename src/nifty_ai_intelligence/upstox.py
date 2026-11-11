"""Read-only Upstox Full Market Quotes V3 client."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping
from urllib.parse import quote

import requests


class UpstoxAPIError(RuntimeError):
    """Raised for authentication, transport, or API response failures."""


class UpstoxMarketDataClient:
    """Minimal read-only quote client. No order endpoints are implemented."""

    def __init__(self, access_token: str, *, base_url: str = "https://api.upstox.com",
                 session: requests.Session | None = None, timeout: int = 15):
        if not access_token or not access_token.strip():
            raise ValueError("UPSTOX_ACCESS_TOKEN is required")
        self._token = access_token.strip()
        self._base_url = base_url.rstrip("/")
        self._session = session or requests.Session()
        self._timeout = timeout

    def get_full_market_quotes(self, instrument_keys: tuple[str, ...] | list[str]) -> dict[str, Any]:
        keys = tuple(dict.fromkeys(key.strip() for key in instrument_keys if key and key.strip()))
        if not keys:
            raise ValueError("At least one instrument key is required")
        if len(keys) > 500:
            raise ValueError("Upstox Full Market Quotes V3 supports at most 500 instruments per request")
        # Use standard percent encoding: spaces become %20, not '+'.
        encoded_keys = quote(",".join(keys), safe=",")
        url = f"{self._base_url}/v3/market-quote/quotes?instrument_key={encoded_keys}"
        response = self._session.get(
            url,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._token}",
            },
            timeout=self._timeout,
        )
        if response.status_code in (401, 403):
            raise UpstoxAPIError("Upstox rejected the access token or its permissions")
        try:
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            detail = response.text.strip()[:1000]
            suffix = f"; response={detail}" if detail else ""
            raise UpstoxAPIError(
                f"Upstox quote request failed: HTTP {response.status_code}{suffix}"
            ) from exc
        except ValueError as exc:
            raise UpstoxAPIError("Upstox returned a non-JSON quote response") from exc
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise UpstoxAPIError("Upstox returned an unsuccessful or unrecognised quote response")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise UpstoxAPIError("Upstox quote response did not contain a data object")
        return data


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        number = int(value)
        # Upstox timestamps are generally milliseconds since Unix epoch.
        if number > 10_000_000_000:
            number = number / 1000
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
        except ValueError:
            return None
    return None


def quote_observation_time(quote_data: Mapping[str, Any]) -> datetime | None:
    """Use an exchange/provider timestamp; never substitute local receipt time."""
    for field in ("timestamp", "last_trade_time", "ts"):
        parsed = _parse_timestamp(quote_data.get(field))
        if parsed:
            return parsed
    return None
