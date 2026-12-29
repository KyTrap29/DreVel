# DreVel Architecture & Engineering Deep-Dive

This document explains how **DreVel (Dream traVel)** is structured, how data flows across its three agents, and the key software engineering patterns applied.

---

## 1. High-Level System Topology

```mermaid
flowchart TB
    subgraph Interfaces["User Interfaces (Local-Only)"]
        WEB["Web UI (FastAPI + Self-Contained HTML/JS)\n127.0.0.1 · Sticky Nav · CSRF/Host Middleware"]
        TUI["Terminal UI (Rich + prompt_toolkit)"]
        CLI["CLI (drevel setup | doctor | web | tui)"]
    end

    subgraph Orchestrator["Orchestration Layer (LangGraph)"]
        SVC["SuiteOrchestrator\nSQLite Checkpoints · Thread State · Selection & Booking API"]
        GRAPH["StateGraph\nSTART -> travel_node -> review_node -> calendar_node -> END"]
    end

    subgraph Agents["Specialized Agents"]
        A1["Agent 1: TravelPlannerAgent\nRegex + LLM NLP · Decimal Budget · VoT Feeder Optimization"]
        A2["Agent 2: ReviewAnalystAgent\nDeterministic Dealbreaker Heuristics + Unweighted LLM Pros/Cons"]
        A3["Agent 3: CalendarGuardianAgent\nStrict Privacy Boundary · Free Windows · SHA-256 HITL Approvals"]
    end

    subgraph Data["Data & Integration Layer"]
        AIR["AirportIndex\n3,245+ OurAirports · Haversine · Slovak Inflection"]
        SEARCH["CompositeTravelSearchConnector\nSerpApi Flights/Hotels · Google Places (No-Cache) · Offline Catalog"]
        PROD["ProductReviewSearchConnector\nSSRF-Guarded URL Parser · Gemini Grounding · SerpApi Fallback"]
        CAL["GoogleCalendarStorage (OAuth 2.0) / IcsCalendarStorage"]
        LLM["LLMRouter\nGemini / Ollama / OpenAI-Compatible · Privacy Guard · Retries · Cache"]
    end

    subgraph Storage["Local Storage (Outside Repo)"]
        PROF["OS User Profile (~/.config/drevel or %APPDATA%/DreVel)\n.env (0600) · user.toml · Google OAuth credentials/token"]
        SQL["Runtime SQLite (0600, WAL-free DELETE journal)\ncache.sqlite · approvals.sqlite · checkpoints.sqlite"]
    end

    Interfaces --> SVC
    SVC --> GRAPH
    GRAPH --> A1
    GRAPH --> A2
    GRAPH --> A3
    A1 --> SEARCH
    SEARCH --> AIR
    A1 -. non-PII .-> LLM
    A2 -. non-PII .-> LLM
    WEB --> PROD
    PROD --> A2
    A3 --> CAL
    SVC --> SQL
    CLI --> PROF
```

---

## 2. Core Engineering Decisions

### Typed Contracts & Data Diode (`src/drevel/contracts/`)
Every inter-agent boundary is enforced via strict **Pydantic v2** models (`ConfigDict(extra="forbid")`):
- `PrivacyFreeBusyResponse` physically forbids PII fields (`title`, `location`, `attendees`). Attempting to inject private calendar details raises a `ValidationError`.
- `BudgetEvaluation` enforces deterministic `Decimal` arithmetic (`ROUND_HALF_UP`) — never `float` — automatically normalizing round-trip airport feeders, per-person vs. party totals, and group discount tiers.
- `LodgingOption` models up to 3 accommodation choices with per-hotel review reports and dealbreaker flags so users retain full agency.

### Multi-Hotel Selection with Clean Guarantee (`src/drevel/data/travel_search.py`)
1. Queries up to 8 cheapest hotels from SerpApi Google Hotels (or 3 curated reference hotels in offline mode).
2. Evaluates reviews per hotel (live Google Places → inline Google Hotels → offline fixtures) using deterministic negation-aware dealbreaker heuristics (`detect_dealbreakers`).
3. Guarantees **at least 1 dealbreaker-free accommodation** among the 3 displayed options whenever one exists in the candidate pool, selects the cheapest clean hotel by default, and still lets the user override and select a cheaper hotel with a clear warning.

### Cryptographic Human-in-the-Loop Calendar Approvals (`src/drevel/agents/calendar_guardian/`)
- Every calendar write (rescheduling a conflict or one-click booking a free window) goes through `ApprovalStore` (a separate SQLite database).
- Generates a 256-bit random one-time token (`secrets.token_urlsafe(32)`), stores only its **SHA-256 hash**, enforces TTL expiry, and verifies tokens in constant time using `hmac.compare_digest` inside an atomic `BEGIN IMMEDIATE` transaction (preventing replay/double-spend).
- Raw approval tokens are **never persisted** in the LangGraph checkpoint database.

### 0 EUR Hybrid Cross-Site Product Reviews (`src/drevel/data/product_reviews.py`)
1. Accepts either a product name or a product URL.
2. For URLs, validates against SSRF (blocks loopback/private/link-local IPs and unsafe redirects), reads at most 512 KB of public HTML to parse `schema.org/Product` JSON-LD / `<title>` (never bypassing Cloudflare/CAPTCHA — falls back cleanly to URL slug extraction).
3. Searches independent websites via **Gemini Google Search Grounding** (`tools: [{"google_search": {}}]`, returning verified `groundingChunks` citations), automatically falling back to **SerpApi (`engine=google`)** if grounding is unavailable, and finally to manual offline text.

### Compliance-by-Design
- **Google Maps Platform ToS § 3.2.3:** Live Google Places reviews, names, and URIs are intentionally **not cached** in SQLite; `authorAttribution` and *Powered by Google / Google Maps* are displayed in both Web UI and TUI.
- **Zero-Core Web & GCal Separation:** FastAPI/Uvicorn (`[web]`) and Google API libraries (`[gcal]`) are optional extras; the core engine and TUI work independently.
