# NIFTY AI Intelligence

An independently testable NIFTY 50 autonomous-agent foundation.

The implemented decision chain is **Bull Agent -> Bear Agent -> Judge Agent -> option contract suitability -> independent Risk Engine -> paper order -> paper position management**. Live broker order execution is a separate, disabled future stage.

## Safety and scope

- The market-data connector is read-only. Automated simulated paper orders and positions are implemented; no broker order placement, modification, or cancellation is enabled.
- The Judge chooses BUY CALL, BUY PUT, or WAIT from both independent cases using the same immutable, timestamped market snapshot.
- The independent Risk Engine can veto any directional decision.
- Missing, stale, inconsistent, or incomplete required data must force WAIT.
- A directional NIFTY view alone does not establish that an option contract is suitable.
- Never commit API keys, API secrets, access tokens, OAuth codes, passwords, or account data.
- Paper trading runs automatically from each validated Judge decision. The Risk Engine and persistent paper kill switch retain independent veto authority.

## Implemented

- Shared market snapshot and agent report data contracts, fail-closed validation, and deterministic Judge safety gates.
- Independent pre-trade risk gate.
- SQLite WAL-backed append-only event journal.
- Upstox read-only Full Market Quotes V3 and historical/intraday candle clients.
- NIFTY 50 constituent and Upstox instrument-master resolution.
- Strict 15-minute index/constituent alignment analysis (equal-weight average move, not index-weighted contribution).
- Upstox V3 WebSocket authorization, Protobuf decoding, bounded reconnect, live 52-instrument snapshot builder, and read-only monitor.
- Cloud-scheduled 15-minute candle monitor that queries NIFTY plus all 50 constituents, ignores unfinished candles, and requires one recent common completed timestamp before analysis.
- Live Bull/Bear/Judge pipeline now requires the same fresh aligned 15-minute analysis and the quote snapshot to point in the same direction; missing, stale, or opposing evidence forces WAIT.
- Deterministic Bull and Bear research agents that calculate NIFTY's move from previous close, 50-stock breadth, and equal-weight constituent average from the same validated snapshot.
- Judge orchestration that emits BUY CALL, BUY PUT, or WAIT, validates each agent's mandate/evidence/invalidation, and fails closed on conflicts. Agent reports, opposing evidence, and Judge decisions are journalled with their source snapshot.
- Read-only Upstox option-contract, option-chain, and exchange-status clients for NIFTY derivatives. Contract selection checks expiry, CE/PE, delta, displayed depth, volume, OI, bid/ask spread, and NIFTY spot consistency.
- Automated **PAPER_ONLY** options simulator connected to every validated Judge decision. It sizes in whole lots, applies the independent risk gate, simulates buy fills at ask plus slippage and exits at bid minus slippage, and rounds fills to contract tick size.
- Persistent paper-position lifecycle: open, mark, stop-loss, target, maximum-holding-time and session-end exit events. SQLite recovery rebuilds open positions after a process restart.
- Daily paper limits, one-position cap, max trades/day, re-entry cooldown, and persistent admin kill switch. Authenticated portfolio status and trade-history endpoints are available; the paper engine makes zero broker-order calls.
- Strict historical CSV dataset validator requiring NIFTY plus all 50 constituents at every timestamp, with a constant prior-session close per instrument.
- Upstox historical downloader for 15-minute candles and prior daily closes, using bounded concurrency and 28-day request windows; output is atomically written and revalidated.
- Next-bar-open, same-session NIFTY directional spot-proxy backtester with 1-, 2-, and 4-bar horizons, win rate, average/median return, profit factor, and favourable/adverse excursion statistics.
- 70/30 chronological walk-forward split and 32-candidate threshold calibration on training sessions only, with a minimum training sample gate.
- Authenticated cloud endpoint to download up to 31 calendar days of history and run the walk-forward report without a local workstation.
- Cloud HTTP service with health/readiness endpoints.
- Upstox semi-automated daily token approval request and notifier webhook. Approved tokens are held in process memory only and are never written to SQLite or Git.
- Docker image, Render deployment blueprint, and token-validation tests.

## Not yet implemented

- Market-holiday-aware scheduling and full operational alerting.
- A real Upstox historical-data backtest has not yet been run; that requires activated cloud hosting and a user-approved daily Upstox token.
- Validation of calibrated thresholds across multiple independent walk-forward windows and market regimes; official index-weighted constituent contribution calculations.
- LLM-powered Bull and Bear reasoning and an LLM-supported evidence-grounded Judge. The current agent layer is intentionally deterministic and provider-neutral; no LLM API has been selected or connected.
- Validation of contract-selection filters and paper-execution assumptions across live market sessions and varied volatility regimes.
- Real broker order execution, exchange-confirmed order reconciliation, live stop/target management, and production recovery remain separate, unimplemented and disabled.
- Dashboard and end-to-end live market-session verification.

