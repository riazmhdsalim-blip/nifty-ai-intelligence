# NIFTY AI Intelligence

An independently testable NIFTY 50 autonomous-agent foundation.

The intended decision chain is **Bull Agent -> Bear Agent -> Judge Agent -> contract suitability -> independent Risk Engine -> (future) order execution -> (future) position management**.

## Safety and scope

- The repository is currently **read-only**. No broker order placement, modification, or cancellation is implemented.
- The Judge will eventually choose BUY CALL, BUY PUT, or WAIT from both independent cases using the same immutable, timestamped market snapshot.
- The independent Risk Engine can veto any directional decision.
- Missing, stale, inconsistent, or incomplete required data must force WAIT.
- A directional NIFTY view alone does not establish that an option contract is suitable.
- Never commit API keys, API secrets, access tokens, OAuth codes, passwords, or account data.
- At the eventual authorised live stage, the Judge will make trade-direction decisions without per-trade manual approval. The Risk Engine and emergency shutdown retain independent veto authority.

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
- Cloud HTTP service with health/readiness endpoints.
- Upstox semi-automated daily token approval request and notifier webhook. Approved tokens are held in process memory only and are never written to SQLite or Git.
- Docker image, Render deployment blueprint, and token-validation tests.

## Not yet implemented

- Market-holiday-aware scheduling and full operational alerting.
- Historical backtesting and calibration of the initial daily/15-minute thresholds; official index-weighted constituent contribution calculations.
- LLM-powered Bull and Bear reasoning and an LLM-supported evidence-grounded Judge. The current agent layer is intentionally deterministic and provider-neutral; no LLM API has been selected or connected.
- Option-chain/contract selection, liquidity and volatility suitability.
- Historical backtesting and paper-trading simulation.
- Broker execution, persistent order/position state, reconciliation, stop/target management, and restart recovery for trades.
- Dashboard and end-to-end live market-session verification.

## Current agent baseline and limitations

The first Bull/Bear implementation is a transparent rule-based baseline, not a language-model agent. It uses these initial defaults: NIFTY move of at least 0.10% from previous close, equal-weight average stock move of at least 0.05% in the same direction, and at least 60% of the 50 constituents advancing or declining. The Judge's initial rule-strength gate is 65/100. The score is **not a probability, expected return, or win-rate estimate**. These thresholds are engineering defaults only; historical validation and paper-trading calibration are required before they can be treated as decision rules.

This first version analyses current quotes against previous close and requires confirmation from a completed, timestamp-aligned 15-minute candle across the NIFTY index and all 50 constituents. It does not yet use broader intraday market structure, option-chain data, Greeks, volatility surfaces, liquidity, or event/news context. A BUY CALL/BUY PUT output is a directional research verdict only, not an order instruction.

## Cloud operation (prepared, not activated)

The cloud service is designed to run without your laptop. On weekdays, it requests an Upstox token at **08:40 India time**. Upstox sends an approval notification in its app and by WhatsApp. After you approve, Upstox posts the token to the configured notifier URL. The service starts the read-only feed monitor and stops it when the token expires.

This is **semi-automated authentication**, not automatic credential bypass: Upstox requires the account holder to approve token generation. Its documented token expiry is 03:30 AM the following day.

Before activation:

1. Create the cloud service from `render.yaml` in Render. It selects a paid Starter web service and a 1 GB persistent disk.
2. Add `UPSTOX_CLIENT_ID`, `UPSTOX_CLIENT_SECRET`, and a strong random `UPSTOX_WEBHOOK_SECRET` as Render secrets. Do not put them in GitHub or this repository.
3. Configure the Upstox Developer App's notifier URL as `https://YOUR-SERVICE-DOMAIN/upstox/notifier/YOUR-WEBHOOK-SECRET`.
4. Confirm the service health endpoint is working, then approve the daily Upstox token request from the Upstox app/WhatsApp notification.

The webhook secret is part of the URL. Keep it private. The service validates the configured application ID and daily token timestamps. It does not persist the access token.

**No Render service has been created, no credentials have been added, and no money has been spent.** Render's current published compute price for the selected Starter tier is $7/month; a 1 GB persistent disk adds $0.25/month, before taxes or excess bandwidth. Review the current billable amount before deployment.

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

The monitor writes feed-health events and validated snapshots to `.data/agent_events.sqlite3`. It prints `SNAPSHOT_READY` only when the index, VIX, and all 50 constituents have valid, fresh provider timestamps. It does not place orders. A one-shot REST quote check is available with `python -m nifty_ai_intelligence.collect_once`.

## Data sources

- Upstox Full Market Quotes V3 for quotes.
- Upstox's official instrument master for instrument keys.
- NSE Indices' published NIFTY 50 constituent CSV for current index membership.

The collector and WebSocket have not yet been authenticated against a live market session. Automated tests do not prove live broker connectivity.
