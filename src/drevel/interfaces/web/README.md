# DreVel Local Web UI (`src/drevel/interfaces/web/`)

- **Zero-core dependency:** Core `drevel` does not require FastAPI; install with `pip install -e ".[web]"`.
- **Strict boundary:** Endpoints call `SuiteOrchestrator`, `ReviewAnalystAgent`, `ProductReviewSearchConnector`, and `SettingsStore`.
- **Local-only security:** Binds to `127.0.0.1` by default and enforces loopback `Host` validation, `Sec-Fetch-Site`/`Origin` checks, per-session `X-DreVel-CSRF` token verification, CSP, and masked API key responses.
