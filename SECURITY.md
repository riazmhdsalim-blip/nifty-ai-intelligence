# Security Rules

1. This project is read-only. Do not add order placement, modification, or cancellation endpoints.
2. Never commit API keys, access tokens, OAuth codes, passwords, or personal account data.
3. Keep local `.env` files out of version control.
4. Treat external market-data responses as untrusted until validated.
5. Missing, stale, malformed, or inconsistent required data must produce WAIT.
6. AI agents must analyze the shared snapshot; they must not fetch separate market data.
7. The Judge must verify that both reports reference the exact snapshot ID.
8. Do not enable live trading or automated execution in this project.
