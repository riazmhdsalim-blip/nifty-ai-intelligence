"""One-shot read-only Upstox snapshot collection for local smoke testing."""
from __future__ import annotations

import json
import os
from pathlib import Path

import requests

from .instruments import resolve_nifty50_instruments
from .snapshot import build_market_snapshot
from .upstox import UpstoxMarketDataClient
from .validation import validate_snapshot


def main() -> int:
    token = os.getenv("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        raise SystemExit("Set UPSTOX_ACCESS_TOKEN in your local environment; never paste it into chat or GitHub.")
    base_url = os.getenv("UPSTOX_API_BASE_URL", "https://api.upstox.com")
    instruments = resolve_nifty50_instruments()
    client = UpstoxMarketDataClient(token, base_url=base_url)
    quotes = client.get_full_market_quotes(instruments.all_quote_keys)
    snapshot = build_market_snapshot(quotes, instruments)
    errors = validate_snapshot(snapshot)
    output = {
        "snapshot_id": snapshot.snapshot_id,
        "created_at": snapshot.created_at.isoformat(),
        "market": snapshot.market,
        "index": {
            "instrument_key": snapshot.index_quote.instrument_key,
            "last_price": snapshot.index_quote.last_price,
            "previous_close": snapshot.index_quote.previous_close,
        },
        "india_vix": snapshot.india_vix,
        "constituents_received": len(snapshot.constituent_quotes),
        "required_data_complete": snapshot.required_data_complete,
        "data_quality_notes": list(snapshot.data_quality_notes),
        "validation_errors": list(errors),
    }
    Path("snapshot_check.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(json.dumps(output, indent=2))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
