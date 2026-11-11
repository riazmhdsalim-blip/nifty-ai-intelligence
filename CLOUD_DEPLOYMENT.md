# Cloud deployment runbook

This runbook deploys the current read-only feed monitor. It does not enable trading.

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
4. Add the three secret values when Render prompts:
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

## Current limits

- This version monitors market data only. It cannot place, modify, or cancel orders.
- The daily scheduler currently skips weekends but does not yet apply an NSE holiday calendar.
- If the user rejects or misses a token request, the feed remains inactive. No stale token is reused.
- The notifier endpoint is protected by a high-entropy secret path and checks the configured app ID and token timestamps. Upstox's documented webhook payload does not describe a message-signature header; protect the URL as a credential.
- The persistent disk is required because Render otherwise uses an ephemeral filesystem.
- Never enable live execution from this deployment until separate paper-trading, reconciliation, risk, recovery, and operational verification stages are complete.


The cloud service runs the quote WebSocket monitor and the 15-minute candle monitor side by side. Every completed bar is collected for NIFTY plus all 50 constituents; unfinished, stale, missing, or timestamp-misaligned bars are rejected. The live Judge requires a recent aligned 15-minute bar plus aligned daily quote/breadth evidence; until the first completed candle is available, the Judge returns WAIT.

## Historical backtest after deployment

The cloud service includes a private historical backtest endpoint. It is disabled until the service is activated and Upstox has delivered a valid approved token.

- Submit `POST https://SERVICE-HOSTNAME/admin/backtest`.
- Send `X-Admin-Secret: YOUR-NIFTY-ADMIN-SECRET` as an HTTP header (never as a URL parameter). This must be separate from the Upstox notifier callback secret.
- JSON body example: `{"start_date":"2026-10-01","end_date":"2026-10-31"}`.
- The requested range is limited to 31 calendar days and must be January 2022 or later.
- Check `GET https://SERVICE-HOSTNAME/admin/backtest/status` with the same header for progress and results.

The worker downloads 15-minute candles and prior daily closes for the NIFTY index and all 50 constituents, then validates timestamp completeness. It calibrates the initial thresholds on the first 70% of sessions and reports the final 30% as an untouched chronological holdout. It refuses to select a configuration unless there are at least 30 training trades.

The result is a directional NIFTY underlying-price proxy only. It is not an options P&L backtest and does not authorise order execution. The service remains read-only.
