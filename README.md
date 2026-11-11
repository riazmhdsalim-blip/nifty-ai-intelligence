# NIFTY AI Intelligence

A read-only NIFTY 50 market-intelligence system with three independent roles:

- **Bull Agent** builds the strongest evidence-based bullish case.
- **Bear Agent** independently challenges it and builds the bearish case.
- **Judge Agent** verifies both reports against the exact same market snapshot and returns **BUY CALL**, **BUY PUT**, or **WAIT**.

## Safety and scope
- Initial system is **read-only**. No order placement, modification, or cancellation.
- No broker execution module is included.
- Never commit API keys, access tokens, OAuth codes, passwords, or account data.
- Missing, stale, inconsistent, or incomplete required data must force **WAIT**.
- Bull and Bear receive the same immutable, timestamped snapshot.
- A directional NIFTY view alone does not establish that an option trade is suitable; premium, liquidity, volatility, and risk checks are separate.

## Architecture
```
Upstox market data
       |
Data ingestion and normalization
       |
Validation and freshness gates
       |
Immutable shared Market Snapshot
       |                  |
   Bull Agent          Bear Agent
       |                  |
       +--------+---------+
                |
            Judge Agent
                |
       BUY CALL / BUY PUT / WAIT
                |
       Read-only dashboard
```

## Build sequence
1. Data contracts and validation.
2. Upstox read-only market-data adapter.
3. NIFTY 50 snapshot builder and constituent coverage.
4. Bull and Bear structured analysis.
5. Judge protocol and mandatory WAIT gates.
6. Dashboard, integration tests, and simulation evaluation.

## Current status
Initial software scaffold and safety gates are being established. The Upstox live connection and AI agents are **not yet implemented**. This repository does not produce live market verdicts yet.

## Local setup
Python 3.11+ recommended.
```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

Use a local untracked `.env` file for credentials. Never commit secrets. Existing public projects may inform architecture, but their order-execution code is not imported into this read-only system.
