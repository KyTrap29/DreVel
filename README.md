# DreVel — *Dream traVel*

[![CI](https://github.com/KyTrap29/DreVel/actions/workflows/ci.yml/badge.svg)](https://github.com/KyTrap29/DreVel/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-22c55e.svg)](https://github.com/KyTrap29/DreVel/blob/main/LICENSE)
[![Platforms](https://img.shields.io/badge/OS-Linux%20%7C%20macOS%20%7C%20Windows-38bdf8.svg)](#one-click-quick-start-windows-macos-linux)

**DreVel** (*Dream traVel*) is a **privacy-first, cross-platform multi-agent AI application** for planning vacations and evaluating reviews across the web — built with **LangGraph**, **Pydantic v2**, **FastAPI**, and **Rich**.

It combines three specialized agents (**Travel Planner**, **Review & Risk Analyst**, and **Calendar Guardian**) under a strict **Privacy Boundary** (your calendar event titles and locations never enter LLM prompts), **Human-in-the-Loop (HITL)** cryptographic approvals, **one-click local launchers** for Windows/macOS/Linux, and a **Bring Your Own Keys (BYOK)** model where **zero API keys are shipped in the repo** and user credentials live safely in your OS profile directory.

---

## Screenshots

### Multi-Agent Trip Planner (Conversation History · 3 Hotels · Dealbreaker Warning · One-Click Calendar)
![DreVel Trip Planner](docs/screenshots/planner.png)

### 0 EUR Cross-Site Product Review Analysis (Name or Shop URL)
![DreVel Product Reviews](docs/screenshots/product_reviews.png)

### Local-First BYOK Settings (Masked Keys · OS User Profile Storage)
![DreVel Settings](docs/screenshots/settings.png)

---

## Why This Project Exists (Portfolio & Engineering Overview)

DreVel was designed and engineered as a production-minded demonstration of modern **Agentic AI**, **Application Security**, and **Full-Stack Python Architecture**:

| Engineering Area | What Is Implemented in DreVel |
|---|---|
| **Multi-Agent Orchestration** | Stateful **LangGraph** pipeline (`travel_node → review_node → calendar_node`) with persistent **SQLite thread checkpoints** and multi-turn conversational filter memory. |
| **Privacy-by-Design (Data Diode)** | Strict **Pydantic v2** schemas (`extra="forbid"`) isolate private calendar data inside Agent 3 (`CalendarGuardianAgent`). Only PII-free `PrivacyFreeBusyResponse` and allowlist-sanitized reasons cross agent boundaries; `LLMRouter` blocks `privacy_sensitive` prompts from cloud providers. |
| **Human-in-the-Loop Security** | Every calendar write uses one-time 256-bit tokens stored as **SHA-256 hashes** with TTL expiration, constant-time verification (`hmac.compare_digest`), and atomic SQLite `BEGIN IMMEDIATE` consumption. |
| **Web & API Security Hardening** | Localhost `127.0.0.1` Web UI protected with loopback `Host` allowlist (anti-DNS rebinding), `Sec-Fetch-Site` + `Origin` + per-session `X-DreVel-CSRF` tokens, strict CSP headers, **SSRF protection** (DNS IP validation + redirect validation + body cap) on product URL fetches, and automatic secret redaction in HTTP exceptions/logs. |
| **Deterministic Financial Math** | All pricing, round-trip airport feeders, group discounts, and **Value-of-Time (VoT)** route scoring use `Decimal` (`ROUND_HALF_UP`) — never LLM-guessed math or `float`. |
| **Resilient Hybrid AI & Data** | Supports **Google Gemini API** (default), **Ollama** (local offline), and **OpenAI-compatible** providers; **3,245+ public-domain airports** (OurAirports) with Haversine nearest-hub lookup & Slovak inflection handling; **3 hotel choices** with at least 1 dealbreaker-free option guaranteed; **0 EUR hybrid cross-site product review search** (Gemini Google Search Grounding → SerpApi fallback → offline manual mode). |
| **Cross-Platform DX & Quality Gates** | One-click launchers for **Windows**, **macOS**, and **Linux**; OS-profile secret storage (`~/.config/drevel/` / `%APPDATA%\DreVel\`); bilingual **SK / EN** UI with conversation history bubbles; **95+ offline unit, contract, and integration tests** + **`ruff`** linting + **`mypy`** static type checking + automated **dealbreaker evaluation benchmark** running on GitHub Actions across Linux, macOS, and Windows. |

See [docs/architecture.md](docs/architecture.md) and [docs/security.md](docs/security.md) for the deep-dive architecture and threat model.

---

## System Architecture

```mermaid
flowchart LR
    UI["Web UI (Sticky Nav · SK/EN · 127.0.0.1)\nor Terminal UI (Rich TUI)"] --> ORCH["SuiteOrchestrator\nLangGraph + SQLite Checkpoints"]
    ORCH --> A1["Agent 1: TravelPlannerAgent\nNLP Filters · Decimal Budget · 3 Hotel Choices"]
    A1 --> SEARCH["CompositeTravelSearchConnector\n3,245+ Airports · SerpApi · Google Places · Catalog"]
    ORCH --> A2["Agent 2: ReviewAnalystAgent\nDealbreaker Heuristics + Unweighted Pros/Cons"]
    ORCH --> A3["Agent 3: CalendarGuardianAgent\nPrivacy Boundary · Free Windows · SHA-256 HITL"]
    A3 --> CAL["Google Calendar (OAuth 2.0) or Local .ics"]
    UI --> PROD["ProductReviewSearchConnector (0 EUR)\nSSRF-Safe URL Parser · Gemini Grounding · SerpApi"]
    PROD --> A2
    A1 -. "non-PII only" .-> LLM["LLMRouter\nGemini / Ollama / OpenAI-Compatible"]
    A2 -. "non-PII only" .-> LLM
```

---

## Key Features

- **3 Accommodation Choices (Min. 1 Clean Guaranteed):** Compares candidates and ensures at least 1 dealbreaker-free hotel is offered among the 3 choices. Dealbreakers (bedbugs, mold, hygiene, safety) are shown as clear warnings — **you remain in control** and can still pick any hotel with instant budget recalculation.
- **One-Click Calendar Booking:** Click any free date window (`📅 YYYY-MM-DD – YYYY-MM-DD`) in the Calendar panel to save the trip directly into your Google Calendar or local `.ics` file through `CalendarGuardianAgent`.
- **0 EUR Cross-Site Product Review Analysis:** Enter any product name (e.g. `Sony WH-1000XM5`) or paste a shop URL — DreVel identifies the product (without bypassing anti-bot walls) and gathers pros, cons, dealbreakers, and clickable multi-site sources via **Gemini Google Search Grounding** with automatic **SerpApi** fallback.
- **Sticky Navigation & Bilingual UI (SK / EN):** Self-contained dark-mode Web UI (zero external CDNs) with always-visible top navigation, live service diagnostics, and Settings hot-reload.
- **Zero Secrets in Repo:** Ships with **no API keys**. Personal credentials are saved strictly locally in your OS user profile (`~/.config/drevel/` on Linux/macOS with `0600` permissions, `%APPDATA%\DreVel\` on Windows) so you never re-enter them and can never accidentally commit them.

---

## One-Click Quick Start (Windows, macOS, Linux)

Requires **Python 3.12+** (or [`uv`](https://docs.astral.sh/uv/)).

1. **Download or clone** the repository:
   ```bash
   git clone https://github.com/KyTrap29/DreVel.git
   cd DreVel
   ```
2. **Launch with one click** (automatically creates `.venv`, installs dependencies on first run, and opens the Web UI at `http://127.0.0.1:8765`):
   - **Windows:** Double-click **`start_drevel.bat`** (or run `start_drevel.bat` in Command Prompt / PowerShell)
   - **macOS:** Double-click **`start_drevel.command`** (or run `./start_drevel.sh` in Terminal)
   - **Linux:** Run **`./start_drevel.sh`**
3. **Add your own API keys (optional):** Open the **Settings** tab in the Web UI (or run `drevel setup`), paste your free/paid keys, click **Test & load models**, and save. DreVel also works 100% offline with its built-in reference catalog if no keys are configured.

---

## How to Run Web UI, TUI, Setup & Diagnostics

### Manual Installation (`uv` or `pip`)

```bash
# Option A: Using uv (fastest — recommended on Linux/macOS/Windows)
uv venv -p 3.12
source .venv/bin/activate        # Windows: .venv\Scripts\activate
uv pip install -e ".[web,gcal]"

# Option B: Using standard pip + requirements.txt
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
```

### Running the Web UI (Default Interface)

```bash
# Via installed CLI
drevel web --open

# Or via one-click script
./start_drevel.sh                # Linux/macOS
start_drevel.bat                 # Windows
```

Opens at `http://127.0.0.1:8765` (customizable via `--port 8765`).

### Running the Terminal UI (TUI)

```bash
# Via installed CLI
drevel tui --thread summer-2027

# Or via one-click script
./start_drevel.sh tui            # Linux/macOS
start_drevel.bat tui             # Windows
```

Useful TUI commands: write travel requests naturally, switch hotels with `ubytovanie 2`, reset context with `nová cesta`, export a SQLite backup snapshot with `menu`, or quit with `ukončiť`.

### Interactive Setup Wizard & Service Diagnostics

```bash
drevel setup     # Step-by-step wizard for Gemini / Ollama / SerpApi / Google Places / Calendar
drevel doctor    # Check connection status of all configured services (masked keys only)
```

---

## BYOK Accounts & Credentials Storage

| Service | Purpose | Required? | Where to Obtain |
|---|---|---|---|
| **Google Gemini API** | Primary LLM + 0 EUR Google Search Grounding for product reviews | Optional (offline fallback) | [Google AI Studio](https://aistudio.google.com/apikey) |
| **Ollama** | 100% local offline LLM (`provider = "ollama"`) | Optional | [ollama.com](https://ollama.com) |
| **OpenAI-compatible** | Alternative cloud or self-hosted LLM | Optional | Your provider dashboard |
| **SerpApi** | Live Google Flights & Hotels + fallback product review search (250 free/mo) | Optional (catalog fallback) | [serpapi.com](https://serpapi.com) |
| **Google Places API (New)** | Live hotel reviews with Google Maps & author attribution | Optional | [Google Cloud Console](https://console.cloud.google.com/) → *Places API (New)* |
| **Google Calendar OAuth** | Real free/busy lookup, conflict detection, one-click trip booking | Optional (local `.ics` fallback) | [docs/google-calendar-setup.md](docs/google-calendar-setup.md) |

> **Where are my keys stored?** Exclusively on your local machine in `~/.config/drevel/` (Linux/macOS, mode `0600`) or `%APPDATA%\DreVel\` (Windows) — outside the repository, never uploaded anywhere, and never returned in plaintext to the browser.

> **Google AI Pro / Ultra subscribers:** DreVel authenticates via a **Gemini API key** from [Google AI Studio](https://aistudio.google.com/apikey). AI Pro/Ultra subscribers may claim monthly Google Cloud / GenAI developer credits inside AI Studio under the same Google account.

---

## Project Structure

```text
DreVel/
├── start_drevel.sh / .command / .bat   # One-click launchers (Linux, macOS, Windows)
├── config/default.toml                 # Safe default config (zero secrets)
├── data/fixtures/                      # OurAirports CSV (3,245+ airports) + offline reference catalogs
├── docs/                               # Architecture, Security Threat Model & Google Calendar OAuth guide
├── scripts/build_airports_dataset.py   # Reproducible OurAirports dataset builder (stdlib only)
├── src/drevel/
│   ├── agents/                         # Agent 1 (travel_planner), Agent 2 (review_analyst), Agent 3 (calendar_guardian)
│   ├── contracts/                      # Strict Pydantic v2 inter-agent contracts & Data Diode models
│   ├── core/                           # LLMRouter, SQLiteTTLCache, SettingsStore, OS user_paths & secret redaction
│   ├── data/                           # AirportIndex, hubs, travel_search, product_reviews, google_calendar, trust policy
│   ├── interfaces/                     # FastAPI Web UI (sticky nav, SK/EN, CSRF middleware) & Rich TUI
│   ├── orchestrator/                   # LangGraph StateGraph, SQLite checkpoints, SuiteOrchestrator
│   ├── bootstrap.py                    # Dependency injection container
│   └── cli.py                          # `drevel` CLI (`web`, `tui`, `setup`, `doctor`)
└── tests/                              # 90+ offline unit, contract, and integration tests
```

---

## Development, Quality Gates & Benchmarks

```bash
pip install -e ".[dev,web,gcal]"

# Unit, contract, integration & security tests (100% offline)
pytest -q

# Static analysis & linting
ruff check src tests scripts
mypy src/drevel

# Reproducible dealbreaker detection benchmark (30 EN/SK reviews incl. negations)
python scripts/eval_dealbreakers.py --min-f1 0.95
```

### Dealbreaker Detection Benchmark (`scripts/eval_dealbreakers.py`)

Evaluated on 30 bilingual (EN & SK) reviews covering all 4 hard-fail categories, inflected Slovak forms, clause-boundary mixed sentences (e.g., *"No bedbugs at all, however there was black mold in the shower"*), explicit negations (*"žiadne ploštice"*, *"bez plesne"*, *"free of cockroaches"*), and ordinary non-dealbreaker complaints:

| Category | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `bedbugs` | 5 | 0 | 0 | 100% | 100% | 100% |
| `mold` | 7 | 0 | 0 | 100% | 100% | 100% |
| `safety` | 4 | 0 | 0 | 100% | 100% | 100% |
| `hygiene` | 4 | 0 | 0 | 100% | 100% | 100% |
| **Overall (30 cases)** | **19** | **0** | **0** | **100%** | **100%** | **100% (FPR: 0%)** |

Regenerate the bundled OurAirports dataset (Public Domain):
```bash
python scripts/build_airports_dataset.py
```

---

## Third-Party Services, Privacy & Legal Disclaimers

DreVel is released under the **MIT License** ([LICENSE](LICENSE)). Because DreVel follows a **Bring Your Own Keys (BYOK)** model, each user is responsible for complying with the terms of service of any external API they choose to enable:

- **Google Gemini API:** Requires users to be 18+. Under Google's Gemini API Terms, **Free Tier** data may be used by Google to improve models and may be reviewed by humans, whereas **Paid Services** are not used for training. Users offering API clients in the EEA, Switzerland, or UK must follow Google's Paid Services rules. Calendar PII is blocked by DreVel's Privacy Boundary and `LLMRouter` privacy guard.
- **Google Places API (New):** In compliance with Google Maps Platform Terms § 3.2.3, live hotel reviews, place names, and URIs fetched from Google Places are **not cached** in local SQLite storage, and Google Maps + review author attributions are shown alongside results. API key health checks use the free ID-only `places.id` FieldMask.
- **Google Calendar API:** Personal OAuth clients operate locally under Google API Services User Data Policy (Limited Use). See [docs/google-calendar-setup.md](docs/google-calendar-setup.md) regarding Testing mode (7-day refresh token expiration) vs. personal production use.
- **SerpApi:** Key/quota health checks use the free `/account.json` endpoint without consuming searches. Users must comply with [SerpApi Terms](https://serpapi.com/legal).
- **OSRM:** `live_osrm_enabled` is `false` by default; `router.project-osrm.org` is strictly a non-commercial demo server.
- **OurAirports Data:** Public Domain ([ourairports.com/data](https://ourairports.com/data/)). See [data/fixtures/AIRPORTS_SOURCE.md](data/fixtures/AIRPORTS_SOURCE.md).
- **Local Models (Ollama / Llama):** Ollama is MIT-licensed; third-party model weights pulled via Ollama are governed by their respective licenses. No model weights are distributed in this repository.
- **Trademarks:** Provider names and homepage URLs in `data/fixtures/*.json` (e.g., Ryanair, Wizz Air, Booking.com, FlixBus, ZSSK) are nominative reference fixtures for offline demonstration only. DreVel is not affiliated with, endorsed by, or scraping any of those companies.
