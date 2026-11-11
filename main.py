"""Dhan Cloud entry point for the paper-only NIFTY monitor.

Dhan Cloud replaces these documented global-variable placeholders at runtime.
No credentials are stored in the repository.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
SOURCE_DIR = PROJECT_ROOT / "src"
if SOURCE_DIR.is_dir():
    sys.path.insert(0, str(SOURCE_DIR))

# Dhan Cloud global variables (double-brace syntax is required by Dhan).
DHAN_CLIENT_ID = "{{CLIENT_ID}}"
DHAN_ACCESS_TOKEN = "{{ACCESS_TOKEN}}"


def main() -> int:
    if (
        not DHAN_CLIENT_ID
        or not DHAN_ACCESS_TOKEN
        or DHAN_CLIENT_ID.startswith("{{")
        or DHAN_ACCESS_TOKEN.startswith("{{")
    ):
        raise SystemExit(
            "Dhan Cloud did not inject CLIENT_ID and ACCESS_TOKEN. "
            "Configure the Dhan Cloud account global variables before running."
        )

    # First authenticated run is data-validation only. Keep the paper engine
    # disabled by the kill switch until feed, market-status and persistence
    # checks are independently approved.
    os.environ.setdefault("PAPER_TRADING_ENABLED", "true")
    os.environ["PAPER_KILL_SWITCH"] = "true"

    from nifty_ai_intelligence.dhan_live_monitor import run

    asyncio.run(run(client_id=DHAN_CLIENT_ID, access_token=DHAN_ACCESS_TOKEN))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
