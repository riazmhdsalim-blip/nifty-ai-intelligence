"""Read-only Upstox Historical Candle Data V3 client."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

import requests


class CandleDataError(RuntimeError):
    """Raised when the candle API fails or returns unusable data."""


@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    open_interest: int | None = None

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None:
            raise ValueError("candle timestamp must be timezone-aware")
        if min(self.open, self.high, self.low, self.close) <= 0:
            raise ValueError("candle prices must be positive")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("candle high is inconsistent with OHLC values")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("candle low is inconsistent with OHLC values")
        if self.volume < 0 or (self.open_interest is not None and self.open_interest < 0):
            raise ValueError("candle volume and open interest cannot be negative")


class UpstoxCandleDataClient:
    """Fetch 1-, 5-, and 15-minute candles; never exposes order operations."""

    SUPPORTED_MINUTE_INTERVALS = {1, 5, 15}

    def __init__(self, access_token: str, *, base_url: str = "https://api.upstox.com",
                 session: requests.Session | None = None, timeout: int = 15):
        if not access_token or not access_token.strip():
            raise ValueError("UPSTOX_ACCESS_TOKEN is required")
        self._token = access_token.strip()
        self._base_url = base_url.rstrip("/")
        self._session = session or requests.Session()
        self._timeout = timeout

    def get_historical_candles(self, instrument_key: str, interval_minutes: int,
                               from_date: date, to_date: date) -> tuple[Candle, ...]:
        """Fetch historical candles. Upstox limits 1–15 minute requests to one month."""
        self._validate_request(instrument_key, interval_minutes)
        if from_date > to_date:
            raise ValueError("from_date must be on or before to_date")
        if (to_date - from_date).days > 31:
            raise ValueError("Upstox limits 1–15 minute historical requests to one month; use smaller date windows")
        key = quote(instrument_key, safe="")
        url = (f"{self._base_url}/v3/historical-candle/{key}/minutes/"
               f"{interval_minutes}/{to_date.isoformat()}/{from_date.isoformat()}")
        return self._request_candles(url)

    def get_intraday_candles(self, instrument_key: str,
                             interval_minutes: int) -> tuple[Candle, ...]:
        """Fetch current-session candles using the V3 intraday endpoint."""
        self._validate_request(instrument_key, interval_minutes)
        key = quote(instrument_key, safe="")
        url = (f"{self._base_url}/v3/historical-candle/intraday/{key}/minutes/"
               f"{interval_minutes}")
        return self._request_candles(url)

    @classmethod
    def _validate_request(cls, instrument_key: str, interval_minutes: int) -> None:
        if not instrument_key or not instrument_key.strip():
            raise ValueError("instrument_key is required")
        if interval_minutes not in cls.SUPPORTED_MINUTE_INTERVALS:
            raise ValueError("interval_minutes must be 1, 5, or 15")

    def _request_candles(self, url: str) -> tuple[Candle, ...]:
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
            raise CandleDataError("Upstox rejected the access token or its permissions")
        try:
            response.raise_for_status()
            payload: Any = response.json()
        except requests.RequestException as exc:
            detail = response.text.strip()[:1000]
            suffix = f"; response={detail}" if detail else ""
            raise CandleDataError(
                f"Upstox candle request failed: HTTP {response.status_code}{suffix}"
            ) from exc
        except ValueError as exc:
            raise CandleDataError("Upstox returned a non-JSON candle response") from exc
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise CandleDataError("Upstox returned an unsuccessful or unrecognised candle response")
        data = payload.get("data")
        rows = data.get("candles") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise CandleDataError("Upstox candle response did not contain a candles array")
        candles: list[Candle] = []
        try:
            for row in rows:
                if not isinstance(row, list) or len(row) < 6:
                    raise ValueError("candle row must contain timestamp, OHLC, and volume")
                stamp = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    raise ValueError("candle timestamp has no timezone")
                oi = int(row[6]) if len(row) > 6 and row[6] is not None else None
                candles.append(Candle(stamp, float(row[1]), float(row[2]),
                                      float(row[3]), float(row[4]), int(row[5]), oi))
        except (TypeError, ValueError, OverflowError) as exc:
            raise CandleDataError(f"Upstox returned an invalid candle row: {exc}") from exc
        candles.sort(key=lambda candle: candle.timestamp)
        if len({c.timestamp for c in candles}) != len(candles):
            raise CandleDataError("Upstox returned duplicate candle timestamps")
        return tuple(candles)
