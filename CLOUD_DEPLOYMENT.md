# Cloud deployment runbook

This runbook deploys the NIFTY market-data monitor and an automated **paper-only** options simulator. It does not enable real broker order execution.

## Important Upstox authentication behaviour

Upstox access tokens expire at 03:30 IST the following day. The service therefore requests a new token approval on weekdays at 08:40 IST. Upstox sends the account holder an in-app/WhatsApp prompt. The account holder must approve it. The server receives the approved token through the notifier webhook and keeps it in memory only.

This approval step is required by Upstox. It does not require the user's laptop, PowerShell, or copying a daily token.

## Before creating a service

- Confirm the Upstox Developer App supports the semi-automated Access Token Request flow.
- The app must have its notifier URL configured. Use the final service hostname and the secret callback path described below.
- Create a long random webhook secret (at least 32 random bytes, represented as hex). Never reuse an Upstox API key or API secret as this value.
- Keep the Upstox API key and API secret private.

## Render setup

1. Sign in to Render and select **New → Blueprint**.
2. Connect the private GitHub repository `riazmhdsalim-blip/nifty-ai-intelligence`.
3. Select the repository's `render.yaml`. The blueprint requests one paid Starter web service and a 1 GB persistent disk.
4. Add all four secret values when Render prompts:
   - `UPSTOX_CLIENT_ID`: Upstox API key.
   - `UPSTOX_CLIENT_SECRET`: Upstox API secret.
   - `UPSTOX_WEBHOOK_SECRET`: the independent random secret used only in the Upstox notifier callback URL.
   - `NIFTY_ADMIN_SECRET`: a separate random secret used only in the `X-Admin-Secret` header for historical backtest administration.
5. Review the displayed price and disk before creating anything. Do not proceed unless the total is within the approved monthly budget.
6. After the first deploy, copy the service's HTTPS hostname.
7. In the Upstox Developer App, configure the notifier URL as:
   `https://SERVICE-HOSTNAME/upstox/notifier/WEBHOOK-SECRET`
   Use the `UPSTOX_WEBHOOK_SECRET` value entered in Render. Keep this URL private.
8. Check `https://SERVICE-HOSTNAME/healthz`. It should return `{"ok":true,"service":"nifty-ai-intelligence"}`.
9. On a weekday after 08:40 IST, approve the Upstox access-token request from the Upstox app/WhatsApp notification.
10. Check `/readyz`. A valid approved token should appear as `token_valid: true`; the market monitor task should then start. This endpoint never returns the token.

## Environment variables

| Variable | Purpose |
|---|---|
| `UPSTOX_CLIENT_ID` | Upstox API key |
| `UPSTOX_CLIENT_SECRET` | Upstox API secret |
| `UPSTOX_WEBHOOK_SECRET` | Random secret used in the notifier URL path |
| `UPSTOX_TOKEN_REQUEST_TIME` | Daily request time in India time; default `08:40` |
| `NIFTY_EVENT_DB` | Persistent SQLite journal path; set by blueprint |
| `PAPER_TRADING_ENABLED` | Paper-only simulator switch; blueprint sets `true` |
| `PAPER_KILL_SWITCH` | Persistent admin kill switch is separate; blueprint default `false` |
| `PAPER_LOTS_PER_TRADE` / `PAPER_MAX_QUANTITY` | Default 1 lot; maximum quantity 150 |
| `PAPER_MAX_ORDER_VALUE` / `PAPER_MAX_DAILY_LOSS` | Default ₹15,000 per order and per day |
| `PAPER_MAX_OPEN_POSITIONS` / `PAPER_MAX_TRADES_PER_DAY` | Default one open position; three entries/day |
| `PAPER_MIN_DELTA` / `PAPER_MAX_DELTA` | Default absolute delta range 0.55–0.75 |
| `PAPER_MIN_OI` / `PAPER_MIN_VOLUME` / `PAPER_MIN_TOP_QTY` | Default liquidity filters: 10,000 OI; 1,000 volume; one-lot displayed depth |
| `PAPER_MAX_SPREAD_PCT` | Maximum displayed bid/ask spread; default 3% |
| `PAPER_STOP_LOSS_PCT` / `PAPER_TARGET_PCT` | Default 20% premium stop and 35% premium target |
| `PAPER_MAX_HOLDING_MINUTES` / `PAPER_SLIPPAGE_BPS` | Default 90 minutes and 10 bps simulated slippage |
| `PAPER_QUOTE_MAX_AGE_SECONDS` / `PAPER_MANAGEMENT_INTERVAL_SECONDS` | Default quote-age ceiling 15 seconds; position recheck every 5 seconds |


