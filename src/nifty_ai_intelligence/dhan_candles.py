"""Read-only DhanHQ v2 intraday candle client compatible with the aligned 15m collector."""
from __future__ import annotations

from datetime import datetime, time
from math import isfinite
from zoneinfo import ZoneInfo

from typing import Any

from .dhan_http import DhanHTTPError, DhanHTTPSession
import threading
import time as time_module

from .candles import Candle, CandleDataError

INDIA_TZ = ZoneInfo("Asia/Kolkata")
DHAN_CHARTS_URL = "https://api.dhan.co/v2/charts/intraday"


class _RequestPacer:
    """Serialize account-level historical-data calls to stay below Dhan's 5 req/s limit."""

    def __init__(self, minimum_interval: float = 0.21):
        self.minimum_interval = minimum_interval
        self._lock = threading.Lock()
        self._next_request_at = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time_module.monotonic()
            delay = self._next_request_at - now
            if delay > 0:
                time_module.sleep(delay)
                now = time_module.monotonic()
            self._next_request_at = now + self.minimum_interval


_HISTORICAL_REQUEST_PACER = _RequestPacer()


class DhanCandleDataClient:
    """Fetch Dhan 15-minute candles; deliberately exposes no order operations."""

    def __init__(
        self,
        client_id: str,
        access_token: str,
        *,
        session: Any | None = None,
        timeout: int = 15,
    ):
        if not client_id.strip() or not access_token.strip():
            raise ValueError("DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN are required")
        self._client_id = client_id.strip()
        self._token = access_token.strip()
        self._session = session or DhanHTTPSession()
        self._timeout = timeout

    def get_intraday_candles(
        self,
        instrument_key: str,
        interval_minutes: int,
        *,
        now: datetime | None = None,
    ) -> tuple[Candle, ...]:
        if interval_minutes not in {1, 5, 15, 25, 60}:
            raise ValueError("Dhan interval must be 1, 5, 15, 25, or 60 minutes")
        try:
            segment, security_id = instrument_key.split("|", 1)
        except ValueError as exc:
            raise ValueError("Dhan instrument key must be SEGMENT|SECURITY_ID") from exc
        instrument = {"NSE_EQ": "EQUITY", "IDX_I": "INDEX"}.get(segment)
        if instrument is None or not security_id.strip():
            raise ValueError("Dhan 15-minute collector supports NSE_EQ and IDX_I instruments only")

        current = now or datetime.now(INDIA_TZ)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        local_now = current.astimezone(INDIA_TZ)
        from_dt = datetime.combine(local_now.date(), time(9, 15), tzinfo=INDIA_TZ)
        payload = {
            "securityId": security_id,
            "exchangeSegment": segment,
            "instrument": instrument,
            "interval": str(interval_minutes),
            "oi": False,
            "fromDate": from_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "toDate": local_now.strftime("%Y-%m-%d %H:%M:%S"),
        }
        try:
            _HISTORICAL_REQUEST_PACER.wait()
            response = self._session.post(
                DHAN_CHARTS_URL,
                json=payload,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "access-token": self._token,
                    "client-id": self._client_id,
                },
                timeout=self._timeout,
            )
            if response.status_code in (401, 403):
                raise CandleDataError("Dhan rejected the access token or historical-data entitlement")
            response.raise_for_status()
            result = response.json()
        except CandleDataError:
            raise
        except (DhanHTTPError, ValueError) as exc:
            raise CandleDataError(f"Dhan intraday candle request failed ({type(exc).__name__})") from exc

        if not isinstance(result, dict) or str(result.get("status", "")).lower() != "success":
            raise CandleDataError("Dhan returned an unsuccessful or unrecognised candle response")
        data = result.get("data")
        fields = ("open", "high", "low", "close", "volume", "timestamp")
        if not isinstance(data, dict) or any(not isinstance(data.get(field), list) for field in fields):
            raise CandleDataError("Dhan candle response is missing OHLCV/timestamp arrays")
        lengths = {len(data[field]) for field in fields}
        if len(lengths) != 1:
            raise CandleDataError("Dhan candle arrays have inconsistent lengths")

        candles = []
        try:
            for values in zip(*(data[field] for field in fields), strict=True):
                open_price, high, low, close, volume, stamp = values
                timestamp = datetime.fromtimestamp(int(stamp), tz=INDIA_TZ)
                prices = tuple(float(value) for value in (open_price, high, low, close))
                if not all(isfinite(value) and value > 0 for value in prices):
                    raise ValueError("OHLC values must be finite and positive")
                candles.append(Candle(
                    timestamp=timestamp,
                    open=prices[0],
                    high=prices[1],
                    low=prices[2],
                    close=prices[3],
                    volume=int(volume),
                ))
        except (TypeError, ValueError, OverflowError, OSError) as exc:
            raise CandleDataError(f"Dhan returned an invalid candle row: {type(exc).__name__}") from exc

        candles.sort(key=lambda candle: candle.timestamp)
        if len({c.timestamp for c in candles}) != len(candles):
            raise CandleDataError("Dhan returned duplicate candle timestamps")
        return tuple(candles)
