"""Resolve NIFTY 50 and option instruments using Dhan's official scrip master."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date
from typing import Any

from .dhan_http import DhanHTTPSession

DHAN_MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"
NIFTY50_CSV_URL = "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv"


class DhanInstrumentError(RuntimeError):
    """Raised when official instrument data cannot be resolved safely."""


@dataclass(frozen=True)
class DhanInstrument:
    exchange_segment: str
    security_id: str
    symbol: str
    instrument_type: str = ""
    expiry: str = ""
    strike_price: float = 0.0
    option_type: str = ""
    lot_size: int = 0
    tick_size: float = 0.05


@dataclass(frozen=True)
class DhanInstrumentSet:
    index: DhanInstrument
    vix: DhanInstrument
    constituents: tuple[DhanInstrument, ...]

    @property
    def index_key(self) -> str:
        return f"{self.index.exchange_segment}|{self.index.security_id}"

    @property
    def vix_key(self) -> str:
        return f"{self.vix.exchange_segment}|{self.vix.security_id}"

    @property
    def constituent_keys(self) -> tuple[str, ...]:
        return tuple(f"{x.exchange_segment}|{x.security_id}" for x in self.constituents)

    @property
    def symbols(self) -> tuple[str, ...]:
        return tuple(x.symbol for x in self.constituents)

    @property
    def all_instruments(self) -> tuple[DhanInstrument, ...]:
        return (self.index, self.vix, *self.constituents)

    @property
    def all_quote_keys(self) -> tuple[str, ...]:
        return tuple(f"{x.exchange_segment}|{x.security_id}" for x in self.all_instruments)


def _get_text(session: Any, url: str, timeout: int = 30) -> str:
    response = session.get(url, timeout=timeout, headers={"User-Agent": "NiftyAIIntelligence/0.3"})
    response.raise_for_status()
    return response.content.decode("utf-8-sig")


def _rows(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise DhanInstrumentError("Dhan scrip master has no CSV header")
    return [{str(k).strip(): str(v or "").strip() for k, v in row.items()} for row in reader]


def _first(row: dict[str, str], *names: str) -> str:
    for name in names:
        value = row.get(name, "").strip()
        if value:
            return value
    return ""


def load_dhan_master(session: Any | None = None, url: str = DHAN_MASTER_URL) -> list[dict[str, str]]:
    client = session or DhanHTTPSession()
    rows = _rows(_get_text(client, url))
    if not any(_first(r, "SEM_SMST_SECURITY_ID", "SECURITY_ID") for r in rows):
        raise DhanInstrumentError("Dhan master does not contain a recognised Security ID column")
    return rows


def resolve_nifty50_instruments(
    session: Any | None = None,
    *,
    master_url: str = DHAN_MASTER_URL,
    constituents_url: str = NIFTY50_CSV_URL,
) -> DhanInstrumentSet:
    client = session or DhanHTTPSession()
    master = load_dhan_master(client, master_url)
    symbols = _rows(_get_text(client, constituents_url))
    constituent_symbols = {
        _first(r, "Symbol", "SYMBOL").upper()
        for r in symbols
        if _first(r, "Symbol", "SYMBOL")
    }
    if len(constituent_symbols) != 50:
        raise DhanInstrumentError(f"Expected 50 NIFTY constituents; received {len(constituent_symbols)}")

    def matching_constituent_symbol(row: dict[str, str]) -> str:
        # Prefer Dhan's exchange trading symbol. SM_SYMBOL_NAME is a separate
        # descriptive field and can differ from the tradable symbol in the
        # current master. Keep matching exact; only remove a recognised NSE
        # series suffix when that produces an exact NIFTY constituent symbol.
        for field in (
            "SEM_TRADING_SYMBOL",
            "SM_SYMBOL_NAME",
            "SYMBOL_NAME",
            "SEM_CUSTOM_SYMBOL",
            "DISPLAY_NAME",
        ):
            raw = row.get(field, "").strip().upper()
            if not raw:
                continue
            if raw in constituent_symbols:
                return raw
            for suffix in ("-EQ", "-BE", "-BZ", "-SM", "-ST", "-SZ"):
                if raw.endswith(suffix):
                    base = raw[:-len(suffix)].strip()
                    if base in constituent_symbols:
                        return base
        return ""

    equity: dict[str, DhanInstrument] = {}
    index_rows: list[dict[str, str]] = []
    eligible_equity_rows = 0
    for row in master:
        exchange = _first(row, "SEM_EXM_EXCH_ID", "EXCH_ID").upper()
        segment = _first(row, "SEM_SEGMENT", "SEGMENT").upper()
        instrument = _first(row, "SEM_INSTRUMENT_NAME", "INSTRUMENT").upper()
        security_id = _first(row, "SEM_SMST_SECURITY_ID", "SECURITY_ID")
        if not security_id:
            continue
        if exchange == "NSE" and segment == "E" and instrument == "EQUITY":
            eligible_equity_rows += 1
            symbol = matching_constituent_symbol(row)
            if symbol:
                resolved = DhanInstrument("NSE_EQ", security_id, symbol, instrument)
                previous = equity.get(symbol)
                if previous and previous.security_id != security_id:
                    # Multiple cash series/rows for one symbol are ambiguous.
                    # Prefer the primary EQ series only; never guess between IDs.
                    series = _first(row, "SEM_SERIES", "SERIES").upper()
                    if series == "EQ":
                        equity[symbol] = resolved
                else:
                    equity[symbol] = resolved
        if segment == "I" or instrument == "INDEX":
            index_rows.append(row)

    missing = sorted(constituent_symbols - set(equity))
    if missing:
        sample = []
        for row in master:
            if (
                _first(row, "SEM_EXM_EXCH_ID", "EXCH_ID").upper() == "NSE"
                and _first(row, "SEM_SEGMENT", "SEGMENT").upper() == "E"
                and _first(row, "SEM_INSTRUMENT_NAME", "INSTRUMENT").upper() == "EQUITY"
            ):
                sample.append({
                    "trading_symbol": _first(row, "SEM_TRADING_SYMBOL"),
                    "symbol_name": _first(row, "SM_SYMBOL_NAME"),
                    "series": _first(row, "SEM_SERIES"),
                })
                if len(sample) == 5:
                    break
        raise DhanInstrumentError(
            "Missing Dhan NSE equity IDs: " + ", ".join(missing)
            + f" (eligible NSE equity rows={eligible_equity_rows}; "
            + f"sample trading-symbol rows={sample})"
        )

    def find_index(label: str, aliases: set[str]) -> DhanInstrument:
        # Index names overlap (for example NIFTY, BANK NIFTY and FINNIFTY).
        # Resolve only exact symbol/display-name aliases; substring matching is unsafe.
        matches: dict[str, DhanInstrument] = {}
        for row in index_rows:
            symbol = _first(row, "SM_SYMBOL_NAME", "SYMBOL_NAME").upper()
            display = _first(row, "SEM_CUSTOM_SYMBOL", "DISPLAY_NAME").upper()
            if symbol in aliases or display in aliases:
                sid = _first(row, "SEM_SMST_SECURITY_ID", "SECURITY_ID")
                if sid:
                    matches[sid] = DhanInstrument("IDX_I", sid, label, "INDEX")
        if len(matches) != 1:
            raise DhanInstrumentError(
                f"Could not uniquely resolve {label} index from Dhan master using exact aliases"
            )
        return next(iter(matches.values()))

    return DhanInstrumentSet(
        index=find_index("NIFTY 50", {"NIFTY", "NIFTY 50", "NIFTY50"}),
        vix=find_index("INDIA VIX", {"INDIA VIX", "INDIAVIX"}),
        constituents=tuple(equity[s] for s in sorted(constituent_symbols)),
    )


def resolve_nifty_option_contracts(
    rows: list[dict[str, str]],
    *,
    expiry: str,
) -> tuple[DhanInstrument, ...]:
    try:
        requested = date.fromisoformat(expiry)
    except ValueError as exc:
        raise ValueError("expiry must be YYYY-MM-DD") from exc
    result = []
    for row in rows:
        exchange = _first(row, "SEM_EXM_EXCH_ID", "EXCH_ID").upper()
        segment = _first(row, "SEM_SEGMENT", "SEGMENT").upper()
        instrument = _first(row, "SEM_INSTRUMENT_NAME", "INSTRUMENT").upper()
        underlying = _first(row, "UNDERLYING_SYMBOL", "SEM_TRADING_SYMBOL").upper()
        expiry_raw = _first(row, "SEM_EXPIRY_DATE", "SM_EXPIRY_DATE")
        option_type = _first(row, "SEM_OPTION_TYPE", "OPTION_TYPE").upper()
        if exchange != "NSE" or segment != "D" or instrument != "OPTIDX":
            continue
        contract_symbol = _first(row, "SEM_CUSTOM_SYMBOL", "DISPLAY_NAME", "SEM_TRADING_SYMBOL", "SYMBOL_NAME").upper()
        if underlying:
            if underlying != "NIFTY":
                continue
        elif not contract_symbol.startswith("NIFTY "):
            continue
        if not expiry_raw:
            continue
        try:
            row_expiry = date.fromisoformat(expiry_raw[:10])
        except ValueError:
            continue
        if row_expiry != requested or option_type not in {"CE", "PE"}:
            continue
        security_id = _first(row, "SEM_SMST_SECURITY_ID", "SECURITY_ID")
        lot = _first(row, "SEM_LOT_UNITS", "LOT_SIZE")
        tick = _first(row, "SEM_TICK_SIZE", "TICK_SIZE")
        strike = _first(row, "SEM_STRIKE_PRICE", "STRIKE_PRICE")
        if not security_id or not lot or not strike:
            continue
        result.append(DhanInstrument(
            "NSE_FNO", security_id,
            _first(row, "SEM_CUSTOM_SYMBOL", "DISPLAY_NAME", "SEM_TRADING_SYMBOL", "SYMBOL_NAME"),
            "OPTIDX", expiry, float(strike), option_type, int(float(lot)),
            float(tick or 0.05),
        ))
    if not result:
        raise DhanInstrumentError(f"No NIFTY option contracts found for expiry {expiry}")
    return tuple(result)