## Current limits

- This version can simulate options orders and manage paper positions only. It cannot place, modify, or cancel broker orders.
- The daily scheduler currently skips weekends but does not yet apply an NSE holiday calendar.
- If the user rejects or misses a token request, the feed remains inactive. No stale token is reused.
- The notifier endpoint is protected by a high-entropy secret path and checks the configured app ID and token timestamps. Upstox's documented webhook payload does not describe a message-signature header; protect the URL as a credential.
- The persistent disk is required because Render otherwise uses an ephemeral filesystem.
- Live execution is not implemented or available from this deployment. Do not add broker-order permissions to the paper engine.


The cloud service runs the quote WebSocket monitor, 15-minute candle monitor, and paper-trading engine. Every completed bar is collected for NIFTY plus all 50 constituents; unfinished, stale, missing, or timestamp-misaligned bars are rejected. The live Judge requires a recent aligned 15-minute bar plus aligned daily quote/breadth evidence; until the first completed candle is available, the Judge returns WAIT.

## Paper trading (enabled by default)

The prepared Render blueprint sets `PAPER_TRADING_ENABLED=true` and `PAPER_KILL_SWITCH=false`. The paper engine selects a liquid NIFTY option from the Upstox option contracts/chain, checks delta, spread, displayed depth, volume, OI, expiry and underlying-spot consistency, then applies the independent risk engine. It simulates one lot per entry by default.

Paper fills are conservative: buys fill at the ask plus 10 bps simulated slippage; exits fill at the bid minus 10 bps, rounded to the exchange tick size. The simulator defaults to a 20% premium stop, 35% premium target, 90-minute maximum holding time, and a 15:20 IST session exit where an active two-sided market quote is available. It permits one open position at a time, up to three entries per day, and a 15-minute re-entry cooldown. The default maximum order value and daily loss budget are each ₹15,000. All settings are configurable with `PAPER_*` environment variables; see `.env.example`.

These are initial simulator settings, not a recommendation or a validated profitable strategy. The option-chain API does not provide a per-contract exchange timestamp, so the engine uses the local API-response receipt time, requires NSE `NORMAL_OPEN`, and checks live two-sided bid/ask depth. It never fabricates an exit fill while the exchange is closed. A separate 5-second position supervisor monitors open paper positions independently of the 52-instrument snapshot/Judge loop, so incomplete constituent data does not suspend an existing position's exit checks. Open positions, marks, exits, risk rejections and the kill-switch state are persisted in the SQLite journal and recovered after restart. Full quote snapshots and Judge evaluations are throttled to 30 seconds, while raw feed-health journal entries are sampled every 60 seconds to control persistent-disk usage.

### Paper operations

All admin operations require the `X-Admin-Secret` header set to the separate `NIFTY_ADMIN_SECRET` value.

- `GET /admin/paper/status` — open positions, entries today, closed trades, realised/unrealised P&L, and kill-switch state.
- `GET /admin/paper/trades?limit=100` — recent simulated trade history.
- `POST /admin/paper/kill-switch` with JSON `{"active":true}` — block new paper entries. Existing positions remain monitored for exits.
- `POST /admin/paper/kill-switch` with JSON `{"active":false}` — restore new paper entries, subject to all market and risk gates.

The paper simulator never calls Upstox place, modify, or cancel order endpoints. `orders_enabled` remains false. Live execution is a separate, unimplemented and disabled stage.

## Historical backtest after deployment

The cloud service includes a private historical backtest endpoint. It is disabled until the service is activated and Upstox has delivered a valid approved token.

- Submit `POST https://SERVICE-HOSTNAME/admin/backtest`.
- Send `X-Admin-Secret: YOUR-NIFTY-ADMIN-SECRET` as an HTTP header (never as a URL parameter). This must be separate from the Upstox notifier callback secret.
- JSON body example: `{"start_date":"2026-10-01","end_date":"2026-10-31"}`.
- The requested range is limited to 31 calendar days and must be January 2022 or later.
- Check `GET https://SERVICE-HOSTNAME/admin/backtest/status` with the same header for progress and results.

The worker downloads 15-minute candles and prior daily closes for the NIFTY index and all 50 constituents, then validates timestamp completeness. It calibrates the initial thresholds on the first 70% of sessions and reports the final 30% as an untouched chronological holdout. It refuses to select a configuration unless there are at least 30 training trades.

The result is a directional NIFTY underlying-price proxy only. It is not an options P&L backtest and does not authorise order execution. The historical backtest feature is read-only; the separate paper simulator creates simulated positions only.
