"""Read-only DhanHQ option-chain and contract adapter for the paper engine."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import requests

from .dhan_instruments import DhanInstrument, load_dhan_master, resolve_nifty_option_contracts
from .options import OptionChainSnapshot, OptionContract, OptionQuote, OptionsDataError


class DhanOptionsClient:
    """Implements the existing paper engine's read-only option-data interface."""

    def __init__(self, client_id: str, access_token: str, *, session: requests.Session | None = None, timeout: int = 12):
        if not client_id.strip() or not access_token.strip():
            raise ValueError("DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN are required")
        self.client_id = client_id.strip()
        self._token = access_token.strip()
        self._session = session or requests.Session()
        self._timeout = timeout
        self._last_chain_request = 0.0
        self._master_cache: list[dict[str, str]] | None = None

    def _post(self, path: str, payload: dict[str, Any]) -> dict:
        response = self._session.post(
            f"https://api.dhan.co/v2{path}",
            json=payload,
            headers={"access-token": self._token, "client-id": self.client_id, "Content-Type": "application/json"},
            timeout=self._timeout,
        )
        if response.status_code in (401, 403):
            raise OptionsDataError("Dhan rejected the access token or required API entitlement")
        try:
            response.raise_for_status()
            result = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise OptionsDataError(f"Dhan market-data request failed ({type(exc).__name__})") from exc
        if not isinstance(result, dict) or result.get("status") not in {"success", "SUCCESS"}:
            raise OptionsDataError("Dhan returned an unsuccessful market-data response")
        return result

    def _master(self) -> list[dict[str, str]]:
        if self._master_cache is None:
            self._master_cache = load_dhan_master(self._session)
        return self._master_cache

    def get_option_contracts(self, underlying_key: str = "IDX_I|13", expiry_selector: str = "current_week") -> tuple[OptionContract, ...]:
        expiries = self._post("/optionchain/expirylist", {"UnderlyingScrip": int(underlying_key.split("|")[-1]), "UnderlyingSeg": "IDX_I"}).get("data")
        if not isinstance(expiries, list) or not expiries:
            raise OptionsDataError("Dhan returned no active NIFTY option expiries")
        today = datetime.now(timezone.utc).date()
        future = sorted(str(x) for x in expiries if str(x) >= today.isoformat())
        if not future:
            raise OptionsDataError("No future NIFTY option expiry is available")
        expiry = future[0] if expiry_selector == "current_week" else (future[1] if len(future) > 1 else future[0])
        contracts = resolve_nifty_option_contracts(self._master(), expiry=expiry)
        return tuple(OptionContract(
            instrument_key=f"{x.exchange_segment}|{x.security_id}",
            trading_symbol=x.symbol,
            expiry=x.expiry,
            strike_price=x.strike_price,
            option_type=x.option_type,
            lot_size=x.lot_size,
            tick_size=x.tick_size,
            freeze_quantity=0,
        ) for x in contracts)

    def get_option_chain(self, expiry: str, *, underlying_key: str = "IDX_I|13") -> OptionChainSnapshot:
        elapsed = time.monotonic() - self._last_chain_request
        if elapsed < 3.05:
            time.sleep(3.05 - elapsed)
        payload = self._post("/optionchain", {
            "UnderlyingScrip": int(underlying_key.split("|")[-1]),
            "UnderlyingSeg": "IDX_I",
            "Expiry": expiry,
        })
        self._last_chain_request = time.monotonic()
        data = payload.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("oc"), dict):
            raise OptionsDataError("Dhan option-chain response is missing strike data")
        observed = datetime.now(timezone.utc)
        spot = float(data.get("last_price", 0))
        if spot <= 0:
            raise OptionsDataError("Dhan option chain has invalid underlying LTP")
        contracts = {x.security_id: x for x in resolve_nifty_option_contracts(self._master(), expiry=expiry)}
        quotes = {}
        for strike_text, strike_data in data["oc"].items():
            strike = float(strike_text)
            for field, option_type in (("ce", "CE"), ("pe", "PE")):
                option = strike_data.get(field) if isinstance(strike_data, dict) else None
                if not isinstance(option, dict):
                    continue
                sid = str(option.get("security_id", ""))
                contract = contracts.get(sid)
                greeks = option.get("greeks") or {}
                if not contract:
                    continue
                try:
                    quote = OptionQuote(
                        instrument_key=f"NSE_FNO|{sid}",
                        expiry=expiry,
                        strike_price=strike,
                        option_type=option_type,
                        underlying_spot_price=spot,
                        ltp=float(option.get("last_price", 0)),
                        bid_price=float(option.get("top_bid_price", 0)),
                        ask_price=float(option.get("top_ask_price", 0)),
                        bid_quantity=int(option.get("top_bid_quantity", 0)),
                        ask_quantity=int(option.get("top_ask_quantity", 0)),
                        volume=int(option.get("volume", 0)),
                        open_interest=int(option.get("oi", 0)),
                        delta=float(greeks.get("delta", 0)),
                        gamma=float(greeks.get("gamma", 0)),
                        theta=float(greeks.get("theta", 0)),
                        vega=float(greeks.get("vega", 0)),
                        implied_volatility=float(option.get("implied_volatility", 0)),
                        observed_at=observed,
                    )
                except (TypeError, ValueError):
                    continue
                if quote.ltp > 0 and quote.bid_price > 0 and quote.ask_price >= quote.bid_price:
                    quotes[quote.instrument_key] = quote
        if not quotes:
            raise OptionsDataError("Dhan option chain contains no valid two-sided option quotes")
        return OptionChainSnapshot(expiry, spot, quotes, observed)

    def get_market_status(self, exchange: str = "NSE") -> str:
        # Dhan does not expose a directly equivalent public exchange-status API here.
        # Fail closed outside regular NSE hours; market holidays remain a known limitation.
        if exchange != "NSE":
            return "UNKNOWN"
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("Asia/Kolkata"))
        if now.weekday() < 5 and (now.hour, now.minute) >= (9, 15) and (now.hour, now.minute) < (15, 30):
            return "NORMAL_OPEN"
        return "CLOSED"