## Current agent baseline and limitations

The first Bull/Bear implementation is a transparent rule-based baseline, not a language-model agent. It uses these initial defaults: NIFTY move of at least 0.10% from previous close, equal-weight average stock move of at least 0.05% in the same direction, and at least 60% of the 50 constituents advancing or declining. The Judge's initial rule-strength gate is 65/100. The score is **not a probability, expected return, or win-rate estimate**. These thresholds are engineering defaults only; historical validation and paper-trading calibration are required before they can be treated as decision rules.

The Bull/Bear direction agents analyse current quotes against previous close and require confirmation from a completed, timestamp-aligned 15-minute candle across NIFTY and all 50 constituents. Option suitability is handled separately by the paper layer using option-chain data, Greeks, displayed depth and liquidity filters. Broader intraday structure, volatility-surface modelling, event/news context, and historically validated option-selection rules are not yet implemented. A BUY CALL/BUY PUT output remains a research verdict until the paper risk gate accepts a specific contract.

## Historical backtesting: method and limits

The cloud backtest uses one row per 15-minute candle for the NIFTY 50 index and each of its 50 constituents. The prior trading-session close is attached to every instrument row. A timestamp is rejected unless all 51 instruments are present exactly once and share the same interval. It currently applies the constituent list available at download time to the entire selected historical window. A window crossing a NIFTY rebalance can therefore contain survivorship/reconstitution bias; this is not a point-in-time historical index-universe backtest.

Signals are evaluated only after a 15-minute bar is complete. A directional NIFTY proxy entry is simulated at the **next bar open**, with exits after 1, 2, or 4 bars. Trades are never carried overnight. Threshold calibration uses the first 70% of chronological trading sessions and scores the later 30% as an untouched holdout. The calibration grid contains 32 initial threshold combinations and requires at least 30 training trades for a candidate to qualify.

These are **underlying-index direction tests, not options backtests**. They do not model option premiums, expiry, strike selection, implied volatility, Greeks, bid/ask spread, brokerage, taxes, slippage, position sizing, or simultaneous position/capital constraints. Results must not be interpreted as expected option returns or live profitability. The initial threshold grid is research-only and requires testing across more than one market period.

Upstox documents 15-minute historical candles from January 2022, with a maximum one-month retrieval window for 1–15 minute intervals. Requests are split into 28-day windows: [Upstox Historical Candle V3 documentation](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/).

### Cloud backtest trigger (after deployment)

A valid, approved Upstox access token must be active with at least 30 minutes remaining. The authenticated endpoint accepts a JSON body with `start_date` and `end_date`, spanning no more than 31 calendar days and not earlier than January 2022:

- `POST /admin/backtest` with header `X-Admin-Secret` set to the separate private `NIFTY_ADMIN_SECRET` stored in Render.
- `GET /admin/backtest/status` with the same admin header to retrieve progress and the completed walk-forward result.

The separate `NIFTY_ADMIN_SECRET` is sent in the admin header, not in the URL; never reuse the Upstox notifier secret for admin access. The endpoint only downloads candles and records research results; it cannot place orders. The cloud service is still **not activated**, so no market-history data has been downloaded or backtested yet.

## Cloud operation (prepared, not activated)

The cloud service is designed to run without your laptop. On weekdays, it requests an Upstox token at **08:40 India time**. Upstox sends an approval notification in its app and by WhatsApp. After you approve, Upstox posts the token to the configured notifier URL. The service starts the live feed, 15-minute analysis and paper-trading loop, then stops them when the token expires. The paper engine never calls Upstox order-placement, modification or cancellation endpoints.

This is **semi-automated authentication**, not automatic credential bypass: Upstox requires the account holder to approve token generation. Its documented token expiry is 03:30 AM the following day.

Before activation:

1. Create the cloud service from `render.yaml` in Render. It selects a paid Starter web service and a 1 GB persistent disk.
2. Add `UPSTOX_CLIENT_ID`, `UPSTOX_CLIENT_SECRET`, a strong random `UPSTOX_WEBHOOK_SECRET`, and a separate strong random `NIFTY_ADMIN_SECRET` as Render secrets. Do not put them in GitHub or this repository.
3. Configure the Upstox Developer App's notifier URL as `https://YOUR-SERVICE-DOMAIN/upstox/notifier/YOUR-WEBHOOK-SECRET`.
4. Confirm the service health endpoint is working, then approve the daily Upstox token request from the Upstox app/WhatsApp notification.

The webhook secret is part of the URL. Keep it private. The service validates the configured application ID and daily token timestamps. It does not persist the access token.

**No Render service has been created, no credentials have been added, and no money has been spent.** Render's current published compute price for the selected Starter tier is $7/month; a 1 GB persistent disk adds $0.25/month, before taxes or excess bandwidth. Review the current billable amount before deployment.

