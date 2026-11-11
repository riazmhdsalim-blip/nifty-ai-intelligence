# Dhan Cloud migration plan

## Dhan Cloud runtime lifecycle assessment

- The public Dhan Cloud developer portal illustrates a weekday Python strategy run from 09:20 to 15:30 IST (6h10m), with a displayed 1 vCPU / 2 GB container, live logs and run history. This is evidence that a market-session process is an intended usage pattern, but it is not a published universal maximum-runtime SLA.
- Dhan Live Market Feed uses a persistent WebSocket. Candidate design: one scheduled market-session process maintains the WebSocket and runs the existing aligned 15-minute collector; do not replace this with short periodic polling.
- Public docs do not settle account-specific hard runtime limits, termination/retry guarantees, process restart semantics or local filesystem persistence. These remain verification gates in the user's workspace / with Dhan support.
- Dhan Cloud has no managed database. Use an approved external durable event store for paper state; do not rely on Cloud-local SQLite/WAL until persistence is explicitly verified. Keep the FastAPI dashboard outside Dhan Cloud.
- The user connected Dhan Cloud and explicitly subscribed to the ₹499 + GST monthly Data APIs plan. The Cloud usage page showed 100 free credits and 0 compute used. No strategy deployment/run, external database or additional Cloud-credit purchase has been started; no credentials are stored in GitHub.
- The Dhan Cloud dependency manifest is intentionally separate from the full application manifest: `requirements.txt` contains only `websockets==17.4`. Dhan HTTP calls use standard-library `urllib`; Dhan runtime imports no `requests` or Protobuf modules.

## Event-store portability and recovery boundary

The paper engine now depends on a provider-neutral `EventStore` protocol rather than the SQLite concrete class. The contract requires append-order reads and duplicate event-ID rejection; the existing SQLite WAL implementation satisfies it and remains the local/test adapter. This is an interface seam only: **no external database adapter has been selected or implemented**, and SQLite on Dhan Cloud must not be treated as durable until filesystem persistence is verified. Before any Cloud paper run, select and explicitly approve a durable storage target, then test process termination/restart and open-position recovery against that target.

## Migration decision

Dhan is the target broker and Dhan Cloud is the target runtime. This branch isolates the migration from the existing Upstox implementation. The existing `main` branch remains unchanged.

## Safety boundary

- Paper trading only throughout this migration.
- Do not call Dhan order placement, modify, cancel, super-order, or forever-order APIs.
- Do not enable real-money execution or add order permissions.
- Do not create a Dhan Cloud deployment, subscribe to paid Data APIs, or incur any charges without explicit user approval.
- Never store access tokens, API keys, API secrets, PINs, or TOTP seeds in GitHub or chat.

## Verified Dhan capabilities

- Dhan Cloud is a managed strategy execution environment and supports DhanHQ Trading, Data, Historical Data, Option Chain, Portfolio and Funds APIs.
- Dhan live market feed uses a WebSocket and supports up to 5,000 instruments per connection, with up to 100 instruments in each subscription message. Binary packets must be decoded.
- Dhan option chain provides underlying LTP, strikes, CE/PE quotes, bid/ask, quantities, volume, OI, Greeks and IV. The documented option-chain limit is one unique request every 3 seconds.
- Dhan's instrument master provides Security IDs, exchange segment, symbol, expiry, strike, option type, lot size and tick size.
- Individual access tokens are valid for 24 hours. Dhan documents TOTP-based token generation and token renewal for active web-generated tokens.
- Dhan documents a ₹499 + applicable taxes monthly Data API subscription; the user's account UI confirms that this plan is active. Cloud compute usage is separate: the user's Cloud usage page showed 100 free credits and 0 credits used; the displayed page did not provide an hourly cost estimate.
- Dhan documents static IP whitelisting for order placement APIs. This migration remains paper-only, so no static IP or order API setup is required for the current stage.

## Existing components that must be migrated

