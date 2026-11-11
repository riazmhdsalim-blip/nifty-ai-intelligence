# Dhan Cloud deployment readiness

**Current status: adapter development branch only. The user's Dhan Cloud account is connected and the ₹499 + GST Data APIs plan is active. No strategy deployment or Cloud execution has been started. Paper entries remain locked. No credentials are stored in the repository.**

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
- Dhan v2 binary WebSocket decoder for ticker, quote, full and previous-close packet families; the WebSocket subscribes to the 50 NIFTY cash constituents only.
- NIFTY and India VIX index snapshots are obtained separately through the documented Dhan Market Quote OHLC REST endpoint (`IDX_I` segment), at a 1.2-second polling interval to remain below the documented one-request-per-second Quote API limit. Dhan v2 WebSocket response code 1 is not decoded because its payload layout is not documented; no binary offsets are guessed.
- The authenticated NIFTY/India VIX REST quote probe runs once at monitor startup, before waiting for equity WebSocket packets. This permits a post-market smoke test to verify REST authentication and response structure even when the equity WebSocket is quiet. It does not certify fresh live prices or a current-session 15-minute snapshot.
- Dhan option expiry and option-chain client, normalized into the existing option contract/quote data classes used by the paper engine.
- Dhan historical candle requests are serialized by a shared process-level pacer at 210 ms minimum spacing (below the documented 5 requests/second Data API limit); the Dhan aligned collector uses at most five workers.
- Dhan Cloud's HTTP requests use Python's standard-library `urllib`; the Dhan runtime does not import the `requests` package or Upstox's Protobuf feed client.
- The Dhan Cloud `requirements.txt` is intentionally minimal: `websockets==17.4` only. `requests`, `protobuf`, `fastapi` and `uvicorn` remain in the separate full application/Upstox development dependency set, not in the Dhan strategy runtime.
- No Dhan order API methods are implemented in these adapters.

## Publicly documented Dhan Cloud runtime facts

The following points are confirmed by Dhan's current support documentation and are useful for packaging decisions:

- Dhan Cloud strategy runtime currently supports Python 3.11.
- Multiple Python files, ZIP project packages and a `requirements.txt` dependency file can be uploaded.
- This Dhan Cloud project's root `requirements.txt` contains only `websockets==17.4`; HTTP calls use the Python standard library, avoiding third-party HTTP package validation in the Dhan runtime.
- Dhan Cloud automatically exposes the account's access token and client ID through template/global variables (`{{ACCESS_TOKEN}}` and `{{CLIENT_ID}}`); a manually generated token can also be supplied through environment variables.
- Scheduled executions are supported, and deployment status, execution history, runtime logs and errors are visible in the Cloud dashboard.
- Dhan Cloud is intended for strategy execution, not general-purpose hosting for a FastAPI dashboard.
- Dhan Cloud does not provide a managed database; an externally hosted database can be connected.

Sources: Dhan Support — Python runtime, uploads, token/global variables, scheduling, logs, external databases and Cloud purpose. See the official links in the migration plan below.

## Runtime lifecycle assessment (public documentation)

The current Dhan Cloud developer portal provides a concrete example of a managed Python strategy run:

- The example runtime is shown as 1 vCPU and 2 GB RAM.
- The example schedule repeats on weekdays, starts at 09:20 IST and auto-stops at 15:30 IST.
- The example run duration is displayed as 6 hours 10 minutes.
- The portal describes live logs beside the running code and retained run history.
- Dhan's Live Market Feed documentation describes WebSocket as a persistent connection, and the Cloud portal advertises live-feed support. This supports the technical shape of a market-session process that opens a WebSocket and runs until the scheduled stop.

Important qualification: the 6h10m display is a portal example, not a published universal maximum-runtime SLA. Public documentation does not establish exact per-account runtime ceilings, forced termination/retry semantics, process restart guarantees, or persistence of local files between scheduled runs. Those remain workspace/support verification items.

**Architecture consequence:** do not convert the live feed into periodic short scheduled polling. That would risk losing tick continuity and freshness. The candidate Cloud design is one managed session process for the market day, with a persistent WebSocket and the existing strict aligned 15-minute collector. However, paper-position/event state must live in an explicitly selected external durable database; local SQLite/WAL is not accepted as Cloud persistence until Dhan confirms filesystem durability and restart tests prove it. The FastAPI dashboard remains a separate service because Dhan Cloud is strategy execution hosting, not general-purpose app hosting.

