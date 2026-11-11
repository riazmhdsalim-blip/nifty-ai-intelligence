"""Read-only Dhan REST snapshots for NIFTY and India VIX index instruments.

Dhan's v2 WebSocket documentation names an Index Packet but does not publish
its payload layout. Until Dhan documents that payload, index snapshots use the
documented Market Quote OHLC endpoint instead of guessing binary offsets.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from math import isfinite
import threading
from typing import Any

from .dhan_http import DhanHTTPError, DhanHTTPSession

from .dhan_instruments import DhanInstrumentSet
from .models import InstrumentQuote

DHAN_OHLC_URL = "https://api.dhan.co/v2/marketfeed/ohlc"


class DhanMarketQuoteError(RuntimeError):
    """Raised when Dhan cannot provide a valid index quote snapshot."""


class DhanIndexQuoteClient:
    """Fetch NIFTY and India VIX LTP/reference-close snapshots via Dhan REST."""

    def __init__(
        self,
        client_id: str,
        access_token: str,
        *,
        session: Any | None = None,
        timeout: int = 12,
        minimum_interval: float = 1.05,
    ):
        if not client_id.strip() or not access_token.strip():
            raise ValueError("DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN are required")
        if timeout <= 0 or minimum_interval < 1.0:
            raise ValueError("timeout must be positive and quote interval must be at least one second")
        self.client_id = client_id.strip()
        self._token = access_token.strip()
        self._session = session or DhanHTTPSession()
        self._timeout = timeout
        self._minimum_interval = minimum_interval
        self._lock = threading.Lock()
        self._next_request_at = 0.0

    def _wait_for_rate_limit(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._next_request_at - now
            if delay > 0:
                time.sleep(delay)
                now = time.monotonic()
            self._next_request_at = now + self._minimum_interval

    @staticmethod
    def _positive_price(value: Any, field: str) -> float:
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise DhanMarketQuoteError(f"Dhan index quote has invalid {field}") from exc
        if not isfinite(result) or result <= 0:
            raise DhanMarketQuoteError(f"Dhan index quote has invalid {field}")
        return result

    def get_index_quotes(
        self,
        instruments: DhanInstrumentSet,
        *,
        observed_at: datetime | None = None,
    ) -> dict[str, InstrumentQuote]:
        """Return both required index quotes, timestamped when the REST snapshot arrives.

        Dhan Market Quote OHLC is a point-in-time snapshot and does not include
        an exchange last-trade timestamp. observed_at therefore records local
        receipt time (not an invented exchange timestamp); the caller still
        applies the normal strict quote-age gate.
        """
        requested_ids = (instruments.index.security_id, instruments.vix.security_id)
        try:
            security_ids = [int(value) for value in requested_ids]
        except (TypeError, ValueError) as exc:
            raise DhanMarketQuoteError("Dhan index Security IDs must be integers") from exc
        if len(set(security_ids)) != 2:
            raise DhanMarketQuoteError("NIFTY and India VIX must resolve to different Security IDs")

        self._wait_for_rate_limit()
        try:
            response = self._session.post(
                DHAN_OHLC_URL,
                json={"IDX_I": security_ids},
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "access-token": self._token,
                    "client-id": self.client_id,
                },
                timeout=self._timeout,
            )
            if response.status_code in (401, 403):
                raise DhanMarketQuoteError(
                    "Dhan rejected the access token or Data API entitlement for index quotes"
                )
            response.raise_for_status()
            result = response.json()
        except DhanMarketQuoteError:
            raise
        except (DhanHTTPError, ValueError) as exc:
            raise DhanMarketQuoteError(
                f"Dhan index quote request failed ({type(exc).__name__})"
            ) from exc

        if not isinstance(result, dict) or str(result.get("status", "")).lower() != "success":
            raise DhanMarketQuoteError("Dhan returned an unsuccessful index quote response")
        data = result.get("data")
        index_rows = data.get("IDX_I") if isinstance(data, dict) else None
        if not isinstance(index_rows, dict):
            raise DhanMarketQuoteError("Dhan index quote response is missing the IDX_I segment")

        stamp = observed_at or datetime.now(timezone.utc)
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")

        quotes: dict[str, InstrumentQuote] = {}
        for instrument in (instruments.index, instruments.vix):
            row = index_rows.get(instrument.security_id)
            if not isinstance(row, dict):
                raise DhanMarketQuoteError(
                    f"Dhan index quote response is missing Security ID {instrument.security_id}"
                )
            ohlc = row.get("ohlc")
            if not isinstance(ohlc, dict):
                raise DhanMarketQuoteError(
                    f"Dhan index quote response is missing OHLC for Security ID {instrument.security_id}"
                )
            last_price = self._positive_price(row.get("last_price"), "last_price")
            reference_close = self._positive_price(ohlc.get("close"), "OHLC close")
            key = f"{instrument.exchange_segment}|{instrument.security_id}"
            quotes[key] = InstrumentQuote(
                instrument_key=key,
                last_price=last_price,
                previous_close=reference_close,
                volume=None,
                observed_at=stamp,
            )
        return quotes
