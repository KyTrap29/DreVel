# Security Policy

## Local-First & Privacy Architecture

DreVel (**Dream traVel**) is designed as a **local-only, privacy-first** desktop/localhost application:

- **Zero Secrets in Repository:** Default configuration ships with **no API keys**. Personal keys and Google OAuth credentials are stored strictly locally in your OS user profile (`~/.config/drevel/` on Linux/macOS with `0700`/`0600` permissions, `%APPDATA%\DreVel\` on Windows) — completely outside the git repository.
- **Calendar Privacy Boundary (Data Diode):** Event titles, descriptions, attendees, and locations remain inside `CalendarGuardianAgent` and are never passed to LLMs, external APIs, or other agents.
- **Localhost-Only Web UI Hardening:**
  - Bound to `127.0.0.1` by default.
  - Enforces a loopback `Host` header allowlist (blocks DNS rebinding).
  - Enforces `Sec-Fetch-Site` + loopback `Origin` + per-session random `X-DreVel-CSRF` token on `POST` requests (blocks cross-site CSRF from other browser tabs).
  - Sets `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and `Referrer-Policy: no-referrer`.
  - Never returns plaintext API keys to the browser (only masked indicators such as `••••abcd`).
- **SSRF Protection:** Product URL metadata lookups validate public routable IPs via DNS resolution, block private/loopback/link-local addresses, validate redirects, and cap response sizes.
- **Secret Redaction in Errors & Logs:** Query-string API keys (`?api_key=...`), Bearer tokens, and environment secrets are scrubbed before logging or surfacing warnings in the UI.

## Reporting a Vulnerability

If you discover a security vulnerability in DreVel, please **do not** open a public issue with exploit details. Instead, report it privately via GitHub Security Advisories at:

`https://github.com/KyTrap29/DreVel/security/advisories/new`

Please include steps to reproduce, affected components, and suggested remediation if available.
