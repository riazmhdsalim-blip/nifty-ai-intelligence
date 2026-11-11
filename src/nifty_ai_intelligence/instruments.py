"""Resolve NIFTY 50 constituents against Upstox's official instrument master."""
from __future__ import annotations

import csv
import gzip
import io
import json
from dataclasses import dataclass
from typing import Any

import requests

UPSTOX_MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"
NIFTY50_CSV_URL = "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv"


class InstrumentResolutionError(RuntimeError):
    """Raised when the official constituent list cannot be resolved safely."""


@dataclass(frozen=True)
class InstrumentSet:
    index_key: str
    vix_key: str
    constituent_keys: tuple[str, ...]
    symbols: tuple[str, ...]

    @property
    def all_quote_keys(self) -> tuple[str, ...]:
        return (self.index_key, self.vix_key, *self.constituent_keys)


def _get(session: requests.Session, url: str, *, timeout: int = 20) -> requests.Response:
    response = session.get(url, timeout=timeout, headers={"User-Agent": "NiftyAIIntelligence/0.2"})
    response.raise_for_status()
    return response


def load_nifty50_symbols(session: requests.Session, url: str = NIFTY50_CSV_URL) -> tuple[str, ...]:
    """Load current constituent symbols from NSE Indices' published CSV."""
    response = _get(session, url)
    text = response.content.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise InstrumentResolutionError("NIFTY 50 constituent CSV has no header")
    symbol_column = next((name for name in reader.fieldnames if name and name.strip().lower() == "symbol"), None)
    if not symbol_column:
        raise InstrumentResolutionError("NIFTY 50 constituent CSV has no Symbol column")
    symbols = tuple(sorted({row[symbol_column].strip().upper() for row in reader if row.get(symbol_column, "").strip()}))
    if len(symbols) != 50:
        raise InstrumentResolutionError(f"Expected exactly 50 NIFTY 50 constituents; received {len(symbols)}")
    return symbols


def load_upstox_equity_master(session: requests.Session, url: str = UPSTOX_MASTER_URL) -> dict[str, str]:
    """Return NSE equity trading symbol -> persistent Upstox instrument_key."""
    response = _get(session, url)
    payload = response.content
    try:
        payload = gzip.decompress(payload)
    except OSError:
        # Some HTTP clients/servers transparently decompress gzip responses.
        pass
    try:
        rows: Any = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InstrumentResolutionError("Upstox instrument master was not valid UTF-8 JSON") from exc
    if not isinstance(rows, list):
        raise InstrumentResolutionError("Upstox instrument master was not a JSON array")
    mapping: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("segment") != "NSE_EQ" or row.get("instrument_type") != "EQ":
            continue
        symbol = str(row.get("trading_symbol", "")).strip().upper()
        key = str(row.get("instrument_key", "")).strip()
        if symbol and key.startswith("NSE_EQ|"):
            mapping[symbol] = key
    if not mapping:
        raise InstrumentResolutionError("No NSE_EQ equity instruments found in Upstox master")
    return mapping


def resolve_nifty50_instruments(
    session: requests.Session | None = None,
    *,
    constituents_url: str = NIFTY50_CSV_URL,
    master_url: str = UPSTOX_MASTER_URL,
) -> InstrumentSet:
    client = session or requests.Session()
    symbols = load_nifty50_symbols(client, constituents_url)
    master = load_upstox_equity_master(client, master_url)
    missing = sorted(set(symbols) - set(master))
    if missing:
        raise InstrumentResolutionError("Missing Upstox instrument keys for: " + ", ".join(missing))
    keys = tuple(master[symbol] for symbol in symbols)
    if len(set(keys)) != 50:
        raise InstrumentResolutionError("Resolved constituent instrument keys are not unique")
    return InstrumentSet(
        index_key="NSE_INDEX|Nifty 50",
        vix_key="NSE_INDEX|India VIX",
        constituent_keys=keys,
        symbols=symbols,
    )