## Automated paper trading

Paper mode is enabled by default in the prepared cloud configuration. It is a simulator, not a broker connection:

- BUY CALL/BUY PUT is mapped to an option of the matching type and expiry. Candidate contracts must have absolute delta 0.55–0.75, sufficient displayed bid/ask depth, minimum volume/OI, and spread no wider than 3%.
- The contract is sized in whole lots. The default is one lot, with a maximum simulated order value of ₹15,000 and maximum daily loss budget of ₹15,000.
- Entry is simulated at the displayed ask plus 10 bps slippage; exit is simulated at the displayed bid minus 10 bps slippage. Prices are rounded to the contract tick size after converting Upstox's F&O tick-size value from paise to rupees (raw `5` becomes ₹0.05).
- Initial paper stop is 20% below entry and target is 35% above entry. The engine also exits after 90 minutes or at 15:20 IST where a fresh market bid is available.
- One open position is permitted at a time and at most three entries per day, with a 15-minute re-entry cooldown. All settings are configurable through `PAPER_*` environment variables.
- Option quotes are REST snapshots stamped at receipt time because the option-chain response does not provide a per-contract exchange timestamp. Entries and exits require NSE `NORMAL_OPEN` and two-sided quotes; no fill is fabricated while the market is closed.
- Open positions, marks, fills, exits, risk rejections, and the kill-switch state are journalled. The state is reconstructed after process restart.

Authenticated operations (use `X-Admin-Secret: NIFTY_ADMIN_SECRET`):
- `GET /admin/paper/status` — open positions, entry count, daily P&L and kill-switch state.
- `GET /admin/paper/trades?limit=100` — recent paper trade history.
- `POST /admin/paper/kill-switch` with JSON `{"active":true}` or `{"active":false}` — block or restore new paper entries. Existing positions continue to be monitored for exits.

The initial limits are simulator defaults, not a personalised risk recommendation. No orders are sent to Upstox. Live broker execution remains unimplemented and disabled.

Option data uses the official [Upstox Option Contracts API](https://upstox.com/developer/api-documentation/get-option-contracts/), [Put/Call Option Chain API](https://upstox.com/developer/api-documentation/get-pc-option-chain/), and [Exchange Status API](https://upstox.com/developer/api-documentation/get-market-status/).

## Local development

Python 3.11+ is recommended.

```bash
python -m venv .venv
# Windows:
.venv\\Scripts\\activate
# macOS/Linux:
source .venv/bin/activate

pip install -e ".[dev]"
pytest
```

For a local read-only WebSocket session, set `UPSTOX_ACCESS_TOKEN` in your local environment and run:

```bash
python -m nifty_ai_intelligence.live_monitor
```

The monitor writes feed-health events, validated snapshots, Judge decisions, and paper-position events to `.data/agent_events.sqlite3`. It prints `SNAPSHOT_READY` only when the index, VIX, and all 50 constituents have valid, fresh provider timestamps. Paper positions are simulated only; it does not place broker orders. A one-shot REST quote check is available with `python -m nifty_ai_intelligence.collect_once`.

## Data sources

- Upstox Full Market Quotes V3 for quotes.
- Upstox's official instrument master for instrument keys.
- NSE Indices' published NIFTY 50 constituent CSV for current index membership.

The collector and WebSocket have not yet been authenticated against a live market session. Automated tests do not prove live broker connectivity.


## Dhan Cloud migration

The `dhan-cloud-migration` branch adds read-only Dhan market-data adapters and a separate paper-only strategy monitor while preserving the existing Upstox application on `main`. The Dhan Cloud package entrypoint is `main.py`; its dependencies are listed in `requirements.txt`. Dhan Cloud account credentials are injected through its documented `{{CLIENT_ID}}` and `{{ACCESS_TOKEN}}` placeholders. The launcher forces the paper kill switch on for the first authenticated data-validation run.

The Dhan branch is not production-ready for paper entries yet: its exchange-status adapter intentionally returns `UNKNOWN`, and Dhan Cloud persistence/restart recovery has not been validated against a durable external event store. The WebSocket streams the 50 NSE cash constituents; NIFTY and India VIX are fetched through Dhan's documented `IDX_I` Market Quote OHLC REST endpoint because the v2 WebSocket Index Packet layout is undocumented. The REST snapshot is timestamped on receipt and remains subject to strict quote-age checks. Dhan Cloud's `requirements.txt` is deliberately minimal (`websockets==17.4`); Dhan REST calls use Python's standard-library `urllib`, not a third-party HTTP package. The first authenticated run is data validation only, with `PAPER_KILL_SWITCH=true`. No broker order placement, modification or cancellation is implemented by the Dhan adapters.