The Data APIs subscription is active in the user's account by explicit approval. The Cloud usage page showed 100 free credits and 0 compute used. No strategy deployment/run, external database or additional Cloud-credit purchase has been started.

## Known blockers before Dhan Cloud paper deployment

1. Account-level runtime contract: confirm the actual execution-duration limit, restart behaviour, writable filesystem persistence, global-variable availability and any account-specific limits in the logged-in Dhan Cloud workspace. Public docs confirm Python 3.11, ZIP/multi-file uploads, scheduled runs and dashboard logs, but do not settle these account-level details.
2. 15-minute confirmation: the Dhan candle adapter now feeds the provider-neutral collector for NIFTY + all 50 constituents. Collection retries after a transient failure every 60 seconds within the same 15-minute boundary; the Judge gate remains strict and must not be bypassed.
3. Exchange status is a hard blocker: `DhanOptionsClient.get_market_status()` deliberately returns `UNKNOWN` because no authoritative Dhan REST exchange-status endpoint has been verified. The paper engine therefore rejects all entries and does not manage exits using assumed status. Do not replace this with weekday/time-only logic. A validated exchange-status source and NSE holiday/special-session calendar are required.
4. Instrument master validation: run the resolver against the current official master and assert exactly 50 unique NIFTY constituent Security IDs plus unique NIFTY and India VIX index IDs.
5. Live data validation: confirm the Dhan `IDX_I` OHLC endpoint returns both NIFTY and India VIX with valid LTP/close fields; verify the 50 equity WebSocket packets, timestamps, previous-close packets and 15-minute alignment. The REST API observation timestamp is receipt time (not an exchange last-trade timestamp), so strict age checks remain in place.
6. Option-chain contract matching: validate current scrip-master columns and returned security_id values against a live NIFTY option-chain response, including lot size and tick size.
7. Paper engine semantics: run end-to-end tests for open/mark/exit/restart and verify the option-chain one-request-per-three-seconds limit. Existing SQLite WAL recovery is proven locally, but Cloud filesystem persistence is unverified; do not treat a local SQLite file as durable Cloud storage without confirmation.
8. Dhan Cloud integration: adapt the strategy to Dhan Cloud's actual entrypoint and persistence model. Existing FastAPI/Render service is not assumed to run inside Dhan Cloud.

## Safety

- Keep paper kill switch active during initial integration.
- A post-market manual smoke test may verify startup, credential injection, scrip-master resolution, REST quote authentication/shape and WebSocket subscription. It cannot verify live tick freshness or current-session 15-minute alignment; those require a later market-hours validation.
- The Estimator's time-period selector previews estimated spend only. It does not set the deployment run duration. Inspect the actual manual-run/deployment controls and choose a one-time run; do not configure a recurring schedule for this smoke test.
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


## Dhan Cloud upload package

Upload a ZIP whose top level contains:

- `main.py`
- `requirements.txt`
- the complete `src/nifty_ai_intelligence/` package

The repository's Dhan migration branch now contains this launcher and a minimal Dhan Cloud `requirements.txt` (`websockets==17.4`). Dhan Cloud replaces the documented `{{CLIENT_ID}}` and `{{ACCESS_TOKEN}}` global-variable placeholders in `main.py`; do not paste credentials into the source, GitHub, or chat. Dhan REST requests use the standard-library `urllib` transport. The launcher starts `nifty_ai_intelligence.dhan_live_monitor` directly.

The first-launch launcher forcibly sets `PAPER_KILL_SWITCH=true`. This is intentional: the first authenticated session is for connectivity and data validation, not simulated entries. Keep that lock in place until an authoritative NSE session-status solution and durable event-store/restart recovery have been verified. Dhan's option-chain limit is one unique request every three seconds; the adapter rate-limits this endpoint accordingly.

This package starts the Dhan strategy monitor only. It does not start the separate FastAPI dashboard. The existing Render/Docker dashboard configuration remains the Upstox service and is not silently redirected to Dhan by this migration branch.
