# NIFTY AI Intelligence

An autonomous NIFTY 50 trading-agent foundation, built in independently testable stages. The intended live decision chain is:

- **Bull Agent** builds the strongest evidence-based bullish case.
- **Bear Agent** independently challenges it and builds the bearish case.
- **Judge Agent** evaluates both against the exact same immutable market snapshot and returns **BUY CALL**, **BUY PUT**, or **WAIT**.
- **Independent Risk Engine** can veto any directional Judge verdict.
- **Execution and position-management services** will only be added after the data, risk, and paper-trading stages are verified and separately authorised.

## Safety and scope
- Current repository remains **read-only**. No order placement, modification, or cancellation is implemented.
- The risk module is a pre-trade permission gate only; it is not a broker adapter and does not execute orders.
- No broker execution module is included.
- Never commit API keys, access tokens, OAuth codes, passwords, or account data.
- Missing, stale, inconsistent, or incomplete required data must force **WAIT**.
- Bull and Bear receive the same immutable, timestamped snapshot.
- A directional NIFTY view alone does not establish that an option trade is suitable; contract identity, premium, liquidity, volatility, and risk checks are separate.
- At the eventual authorised live stage, the Judge will make trade-direction decisions without per-trade manual approval. The risk engine retains independent veto authority and emergency shutdown must override all agents.

## Architecture
```
Official NIFTY constituents + Upstox instrument master
                         |
              Quote / candle ingestion
                         |
           Validation + immutable snapshot
                         |
                  +------+------+
                  |             |
                Bull           Bear
                  |             |
                  +------+------+
                         |
                       Judge
                         |
              BUY CALL / BUY PUT / WAIT
                         |
               Contract suitability
                         |
              Independent Risk Engine
                         |
              Execution (future stage)
                         |
          Position management + audit log
```

## Implemented so far
- Shared market snapshot and agent report data contracts.
- Fail-closed snapshot freshness and completeness checks.
- Deterministic Judge safety gates.
- Independent pre-trade risk gate: Judge verdict/side matching, data health, broker health, market session, kill switch, position count, quantity, premium, order value, protective stop, estimated loss, and cumulative daily loss budget.
- SQLite WAL-backed append-only event journal with correlation IDs, duplicate-event rejection, and restart-readable history (not yet connected to a live execution loop).
- Upstox read-only Full Market Quotes V3 client.
- Upstox V3 historical and intraday candle client for 1-, 5-, and 15-minute intervals, with timezone/OHLC validation.
- NIFTY 50 constituent CSV loader and Upstox NSE equity instrument-master resolver.
- Strict 15-minute index/constituent alignment analysis with breadth, strongest/weakest movers, and equal-weight average move (not index-weighted contribution).
- One-shot snapshot collection command.
- Upstox V3 WebSocket authorization, Protobuf decoding, and bounded reconnect loop with stable-connection retry accounting.
- Live feed cache that builds a shared immutable quote snapshot only when all 52 required instruments have fresh provider-timestamped updates.
- Read-only live monitor that journals feed-health events and complete snapshots to a local SQLite database; local runtime databases are excluded from Git.
- Unit tests and GitHub Actions test workflow.

## Not yet implemented
- Long-running live market-session supervisor, heartbeat/market-status handling, and session state orchestration.
- Multi-instrument candle collection/orchestration and session-level storage.
- Verified official index weights for true weighted constituent contribution calculations.
- Bull and Bear LLM agents and an independent evidence-grounded Judge.
- Broker contract discovery and option-chain suitability checks.
- Persistent position/order state, execution adapter, broker order reconciliation, stop/target management, full restart recovery, alerts, and operational emergency controls.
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

Set `UPSTOX_ACCESS_TOKEN` in your local environment. Never paste it into chat or commit it to GitHub. For a continuous read-only WebSocket session, run:

```bash
python -m nifty_ai_intelligence.live_monitor
```

The monitor writes durable feed events and validated market snapshots to `.data/agent_events.sqlite3`. It prints `SNAPSHOT_READY` only when the index, VIX, and all 50 constituents have valid, fresh provider timestamps. It does not place orders. For a one-shot REST quote check instead, run `python -m nifty_ai_intelligence.collect_once`.

## Data sources
- Upstox Full Market Quotes V3 for quotes.
- Upstox's official instrument master for instrument keys.
- NSE Indices' published NIFTY 50 constituent CSV for current index membership.

The first live run still needs a valid Upstox access token in the user's local environment. The collector and WebSocket have not yet been authenticated or tested against a live market session. Automated tests do not prove live broker connectivity.
