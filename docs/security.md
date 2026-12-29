# DreVel Security Audit & Threat Model

This document summarizes the security posture of **DreVel (Dream traVel)**, potential attack vectors for a local AI agent application, and the concrete mitigations implemented in the codebase.

---

## 1. Threat Model & Implemented Defenses

| Threat / Attack Vector | Risk Without Mitigation | DreVel Mitigation | Where |
|---|---|---|---|
| **Accidental secret commit to GitHub** | User's API keys or Google OAuth tokens pushed to public repo | Default storage is **outside the repo** in OS user profile (`~/.config/drevel/` on Linux/macOS with `0700`/`0600` perms, `%APPDATA%\DreVel\` on Windows). Repo `.env` / `user.toml` / `google_*.json` / `*.sqlite` are all in `.gitignore`. Zero keys ship by default. | `src/drevel/core/user_paths.py`, `.gitignore` |
| **Calendar PII leaking to cloud LLMs** | Private medical/personal calendar events sent to Gemini/OpenAI | `CalendarGuardianAgent` emits only `PrivacyFreeBusyResponse` (`extra="forbid"`) and allowlist-sanitized reasons (`sanitize_reason`). `LLMRouter` also blocks `privacy_sensitive=True` prompts whenever the active provider is not local Ollama. | `src/drevel/agents/calendar_guardian/redaction.py`, `src/drevel/core/llm_router.py` |
| **Cross-site CSRF against localhost Web UI** | A malicious website visited in the user's browser sends `POST http://127.0.0.1:8765/api/settings` or books calendar events | Middleware blocks `Sec-Fetch-Site: cross-site`, rejects non-loopback `Origin` headers, and enforces a per-session random `X-DreVel-CSRF` token verified via `hmac.compare_digest`. | `src/drevel/interfaces/web/app.py` |
| **DNS Rebinding against `127.0.0.1:8765`** | Attacker domain resolves to `127.0.0.1` and reads `/api/settings` or triggers actions | Middleware enforces a strict `Host` allowlist (`127.0.0.1`, `localhost`, `::1`). | `src/drevel/interfaces/web/app.py` |
| **XSS / Clickjacking / Script Injection in Web UI** | Malicious hotel name, review snippet, or product title injects JS | All dynamic strings are HTML-escaped (`esc()`), zero external CDNs are loaded, and HTTP responses include `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`. | `src/drevel/interfaces/web/app.py`, `ui_template.py` |
| **SSRF via product URL input** | Attacker supplies `http://127.0.0.1:...` or cloud metadata `http://169.254.169.254/` to `/api/reviews/search` | `is_safe_public_http_url()` resolves DNS, rejects all non-global/private/loopback/link-local IPs, validates redirects hop-by-hop (max 3), and caps body read at 512 KB. | `src/drevel/data/product_reviews.py` |
| **API key leak in HTTP error logs/UI warnings** | `httpx.HTTPStatusError` includes full URL with `?api_key=...` (SerpApi) | `redact_secrets_in_text()` scrubs URL secret params, `Bearer` tokens, and active env secret values before logging or surfacing warnings. | `src/drevel/core/user_paths.py`, `settings_store.py`, `travel_search.py` |
| **Plaintext API key exposure via `/api/settings`** | Local script or shoulder-surfing reads raw keys from Settings page | `GET /api/settings` and `drevel doctor` return only masked values (`••••abcd`). Password inputs are cleared after save. | `src/drevel/core/settings_store.py` |
| **Unauthorized / replayed calendar writes** | Agent silently modifies user's calendar or replays an approval | One-time 256-bit approval tokens stored as SHA-256 hashes with 30-min TTL, constant-time verification, and atomic SQLite `BEGIN IMMEDIATE` consumption. | `src/drevel/agents/calendar_guardian/approval_store.py` |
| **Untrusted / phishing travel URLs** | Suspicious aggregator or punycode homoglyph links surfaced to user | `SourceTrustPolicy` requires HTTPS, rejects IP literals, credentials in URL, punycode (`xn--`), and enforces a domain allowlist. | `src/drevel/data/trust.py` |

---

## 2. Residual Limitations (Honest Assessment)

- **Plaintext local `.env` on disk:** Like most local CLI tools, API keys are saved in your OS user profile (`~/.config/drevel/.env` with `0600` on Linux/macOS; `%APPDATA%\DreVel\.env` on Windows) so you do not have to re-enter them on every launch. Any process running under your same OS user account can read files in your home directory. For stronger at-rest encryption in a future release, optional OS Keyring (`keyring`) integration is recommended.
- **No multi-user authentication:** DreVel is strictly designed for single-user local execution (`127.0.0.1`). **Never** bind `--host 0.0.0.0` or expose it to a public network without placing it behind an authenticated reverse proxy.
- **Prompt injection in web reviews:** Unverified web reviews are passed to LLMs for summarization. DreVel mitigates impact by keeping deterministic dealbreaker detection (`heuristics.py`), deterministic budget math (`budget.py`), and calendar writes strictly outside LLM control (the LLM has **no tool-calling ability** to write to your calendar or execute code).
