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
Official NIFTY 50 constituent list + Upstox instrument master
                         |
                  Instrument resolver
                         |
              Upstox Full Market Quotes V3
                         |
              Snapshot builder and gates
                         |
              Immutable shared snapshot
                    |         |
                 Bull       Bear
                    |         |
                    +----+----+
                         |
                       Judge
                         |
              BUY CALL / BUY PUT / WAIT
                         |
                Read-only dashboard
```

## Implemented so far
- Shared market snapshot and agent report data contracts.
- Fail-closed snapshot freshness and completeness checks.
- Deterministic Judge safety gates.
- Upstox read-only Full Market Quotes V3 client.
- Upstox V3 historical and intraday candle client for 1-, 5-, and 15-minute intervals, with timezone/OHLC validation.
- NIFTY 50 constituent CSV loader and Upstox NSE equity instrument-master resolver.
- Strict 15-minute index/constituent alignment analysis with breadth, strongest/weakest movers, and equal-weight average move (not index-weighted contribution).
- One-shot snapshot collection command.
- Upstox V3 WebSocket authorization, Protobuf decoding, and bounded reconnect loop (stream smoke test only; not yet integrated into snapshots).
- Unit tests and GitHub Actions test workflow.

## Not yet implemented
- Integration of WebSocket ticks into the shared snapshot builder and session state.
- Multi-instrument candle collection/orchestration and session-level storage.
- Verified official index weights for true weighted constituent contribution calculations.
- Index-weight contribution calculations.
- Bull and Bear LLM agents.
- Dashboard and end-to-end market-session testing.

## Local setup
Python 3.11+ recommended.

```bash
python -m venv .venv
# Windows:
.venv\\Scripts\\activate
# macOS/Linux:
source .venv/bin/activate

pip install -e ".[dev]"
pytest
```

Set `UPSTOX_ACCESS_TOKEN` in your local environment. Never paste it into chat or commit it to GitHub. Then run:

```bash
python -m nifty_ai_intelligence.collect_once
```

The command writes a local `snapshot_check.json` and exits with a non-zero status if required data is incomplete or fails freshness checks. It does not place orders.

## Data sources
- Upstox Full Market Quotes V3 for quotes.
- Upstox's official instrument master for instrument keys.
- NSE Indices' published NIFTY 50 constituent CSV for current index membership.

The first live run still needs a valid Upstox access token in the user's local environment. The collector and WebSocket have not yet been authenticated or tested against a live market session. Automated tests do not prove live broker connectivity.