1. Instrument resolution: replace Upstox instrument keys with Dhan exchange-segment + Security ID mapping, preserving exactly the NIFTY 50 constituents plus NIFTY index and India VIX.
2. Live feed: replace Upstox V3 authorization and Protobuf decoder with Dhan WebSocket authentication, subscription messages and binary packet decoding for 50 NSE cash constituents. NIFTY and India VIX are sourced through the documented REST OHLC Market Quote endpoint because the v2 WebSocket Index Packet payload is undocumented.
3. Snapshot builder: adapt provider events into the existing immutable `MarketSnapshot` schema without weakening provider timestamps, completeness, or stale-data rejection.
4. Option data: replace Upstox contracts, option chain and market-status calls with Dhan instrument-master, expiry-list, option-chain and exchange-status equivalents. Preserve the existing normalized option contract/quote interface consumed by the paper engine.
5. Authentication/runtime: replace Upstox token-notifier workflow with a Dhan Cloud-compatible runtime and authentication approach. Do not assume the existing FastAPI/Render service can run unchanged inside Dhan Cloud.
6. Historical data/backtest: mark provider-specific Upstox downloader and historical API assumptions; migrate only after the live paper feed is stable.
7. Documentation and CI: add Dhan-specific configuration, tests with sanitized fixtures, and explicit checks that no broker order endpoints are called.

## Compatibility risks to resolve before deployment

- Dhan Cloud's account-specific hard execution limits, termination/restart behaviour, writable filesystem persistence, allowed dependencies, secrets variables and pricing must still be confirmed in the logged-in workspace or with Dhan support. The public portal illustrates a 6h10m market-session run, but does not publish that as a universal limit.
- Dhan option-chain API is rate-limited to one unique request every 3 seconds. The paper position supervisor must not depend on repeated option-chain calls faster than this; use the WebSocket for live option quotes where supported or rate-limit requests.
- Dhan's binary WebSocket protocol and exchange-segment/security-ID mapping require fixture-based tests before live connection. NIFTY and India VIX now use the REST OHLC snapshot route; live validation must confirm `IDX_I` support and the returned close/reference-close semantics for both index instruments.
- Dhan Cloud runtime dependencies have been reduced to the WebSocket client only; Dhan REST adapters use Python's standard-library HTTP implementation. Upstox/Render dependencies remain in the separate pyproject development/application dependency set.
- Dhan option-chain data supplies Greeks, top bid/ask, quantities, OI and volume, but the response does not provide a per-contract exchange timestamp. Treat response receipt time conservatively and retain two-sided quote/depth checks.
- Dhan adapter's exchange status currently remains `UNKNOWN` by design; this blocks paper entries until an authoritative status/calendar solution is validated.
- SQLite WAL recovery works locally, but Cloud filesystem durability is not confirmed. Never rely on an unverified ephemeral file for open paper-position state.
- The 24-hour token lifecycle must be handled without embedding credentials in code or logs.
- Dhan Cloud may not support the current FastAPI admin dashboard or a continuously running generic background process. The project may need a Dhan Cloud strategy entrypoint plus a separate lightweight status/reporting approach.

## Migration stages

