# Dhan Cloud deployment readiness

**Current status: adapter development branch only. No deployment, subscription, or credentials configured. Paper trading only.**

## Dhan API configuration

Set these in a secure local environment or Dhan Cloud secret manager. Never commit credentials or paste them into chat.

- DHAN_CLIENT_ID
- DHAN_ACCESS_TOKEN (24-hour token; renew according to Dhan's documented flow)
- DHAN_FEED_MODE=full
- PAPER_TRADING_ENABLED=true
- PAPER_KILL_SWITCH=true initially, until connectivity and feed quality are verified
- NIFTY_EVENT_DB only if the selected runtime supports durable filesystem storage

## Implemented in this branch

- Dhan official scrip-master CSV resolver for NIFTY 50 equity Security IDs, NIFTY index and India VIX.
- Dhan v2 binary WebSocket decoder for ticker, quote, full and previous-close packet families; subscriptions are batched at 100 instruments per JSON request.
- Dhan option expiry and option-chain client, normalized into the existing option contract/quote data classes used by the paper engine.
- No Dhan order API methods are implemented in these adapters.

## Known blockers before Dhan Cloud paper deployment

1. Cloud runtime contract: confirm Python/runtime restrictions, process lifetime, scheduling, persistence, logs and secrets in the logged-in Dhan Cloud workspace.
2. 15-minute confirmation: the existing Judge requires aligned completed 15-minute candles for NIFTY and all 50 constituents. This branch does not yet replace the Upstox 15-minute candle collector. Do not bypass this gate.
3. Market calendar: current adapter uses weekday/time gating only; it cannot identify NSE holidays. Add an authoritative holiday/session calendar before enabling paper entries.
4. Instrument master validation: run the resolver against the current official master and assert exactly 50 unique NIFTY constituent Security IDs plus unique NIFTY and India VIX index IDs.
5. Binary feed validation: capture sanitized live Dhan packets in the user's environment and verify packet boundaries, segment codes, timestamps, previous-close packets and all 52 instruments.
6. Option-chain contract matching: validate current scrip-master columns and returned security_id values against a live NIFTY option-chain response, including lot size and tick size.
7. Paper engine semantics: run end-to-end tests for open/mark/exit/restart and verify the option-chain one-request-per-three-seconds limit.
8. Dhan Cloud integration: adapt the strategy to Dhan Cloud's actual entrypoint and persistence model. Existing FastAPI/Render service is not assumed to run inside Dhan Cloud.

## Safety

- Keep paper kill switch active during initial integration.
- Do not configure or call place/modify/cancel order APIs.
- No live orders are part of this migration.
- Do not pay for Data APIs or activate Cloud until current account pricing and required entitlements have been reviewed and explicitly approved.
- Existing main branch remains unchanged; migration work is isolated in dhan-cloud-migration.

## Official Dhan references

- https://cloud.dhan.co/
- https://dhan.co/support/platforms/dhanhq-api/can-i-use-dhanhq-apis-in-dhan-cloud/
- https://dhanhq.co/docs/v2/authentication/
- https://dhanhq.co/docs/v2/instruments/
- https://dhanhq.co/docs/v2/live-market-feed/
- https://dhanhq.co/docs/v2/option-chain/
- https://dhanhq.co/docs/v2/annexure/
