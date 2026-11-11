"""Read-only Upstox option-chain, contract and exchange-status data clients."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
from urllib.parse import quote
from typing import Any



class OptionsDataError(RuntimeError):
    """Raised when Upstox option data is missing or malformed."""


@dataclass(frozen=True)
class OptionContract:
    instrument_key: str
    trading_symbol: str
    expiry: str
    strike_price: float
    option_type: str
    lot_size: int
    tick_size: float
    freeze_quantity: int


@dataclass(frozen=True)
class OptionQuote:
    instrument_key: str
    expiry: str
    strike_price: float
    option_type: str
    underlying_spot_price: float
    ltp: float
    bid_price: float
    ask_price: float
    bid_quantity: int
    ask_quantity: int
    volume: int
    open_interest: int
    delta: float
    gamma: float
    theta: float
    vega: float
    implied_volatility: float
    observed_at: datetime


@dataclass(frozen=True)
class OptionChainSnapshot:
    expiry: str
    underlying_spot_price: float
    quotes: dict[str, OptionQuote]
    observed_at: datetime


def _number(value, field: str, *, allow_zero: bool = False, allow_negative: bool = False) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise OptionsDataError(f"Option chain {field} is not numeric") from exc
    if not isfinite(result) or (not allow_negative and (result < 0 if allow_zero else result <= 0)):
        raise OptionsDataError(f"Option chain {field} is outside the accepted range")
    return result


def _integer(value, field: str, *, allow_zero: bool = True) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise OptionsDataError(f"Option chain {field} is not an integer") from exc
    if result < 0 or (not allow_zero and result == 0):
        raise OptionsDataError(f"Option chain {field} cannot be negative or zero")
    return result


class UpstoxOptionsClient:
    """Read-only V2 option chain/contracts and NSE session-status client."""

    def __init__(
        self,
        access_token: str,
        *,
        base_url: str = "https://api.upstox.com",
        session: Any | None = None,
        timeout: int = 12,
    ):
        if not access_token or not access_token.strip():
            raise ValueError("UPSTOX_ACCESS_TOKEN is required")
        self._token = access_token.strip()
        self._base_url = base_url.rstrip("/")
        if session is None:
            import requests  # Used only by the separate Upstox client, not Dhan Cloud.
            session = requests.Session()
        self._session = session
        self._timeout = timeout

    def _get(self, path: str, params: dict | None = None) -> dict:
        import requests  # Lazy import keeps the Dhan-only runtime free of this dependency.
        response = self._session.get(
            f"{self._base_url}{path}",
            params=params,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self._token}",
            },
            timeout=self._timeout,
        )
        if response.status_code in (401, 403):
            raise OptionsDataError("Upstox rejected the token or required market-data permissions")
        try:
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise OptionsDataError(f"Upstox market-data request failed ({type(exc).__name__})") from exc
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise OptionsDataError("Upstox returned an unsuccessful market-data response")
        return payload

    def get_option_contracts(
        self,
        underlying_key: str = "NSE_INDEX|Nifty 50",
        expiry_selector: str = "current_week",
    ) -> tuple[OptionContract, ...]:
        if not underlying_key.strip():
            raise ValueError("underlying_key is required")
        if expiry_selector not in {
            "current_week", "next_week", "far_week",
            "current_month", "next_month", "far_month",
        } and len(expiry_selector) != 10:
            raise ValueError("expiry_selector must be a supported relative expiry or YYYY-MM-DD")
        payload = self._get(
            "/v2/option/contract",
            {"instrument_key": underlying_key, "expiry_date": expiry_selector},
        )
        rows = payload.get("data")
        if not isinstance(rows, list) or not rows:
            raise OptionsDataError("Upstox returned no option contracts for the requested expiry")
        contracts: list[OptionContract] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            option_type = str(row.get("instrument_type", "")).upper()
            key = str(row.get("instrument_key", "")).strip()
            if option_type not in {"CE", "PE"} or not key.startswith("NSE_FO|"):
                continue
            contracts.append(
                OptionContract(
                    instrument_key=key,
                    trading_symbol=str(row.get("trading_symbol", "")),
                    expiry=str(row.get("expiry", "")),
                    strike_price=_number(row.get("strike_price"), "strike_price"),
                    option_type=option_type,
                    lot_size=_integer(row.get("lot_size"), "lot_size", allow_zero=False),
                    # Upstox F&O tick_size is expressed in paise; option prices and fills are rupees.
                    tick_size=_number(row.get("tick_size"), "tick_size") / 100.0,
                    freeze_quantity=_integer(row.get("freeze_quantity", 0), "freeze_quantity"),
                )
            )
        if not contracts:
            raise OptionsDataError("No valid NIFTY option contracts were found")
        return tuple(contracts)

    def get_option_chain(
        self,
        expiry: str,
        *,
        underlying_key: str = "NSE_INDEX|Nifty 50",
    ) -> OptionChainSnapshot:
        observed_at = datetime.now(timezone.utc)
        payload = self._get(
            "/v2/option/chain",
            {"instrument_key": underlying_key, "expiry_date": expiry},
        )
        rows = payload.get("data")
        if not isinstance(rows, list) or not rows:
            raise OptionsDataError("Upstox returned an empty option chain")
        quotes: dict[str, OptionQuote] = {}
        spots: list[float] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            spot = _number(row.get("underlying_spot_price"), "underlying_spot_price")
            spots.append(spot)
            row_expiry = str(row.get("expiry", ""))
            strike = _number(row.get("strike_price"), "strike_price")
            for field, option_type in (("call_options", "CE"), ("put_options", "PE")):
                option = row.get(field)
                if not isinstance(option, dict):
                    continue
                key = str(option.get("instrument_key", "")).strip()
                market = option.get("market_data")
                greeks = option.get("option_greeks")
                if not key.startswith("NSE_FO|") or not isinstance(market, dict) or not isinstance(greeks, dict):
                    continue
                try:
                    quote = OptionQuote(
                        instrument_key=key,
                        expiry=row_expiry,
                        strike_price=strike,
                        option_type=option_type,
                        underlying_spot_price=spot,
                        ltp=_number(market.get("ltp"), "ltp"),
                        bid_price=_number(market.get("bid_price"), "bid_price"),
                        ask_price=_number(market.get("ask_price"), "ask_price"),
                        bid_quantity=_integer(market.get("bid_qty"), "bid_qty"),
                        ask_quantity=_integer(market.get("ask_qty"), "ask_qty"),
                        volume=_integer(market.get("volume"), "volume"),
                        open_interest=_integer(market.get("oi"), "oi"),
                        delta=_number(greeks.get("delta"), "delta", allow_zero=True, allow_negative=True),
                        gamma=_number(greeks.get("gamma"), "gamma", allow_zero=True),
                        theta=_number(greeks.get("theta", 0.0), "theta", allow_zero=True, allow_negative=True),
                        vega=_number(greeks.get("vega"), "vega", allow_zero=True),
                        implied_volatility=_number(greeks.get("iv"), "iv", allow_zero=True),
                        observed_at=observed_at,
                    )
                except (TypeError, ValueError, OptionsDataError) as exc:
                    # Invalid instruments are ignored; the selector still fails closed
                    # if no contract satisfies all quality requirements.
                    continue
                if quote.bid_price > quote.ask_price:
                    continue
                quotes[key] = quote
        if not quotes or not spots:
            raise OptionsDataError("Option chain did not contain any valid two-sided contracts")
        spot = sum(spots) / len(spots)
        if max(spots) - min(spots) > max(1.0, spot * 0.0002):
            raise OptionsDataError("Underlying spot changed materially during option-chain retrieval")
        return OptionChainSnapshot(
            expiry=expiry,
            underlying_spot_price=spot,
            quotes=quotes,
            observed_at=observed_at,
        )

    def get_market_status(self, exchange: str = "NSE") -> str:
        if exchange not in {"NSE", "BSE", "MCX"}:
            raise ValueError("unsupported exchange")
        payload = self._get(f"/v2/market/status/{exchange}")
        data = payload.get("data")
        if not isinstance(data, dict) or data.get("exchange") != exchange:
            raise OptionsDataError("Upstox market-status response is invalid")
        return str(data.get("status", "UNKNOWN"))