- [x] Create isolated `dhan-cloud-migration` branch; preserve `main`.
- [x] Verify official Dhan API capabilities and published Data API subscription fee.
- [x] User approved and activated the ₹499 + GST monthly Data APIs plan; Dhan Cloud account UI confirms Auto-synced credentials and 100 free Cloud credits with 0 compute used.
- [x] Verify public Dhan Cloud runtime facts: Python 3.11, multi-file/ZIP + requirements uploads, automatic token/client-ID variables, scheduled runs and dashboard logs.
- [x] Review public Dhan Cloud lifecycle information: market-session scheduled Python runs, 09:20–15:30 example window, persistent-feed capability, live logs and run history. This is not a universal runtime SLA.
- [ ] Confirm account-specific hard execution limits, termination/restart behaviour, writable filesystem persistence, exact runtime variables and current Cloud compute pricing in the user's workspace or with Dhan support. The current UI shows 100 free credits and 0 used, but no hourly estimator was found.
- [ ] Verify an authoritative NSE market-status/holiday source; Dhan options adapter currently returns UNKNOWN and correctly blocks entries.
- [x] Add a fail-closed REST OHLC snapshot adapter for NIFTY and India VIX and keep undocumented WebSocket Index Packet code 1 out of the subscription set; fixture tests cover parsing, missing fields and quote-age integration. Live IDX_I endpoint behaviour is still pending account validation.
- [x] Probe the authenticated NIFTY/India VIX REST quote endpoint at monitor startup so an after-hours smoke test is not dependent on receiving new equity WebSocket ticks. After-hours quotes do not validate current-session freshness.
- [x] Decode Dhan v2 feed-disconnect packets (response code 50, reason codes 805–809) and log the underlying WebSocket close code/reason. This makes the next diagnostic run distinguish active-connection limits, Data API entitlement, expired token, invalid client ID and authentication rejection.
- [x] Implement and test Dhan instrument master resolver (fixture-based; live master validation still pending).
- [x] Implement and test Dhan binary WebSocket decoder and normalized feed adapter (sanitized fixtures; live feed validation still pending).
- [x] Adapt snapshot builder and preserve the existing Bull/Bear/Judge logic (fixture compatibility test for all 52 instruments).
- [x] Add bounded 60-second retry for transient aligned 15-minute candle collection failures within the same market boundary.
- [x] Implement Dhan option-chain/expiry/market-data adapter for the existing paper engine (live contract/entitlement validation still pending).
- [x] Add Dhan Cloud upload entrypoint (`main.py`) with account global-variable injection, `requirements.txt`, and a fail-closed initial paper kill switch.
- [ ] Select and implement a durable event-store adapter; validate process termination/restart and open-position recovery against it before enabling paper entries.
- [x] Run CI and fixture-based tests; code commit `6a2e3fd8b3e1d7392bf8e8a27911fac442d154b4` passed GitHub Actions run [#232](https://github.com/riazmhdsalim-blip/nifty-ai-intelligence/actions/runs/43050159942): 191 tests passed and Docker image build succeeded. Tests cover Dhan server disconnect packet codes 805–809 and truncated-packet handling. The reconnect logger now prints protocol close code/reason or the decoded server-disconnect reason. Static scope confirms no broker order calls in the Dhan adapters.
- [ ] Deploy only after user reviews any subscription/hosting cost and explicitly approves activation.
- [ ] Run paper trading only; real-money execution remains disabled and outside this migration.

## Official documentation

- Dhan Cloud overview: https://dhan.co/support/platforms/dhanhq-api/what-is-dhan-cloud/
- Dhan Cloud API compatibility: https://dhan.co/support/platforms/dhanhq-api/can-i-use-dhanhq-apis-in-dhan-cloud/
- Authentication: https://dhanhq.co/docs/v2/authentication/
- Live Market Feed: https://dhanhq.co/docs/v2/live-market-feed/
- Option Chain: https://dhanhq.co/docs/v2/option-chain/
- Instrument List: https://dhanhq.co/docs/v2/instruments/
- Market Quote: https://dhanhq.co/docs/v2/market-quote/

## NSE market-status source assessment

- NSE's official Market Timings & Holidays page publishes the equity/F&O session hours and the exchange holiday calendar, including special-session notices. This is a valid primary source for a maintained calendar, but its public page is a web page, not a documented stable machine-readable market-status API.
- NSE's official Live Equity Market page displays a current status string such as “Normal Market is Closed” with an as-of timestamp. This is useful as an independent operational reference, but no stable public API contract, authentication policy, response schema or uptime guarantee was established in this review.
- Therefore these pages are not yet wired into the trading engine. Do not scrape an undocumented internal endpoint or infer OPEN from weekday/time. Until a stable, approved machine-readable source and stale-data policy are tested, the market-status adapter remains UNKNOWN and the paper engine stays fail-closed.
- Candidate primary references: https://www.nseindia.com/resources/exchange-communication-holidays and https://www.nseindia.com/market-data/live-equity-market.

## Dhan-native market-status packet assessment

- Dhan's official WebSocket annexure lists feed response code `7` as `Market Status Packet`. However, the official Live Market Feed page documents the binary header and payload layouts for index, ticker, previous-close, quote, OI and full packets, but does not document the payload schema, segment semantics, state values or timing for response code `7`.
- The current Dhan WebSocket decoder safely ignores unrecognised response codes. It must continue to do so until Dhan publishes the packet contract or confirms it in writing; guessing the payload would be unsafe.
- Dhan's official Market Quote API provides LTP/OHLC snapshots, but those fields are not an authoritative exchange-session status field. A successful quote response alone must not be interpreted as proof that the exchange is open.
- A third-party API index describes `/v2/globalstocks/marketstatus`, but its `globalstocks` scope is not evidence that it reports NSE equity/F&O session status. It is excluded from the NSE status solution unless Dhan confirms its scope.
- Decision: keep `get_market_status()` returning UNKNOWN. Next verification is a written Dhan clarification of feed code 7 (payload, applicable segments, OPEN/CLOSED/HALT states, special sessions, delivery timing) and whether a documented NSE market-status endpoint exists. Do not code a parser or relax the entry gate before that contract is confirmed.

## Official SDK inspection: Market Status Packet is not yet safe to use as an OPEN/CLOSED gate

The official `dhan-oss/DhanHQ-py` source (`src/dhanhq/marketfeed.py`, `MarketFeed.process_status`) parses response code 7 using the 8-byte header format `<BHBI`, but then unconditionally returns the string `Markets Open`. It does not inspect any payload or encode a distinct CLOSED value. The older v1 prose says code 7 is a notification on market Open and Close, but the official SDK implementation does not distinguish those states. The v2 feed docs also omit a status payload schema.

Consequences:
- We can now ground the packet framing as an 8-byte header in the official Python SDK, but we cannot safely derive both OPEN and CLOSED states from its documented/implemented semantics.
- Do not implement code 7 as an `OPEN` signal. A one-way notification cannot establish current status after reconnect, and a missed close notification could leave stale state.
- Keep the engine's market status as UNKNOWN. The code 7 packet may be logged for diagnostics after a dedicated fixture-backed parser is added, but it must not authorize entries or override stale-state controls.
- Request written clarification from Dhan on whether code 7 is sent on both transitions, how the transition is encoded (if at all), whether it is broadcast across NSE_EQ/NSE_FNO/IDX_I, and whether a reconnect receives the current state. Until answered, this is not an authoritative two-state session-status source.

Official source inspected: https://github.com/dhan-oss/DhanHQ-py/blob/main/src/dhanhq/marketfeed.py (MarketFeed.process_status); Dhan v1 feed description: https://dhanhq.co/docs/v1/live-market-feed/; Dhan v2 feed reference: https://dhanhq.co/docs/v2/live-market-feed/.


## Dhan Cloud package handoff

The branch now includes a Python 3.11 upload entrypoint (`main.py`) and root `requirements.txt`. The entrypoint uses Dhan Cloud's documented `{{CLIENT_ID}}` and `{{ACCESS_TOKEN}}` global-variable placeholders and deliberately forces the paper kill switch on. The ZIP must contain the root launcher, requirements file and full `src/nifty_ai_intelligence/` package. It runs the Dhan strategy monitor; the existing Upstox FastAPI dashboard remains a separate service.

The first authenticated run can validate account authentication, current instrument resolution, live feed decoding, 15-minute alignment and option-chain data while new paper entries remain blocked. The outstanding hard gates are still authoritative NSE market status, account-specific Cloud lifecycle/persistence, and an approved durable event store with restart recovery. Do not remove the forced kill switch before those tests pass.
