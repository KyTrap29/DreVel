from __future__ import annotations

HTML_SHELL = r"""<!doctype html>
<html lang="sk">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="drevel-csrf" content="__DREVEL_CSRF_TOKEN__" />
  <title>DreVel — Dream traVel</title>
  <style>
    :root {
      --bg: #0f172a;
      --surface: #1e293b;
      --surface-2: #0b1220;
      --border: #334155;
      --text: #e2e8f0;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --accent-hover: #0ea5e9;
      --ok: #22c55e;
      --warn: #f59e0b;
      --err: #ef4444;
      --radius: 10px;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }
    header {
      position: sticky;
      top: 0;
      z-index: 100;
      background: rgba(30, 41, 59, 0.92);
      backdrop-filter: blur(10px);
      -webkit-backdrop-filter: blur(10px);
      border-bottom: 1px solid var(--border);
      padding: 0.85rem 1.25rem;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      box-shadow: 0 4px 18px rgba(0, 0, 0, 0.25);
    }
    .brand { display: flex; align-items: center; gap: 0.65rem; }
    .brand h1 {
      font-size: 1.2rem;
      margin: 0;
      font-weight: 800;
      letter-spacing: -0.02em;
      background: linear-gradient(90deg, #38bdf8, #a78bfa);
      -webkit-background-clip: text;
      -webkit-text-fill-color: transparent;
    }
    .brand-sub { font-size: 0.78rem; color: var(--muted); font-weight: 500; }
    .badge {
      display: inline-block;
      font-size: 0.72rem;
      padding: 0.18rem 0.55rem;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--muted);
    }
    .badge.ok { border-color: var(--ok); color: #86efac; }
    .badge.warn { border-color: var(--warn); color: #fde68a; }
    .badge.err { border-color: var(--err); color: #fca5a5; }
    .badge.info { border-color: var(--accent); color: #7dd3fc; }
    .nav-bar { display: flex; align-items: center; gap: 0.45rem; flex-wrap: wrap; }
    button {
      background: var(--surface-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 0.45rem 0.85rem;
      cursor: pointer;
      font-size: 0.88rem;
      font-weight: 500;
      transition: background 0.15s, border-color 0.15s;
    }
    button:hover { border-color: var(--accent); }
    button.primary {
      background: var(--accent);
      color: #0b1220;
      border-color: var(--accent);
      font-weight: 600;
    }
    button.primary:hover { background: var(--accent-hover); }
    button.danger { border-color: var(--err); color: #fca5a5; }
    button.active-tab {
      background: rgba(56, 189, 248, 0.15);
      border-color: var(--accent);
      color: #7dd3fc;
    }
    main { width: 100%; max-width: 1040px; margin: 1.25rem auto 2rem; padding: 0 1rem; flex: 1; }
    footer {
      background: var(--surface);
      border-top: 1px solid var(--border);
      padding: 1rem 1.25rem;
      font-size: 0.8rem;
      color: var(--muted);
    }
    .footer-inner {
      max-width: 1040px;
      margin: 0 auto;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
    }
    .footer-links { display: flex; flex-wrap: wrap; gap: 0.85rem; align-items: center; }
    .panel {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 1.1rem 1.2rem;
      margin-bottom: 1rem;
    }
    .panel h2 { margin: 0 0 0.75rem; font-size: 1.05rem; }
    .panel h3 { margin: 0 0 0.5rem; font-size: 0.94rem; color: #cbd5e1; }
    .row { display: flex; gap: 0.6rem; flex-wrap: wrap; align-items: center; }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 0.85rem; }
    .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 0.85rem; }
    .hotel-card {
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 0.9rem;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 0.55rem;
    }
    .hotel-card.selected { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
    .hotel-card.has-db { border-color: var(--err); }
    input[type="text"], input[type="password"], input[type="number"], select, textarea {
      background: var(--surface-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 0.5rem 0.7rem;
      font-size: 0.9rem;
      font-family: inherit;
    }
    textarea { width: 100%; resize: vertical; }
    label { display: block; font-size: 0.82rem; color: var(--muted); margin-bottom: 0.25rem; }
    .field { margin-bottom: 0.75rem; }
    .field input, .field select { width: 100%; }
    .hint { font-size: 0.8rem; color: var(--muted); margin-top: 0.25rem; }
    .chips { display: flex; flex-wrap: wrap; gap: 0.45rem; margin-top: 0.5rem; }
    .chip {
      font-size: 0.8rem;
      padding: 0.28rem 0.65rem;
      border-radius: 999px;
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: #cbd5e1;
      cursor: pointer;
    }
    .chip:hover { border-color: var(--accent); color: #7dd3fc; }
    .reply-box {
      background: var(--surface-2);
      border-left: 3px solid var(--accent);
      border-radius: 6px;
      padding: 0.85rem 1rem;
      white-space: pre-wrap;
      margin-bottom: 0.85rem;
    }
    .chat-history {
      display: flex;
      flex-direction: column;
      gap: 0.65rem;
      max-height: 360px;
      overflow-y: auto;
      padding: 0.35rem 0.15rem;
      margin-bottom: 0.85rem;
    }
    .chat-bubble {
      max-width: 82%;
      padding: 0.65rem 0.9rem;
      border-radius: 12px;
      font-size: 0.9rem;
      line-height: 1.45;
    }
    .chat-text {
      white-space: pre-wrap;
      word-break: break-word;
    }
    .chat-bubble.user {
      align-self: flex-end;
      background: rgba(56, 189, 248, 0.16);
      border: 1px solid rgba(56, 189, 248, 0.4);
      color: #e0f2fe;
      border-bottom-right-radius: 4px;
    }
    .chat-bubble.assistant {
      align-self: flex-start;
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-bottom-left-radius: 4px;
    }
    .chat-meta {
      font-size: 0.72rem;
      color: var(--muted);
      margin-bottom: 0.2rem;
      display: flex;
      justify-content: space-between;
      gap: 0.5rem;
    }
    .alert {
      border-radius: 8px;
      padding: 0.8rem 1rem;
      margin-bottom: 0.85rem;
      border: 1px solid var(--border);
    }
    .alert.warn { background: rgba(245, 158, 11, 0.1); border-color: var(--warn); }
    .alert.err { background: rgba(239, 68, 68, 0.12); border-color: var(--err); }
    .alert.ok { background: rgba(34, 197, 94, 0.1); border-color: var(--ok); }
    table { width: 100%; border-collapse: collapse; font-size: 0.86rem; }
    th, td { text-align: left; padding: 0.45rem 0.5rem; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-weight: 600; }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    .hidden { display: none !important; }
    .status-line { font-size: 0.84rem; margin-top: 0.4rem; }
    .status-line.ok { color: #86efac; }
    .status-line.err { color: #fca5a5; }
    .status-line.warn { color: #fde68a; }
    pre.raw-json {
      background: var(--surface-2);
      padding: 0.75rem;
      border-radius: 6px;
      overflow-x: auto;
      font-size: 0.78rem;
      color: var(--muted);
    }
    .attribution {
      font-size: 0.78rem;
      color: var(--muted);
      margin-top: 0.5rem;
      border-top: 1px dashed var(--border);
      padding-top: 0.45rem;
    }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <h1>DreVel</h1>
      <span class="brand-sub">Dream traVel</span>
      <span class="badge info" data-i18n="local_badge">Local-first · 127.0.0.1</span>
      <span class="badge" id="active-llm-badge">LLM: ...</span>
    </div>
    <div class="nav-bar">
      <button type="button" class="active-tab" id="tab-btn-planner" data-tab="planner" data-i18n="tab_planner">Plánovač</button>
      <button type="button" id="tab-btn-reviews" data-tab="reviews" data-i18n="tab_reviews">Recenzie</button>
      <button type="button" id="tab-btn-settings" data-tab="settings" data-i18n="tab_settings">Nastavenia</button>
      <button type="button" id="lang-toggle">EN</button>
    </div>
  </header>

  <main>
    <!-- PLANNER TAB -->
    <div id="tab-planner">
      <section class="panel">
        <div class="row" style="justify-content:space-between; margin-bottom:0.65rem;">
          <h2 style="margin:0;" data-i18n="planner_title">Plánovanie dovolenky</h2>
          <div class="row">
            <label for="thread_id" style="margin:0;" data-i18n="thread_label">Vlákno:</label>
            <input type="text" id="thread_id" value="default" style="width:130px;" />
            <button type="button" id="reset-thread-btn" data-i18n="new_trip">Nová cesta</button>
          </div>
        </div>
        <form id="turn-form" class="row">
          <input type="text" id="message" style="flex:1; min-width:240px;" required
                 data-i18n-placeholder="message_placeholder"
                 placeholder="Napr. Chcem ísť z Prešova do Ríma na 3 noci, 2 osoby, rozpočet 600 eur" />
          <button type="submit" class="primary" id="send-btn" data-i18n="send">Odoslať</button>
        </form>
        <div class="chips" id="example-chips"></div>
      </section>

      <div id="planner-results" class="hidden">
        <section class="panel">
          <div class="row" style="justify-content:space-between; margin-bottom:0.5rem;">
            <h3 style="margin:0;" data-i18n="conversation_title">Konverzácia</h3>
            <span class="badge" id="result-status-badge"></span>
          </div>
          <div class="chat-history" id="chat-history"></div>
          <div class="reply-box hidden" id="reply-text"></div>
          <div id="warnings-box"></div>
          <div id="safety-box"></div>

          <!-- Approval box for calendar conflict -->
          <div id="approval-box" class="alert warn hidden">
            <p id="approval-info" style="margin:0 0 0.6rem;"></p>
            <div class="row">
              <button type="button" class="primary" id="approve-btn" data-i18n="approve">Schváliť presun</button>
              <button type="button" class="danger" id="reject-btn" data-i18n="reject">Zamietnuť</button>
            </div>
          </div>

          <!-- Confirm box for new non-conflicting calendar event -->
          <div id="confirm-write-box" class="alert ok hidden">
            <p id="confirm-write-info" style="margin:0 0 0.6rem;"></p>
            <button type="button" class="primary" id="confirm-write-btn" data-i18n="save_to_calendar">Zapísať výlet do kalendára</button>
          </div>
        </section>

        <section class="panel hidden" id="lodging-options-card">
          <h3 data-i18n="lodging_options_title">Možnosti ubytovania (výber z 3 · min. 1 bez dealbreakera)</h3>
          <div class="grid-3" id="lodging-options-grid"></div>
        </section>

        <div class="grid-2">
          <section class="panel hidden" id="budget-card">
            <h3 data-i18n="budget_title">Rozpočtový súčet</h3>
            <div id="budget-body"></div>
          </section>

          <section class="panel hidden" id="calendar-card">
            <h3 data-i18n="calendar_title">Kalendár (bez PII)</h3>
            <div id="calendar-body"></div>
            <div class="chips" id="free-windows-chips"></div>
          </section>
        </div>

        <section class="panel hidden" id="review-card">
          <h3 id="review-card-title" data-i18n="reviews_title">Analýza recenzií (Agent 2)</h3>
          <div id="review-body"></div>
        </section>

        <section class="panel hidden" id="sources-card">
          <h3 data-i18n="sources_title">Overené zdroje</h3>
          <div id="sources-body"></div>
        </section>

        <details class="panel">
          <summary style="cursor:pointer; color:var(--muted); font-size:0.85rem;" data-i18n="raw_json_toggle">Zobraziť JSON odpoveď</summary>
          <pre id="output" class="raw-json" style="margin-top:0.65rem;"></pre>
        </details>
      </div>
    </div>

    <!-- STANDALONE REVIEWS TAB -->
    <div id="tab-reviews" class="hidden">
      <section class="panel">
        <h2 data-i18n="product_search_title">Automatické recenzie produktu naprieč webom (0 €)</h2>
        <p class="hint" style="margin:0 0 0.75rem;" data-i18n="product_search_hint">
          Zadaj názov produktu alebo vlož link na produkt (napr. Alza, Amazon, Heureka). Agent vyhľadá plusy a mínusy aj z iných nezávislých stránok cez Gemini Google Search / SerpApi.
        </p>
        <form id="product-search-form" class="row">
          <input type="text" id="product_query_or_url" style="flex:1; min-width:240px;" required
                 data-i18n-placeholder="product_query_placeholder"
                 placeholder="Napr. Sony WH-1000XM5 alebo https://www.alza.sk/..." />
          <button type="submit" class="primary" id="product-search-btn" data-i18n="product_search_btn">Vyhľadať a analyzovať</button>
        </form>
        <div id="product-search-result" style="margin-top:1rem;"></div>
      </section>

      <details class="panel">
        <summary style="cursor:pointer; font-weight:600;" data-i18n="standalone_title">Alebo analyzovať vlastný vložený text recenzií (offline)</summary>
        <form id="review-form" style="margin-top:0.85rem;">
          <div class="field">
            <label for="target_name" data-i18n="target_name_label">Názov hotela / ubytovania / produktu</label>
            <input type="text" id="target_name" placeholder="Hotel Roma Centro" required />
          </div>
          <div class="field">
            <label for="review_text" data-i18n="review_text_label">Text recenzie (viac recenzií oddeľ prázdnym riadkom)</label>
            <textarea id="review_text" rows="4" placeholder="Clean room, friendly staff..." required></textarea>
          </div>
          <button type="submit" class="primary" data-i18n="analyze_btn">Analyzovať recenzie</button>
        </form>
        <div id="standalone-review-result" style="margin-top:1rem;"></div>
        <pre id="review-output" class="raw-json hidden"></pre>
      </details>
    </div>

    <!-- SETTINGS TAB -->
    <div id="tab-settings" class="hidden">
      <section class="panel">
        <div class="row" style="justify-content:space-between;">
          <div>
            <h2 style="margin:0;" data-i18n="settings_title">Nastavenia účtov a API kľúčov</h2>
            <p class="hint" data-i18n="settings_subtitle">
              Kľúče sa ukladajú iba lokálne do používateľského profilu OS mimo repozitára (práva 600) a nikdy sa nevracajú späť do prehliadača v plnom tvare.
            </p>
            <p class="hint" id="storage-dir-line" style="margin:0.2rem 0 0;"></p>
          </div>
          <button type="button" id="run-doctor-btn" data-i18n="check_all">Otestovať všetky služby</button>
        </div>
        <div id="doctor-summary" style="margin-top:0.65rem;"></div>
      </section>

      <form id="settings-form">
        <!-- Primary LLM -->
        <section class="panel">
          <h3 data-i18n="sec_llm">1. Hlavný AI poskytovateľ (LLM)</h3>
          <div class="grid-2">
            <div class="field">
              <label for="llm_provider" data-i18n="provider_label">Poskytovateľ</label>
              <select id="llm_provider">
                <option value="gemini">Google Gemini API</option>
                <option value="ollama">Ollama (lokálne)</option>
                <option value="openai_compatible">OpenAI / OpenAI-compatible</option>
              </select>
            </div>
            <div class="field">
              <label for="llm_base_url">Base URL</label>
              <input type="text" id="llm_base_url" />
            </div>
          </div>

          <div class="grid-2">
            <div class="field" id="gemini-key-wrap">
              <label for="gemini_api_key">GEMINI_API_KEY <span class="badge" id="gemini_key_badge"></span></label>
              <div class="row">
                <input type="password" id="gemini_api_key" style="flex:1;" autocomplete="off"
                       data-i18n-placeholder="key_leave_blank" placeholder="Nechaj prázdne pre zachovanie aktuálneho kľúča" />
                <button type="button" id="clear-gemini-key" data-i18n="clear_btn">Vymazať</button>
              </div>
              <p class="hint">
                <span data-i18n="gemini_key_hint">Získaš v Google AI Studio:</span>
                <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener">aistudio.google.com/apikey</a>
              </p>
            </div>

            <div class="field" id="openai-key-wrap">
              <label for="openai_api_key">OPENAI_API_KEY <span class="badge" id="openai_key_badge"></span></label>
              <div class="row">
                <input type="password" id="openai_api_key" style="flex:1;" autocomplete="off"
                       data-i18n-placeholder="key_leave_blank" placeholder="Nechaj prázdne pre zachovanie aktuálneho kľúča" />
                <button type="button" id="clear-openai-key" data-i18n="clear_btn">Vymazať</button>
              </div>
            </div>
          </div>

          <div class="grid-2">
            <div class="field">
              <label for="llm_model" data-i18n="model_label">Model</label>
              <div class="row">
                <input type="text" id="llm_model" list="llm-models-datalist" style="flex:1;" />
                <datalist id="llm-models-datalist"></datalist>
                <button type="button" id="test-llm-btn" data-i18n="test_load_models">Otestovať &amp; načítať modely</button>
              </div>
              <div id="llm-check-status" class="status-line"></div>
            </div>
          </div>
        </section>

        <!-- Travel Search & Reviews APIs -->
        <section class="panel">
          <h3 data-i18n="sec_search">2. Živé ceny a recenzie (voliteľné)</h3>
          <div class="grid-2">
            <div class="field">
              <label for="serpapi_api_key">SERPAPI_API_KEY <span class="badge" id="serpapi_key_badge"></span></label>
              <div class="row">
                <input type="password" id="serpapi_api_key" style="flex:1;" autocomplete="off"
                       data-i18n-placeholder="key_leave_blank" placeholder="Nechaj prázdne pre zachovanie" />
                <button type="button" id="test-serpapi-btn" data-i18n="test_btn">Otestovať</button>
                <button type="button" id="clear-serpapi-key" data-i18n="clear_btn">Vymazať</button>
              </div>
              <p class="hint"><a href="https://serpapi.com" target="_blank" rel="noopener">serpapi.com</a> – <span data-i18n="serpapi_hint">Google Flights &amp; Hotels (test používa bezplatný /account.json)</span></p>
              <div id="serpapi-check-status" class="status-line"></div>
            </div>

            <div class="field">
              <label for="google_places_api_key">GOOGLE_PLACES_API_KEY <span class="badge" id="places_key_badge"></span></label>
              <div class="row">
                <input type="password" id="google_places_api_key" style="flex:1;" autocomplete="off"
                       data-i18n-placeholder="key_leave_blank" placeholder="Nechaj prázdne pre zachovanie" />
                <button type="button" id="test-places-btn" data-i18n="test_btn">Otestovať</button>
                <button type="button" id="clear-places-key" data-i18n="clear_btn">Vymazať</button>
              </div>
              <p class="hint" data-i18n="places_hint">Google Cloud Console → Places API (New)</p>
              <div id="places-check-status" class="status-line"></div>
            </div>
          </div>
        </section>

        <!-- Google Calendar -->
        <section class="panel">
          <h3 data-i18n="sec_calendar">3. Kalendár (Google Calendar / .ics)</h3>
          <div class="grid-2">
            <div class="field">
              <label for="cal_backend" data-i18n="cal_backend_label">Backend</label>
              <select id="cal_backend">
                <option value="auto">auto (Google Calendar -> .ics fallback)</option>
                <option value="google">google (Google Calendar OAuth)</option>
                <option value="ics">ics (lokálny .ics súbor)</option>
              </select>
            </div>
            <div class="field">
              <label for="cal_id">Calendar ID</label>
              <input type="text" id="cal_id" value="primary" />
            </div>
          </div>
          <div class="row" style="margin-bottom:0.65rem;">
            <span class="badge" id="gcal-creds-badge">Credentials: ...</span>
            <span class="badge" id="gcal-token-badge">OAuth token: ...</span>
            <button type="button" id="test-gcal-btn" data-i18n="test_btn">Otestovať</button>
            <button type="button" id="oauth-gcal-btn" data-i18n="connect_gcal">Pripojiť Google Calendar (OAuth)</button>
          </div>
          <div class="field">
            <label for="gcal_creds_json" data-i18n="gcal_paste_label">Vložiť obsah Google OAuth Desktop credentials JSON (voliteľné)</label>
            <textarea id="gcal_creds_json" rows="3" placeholder='{"installed": {"client_id": "...", "client_secret": "..."}}'></textarea>
            <button type="button" id="upload-gcal-creds-btn" style="margin-top:0.4rem;" data-i18n="save_creds_btn">Uložiť credentials JSON</button>
          </div>
          <div id="gcal-check-status" class="status-line"></div>
        </section>

        <!-- Preferences -->
        <section class="panel">
          <h3 data-i18n="sec_prefs">4. Predvoľby rozhrania a rozpočtu</h3>
          <div class="grid-2">
            <div class="field">
              <label for="ui_language" data-i18n="ui_lang_label">Predvolený jazyk</label>
              <select id="ui_language">
                <option value="sk">Slovenčina (sk)</option>
                <option value="en">English (en)</option>
              </select>
            </div>
            <div class="field">
              <label for="budget_vot" data-i18n="vot_label">Hodnota času (VoT, EUR/hod.)</label>
              <input type="text" id="budget_vot" value="12.00" />
            </div>
          </div>
        </section>

        <div class="row">
          <button type="submit" class="primary" id="save-settings-btn" data-i18n="save_settings">Uložiť nastavenia a aplikovať</button>
          <span id="save-settings-status" class="status-line"></span>
        </div>
      </form>
    </div>
  </main>

  <footer>
    <div class="footer-inner">
      <div>
        <strong style="color:var(--text);">DreVel</strong> (Dream traVel) ·
        <span data-i18n="footer_license">MIT License · Dáta letísk: OurAirports (Public Domain) · BYOK APIs (Google Gemini, Places/Maps, Calendar, SerpApi)</span>
      </div>
      <div class="footer-links">
        <a id="footer-github-link" href="__DREVEL_REPO_URL__" target="_blank" rel="noopener" data-i18n="footer_github">GitHub repozitár</a>
        <a id="footer-license-link" href="__DREVEL_REPO_URL__/blob/main/LICENSE" target="_blank" rel="noopener">MIT License</a>
      </div>
    </div>
  </footer>

  <script>
    const I18N = {
      sk: {
        local_badge: "Lokálne · 127.0.0.1",
        tab_planner: "Plánovač",
        tab_reviews: "Recenzie",
        tab_settings: "Nastavenia",
        planner_title: "Plánovanie dovolenky",
        thread_label: "Vlákno:",
        new_trip: "Nová cesta",
        message_placeholder: "Napr. Chcem ísť z Prešova do Ríma na 3 noci, 2 osoby, rozpočet 600 eur",
        send: "Odoslať",
        assistant_reply: "Odpoveď agenta",
        conversation_title: "Konverzácia",
        role_user: "Ty",
        role_assistant: "DreVel",
        approve: "Schváliť presun",
        reject: "Zamietnuť",
        save_to_calendar: "Zapísať výlet do kalendára",
        lodging_options_title: "Možnosti ubytovania (výber z 3 · min. 1 bez dealbreakera)",
        hotel_clean: "Bez dealbreakera",
        hotel_dealbreaker: "DEALBREAKER – tvoje rozhodnutie",
        hotel_selected: "Vybrané",
        hotel_choose: "Vybrať toto ubytovanie",
        product_search_title: "Automatické recenzie produktu naprieč webom (0 €)",
        product_search_hint: "Zadaj názov produktu alebo vlož link na produkt. Agent zistí názov a vyhľadá plusy a mínusy aj na iných stránkach (Gemini Google Search / SerpApi).",
        product_query_placeholder: "Napr. Sony WH-1000XM5 alebo https://www.alza.sk/...",
        product_search_btn: "Vyhľadať a analyzovať",
        checked_sites: "Prejdené stránky a zdroje",
        budget_title: "Rozpočtový súčet",
        calendar_title: "Kalendár (bez PII)",
        reviews_title: "Analýza recenzií (Agent 2)",
        sources_title: "Overené zdroje",
        raw_json_toggle: "Zobraziť JSON odpoveď",
        standalone_title: "Standalone analýza recenzií (Agent 2)",
        target_name_label: "Názov hotela / ubytovania / služby",
        review_text_label: "Text recenzie (viac recenzií oddeľ prázdnym riadkom)",
        analyze_btn: "Analyzovať recenzie",
        settings_title: "Nastavenia účtov a API kľúčov",
        settings_subtitle: "Kľúče sa ukladajú iba lokálne do používateľského profilu OS (mimo git repozitára, práva 600) a nikdy sa neposielajú späť do prehliadača v plnom tvare.",
        footer_license: "MIT License · Letiská: OurAirports (Public Domain) · BYOK APIs (Gemini, Google Maps/Places, Calendar, SerpApi)",
        footer_github: "GitHub repozitár",
        check_all: "Otestovať všetky služby",
        sec_llm: "1. Hlavný AI poskytovateľ (LLM)",
        provider_label: "Poskytovateľ",
        key_leave_blank: "Nechaj prázdne pre zachovanie aktuálneho kľúča",
        clear_btn: "Vymazať",
        gemini_key_hint: "Získaš v Google AI Studio:",
        model_label: "Model",
        test_load_models: "Otestovať & načítať modely",
        sec_search: "2. Živé ceny a recenzie (voliteľné)",
        test_btn: "Otestovať",
        serpapi_hint: "Google Flights & Hotels (test používa bezplatný /account.json)",
        places_hint: "Google Cloud Console → Places API (New)",
        sec_calendar: "3. Kalendár (Google Calendar / .ics)",
        cal_backend_label: "Backend",
        connect_gcal: "Pripojiť Google Calendar (OAuth)",
        gcal_paste_label: "Vložiť obsah Google OAuth Desktop credentials JSON (voliteľné)",
        save_creds_btn: "Uložiť credentials JSON",
        sec_prefs: "4. Predvoľby rozhrania a rozpočtu",
        ui_lang_label: "Predvolený jazyk",
        vot_label: "Hodnota času (VoT, EUR/hod.)",
        save_settings: "Uložiť nastavenia a aplikovať",
        examples: [
          "Chcem ísť z Prešova do Ríma na 3 noci, 2 osoby, rozpočet 600 eur",
          "Z Bratislavy do Splitu na 4 noci v júni, 2 osoby",
          "Z Košíc do Budapešti na víkend, solo"
        ],
        not_set: "nenastavený",
        free_cal_msg: "Termín je v kalendári voľný. Chceš výlet zapísať do kalendára?",
        click_window_hint: "Kliknutím na termín sa dovolenka rovno zapíše do kalendára:",
        booking_window: "Zapisujem dovolenku do kalendára...",
        approval_msg: (d, p, r) => `Kolízia v kalendári dňa ${d} (priorita ${p}). Dôvod: ${r}`,
        safety_label: "Bezpečnosť destinácie",
        pros: "Plusy",
        cons: "Mínusy",
        dealbreakers: "Dealbreakery (HARD-FAIL)",
        maps_attr: "Recenzie a údaje o miestach: Powered by Google / Google Maps",
        saved_ok: "Nastavenia uložené a aplikované.",
        reset_ok: "Kontext vlákna bol vymazaný."
      },
      en: {
        local_badge: "Local-first · 127.0.0.1",
        tab_planner: "Planner",
        tab_reviews: "Reviews",
        tab_settings: "Settings",
        planner_title: "Trip Planner",
        thread_label: "Thread:",
        new_trip: "New trip",
        message_placeholder: "e.g. From Bratislava to Rome for 3 nights, 2 people, budget 600 eur",
        send: "Send",
        assistant_reply: "Agent Reply",
        conversation_title: "Conversation",
        role_user: "You",
        role_assistant: "DreVel",
        approve: "Approve reschedule",
        reject: "Reject",
        save_to_calendar: "Save trip to calendar",
        lodging_options_title: "Accommodation Options (choose from 3 · at least 1 clean)",
        hotel_clean: "No dealbreaker",
        hotel_dealbreaker: "DEALBREAKER – your choice",
        hotel_selected: "Selected",
        hotel_choose: "Select this accommodation",
        product_search_title: "Automatic Cross-Site Product Reviews (0 EUR)",
        product_search_hint: "Enter a product name or paste a product URL. The agent identifies the product and searches independent websites & forums for pros and cons (Gemini Google Search / SerpApi).",
        product_query_placeholder: "e.g. Sony WH-1000XM5 or https://www.amazon.com/...",
        product_search_btn: "Search & Analyze",
        checked_sites: "Checked websites & sources",
        budget_title: "Budget Summary",
        calendar_title: "Calendar (PII-free)",
        reviews_title: "Review Analysis (Agent 2)",
        sources_title: "Verified Sources",
        raw_json_toggle: "Show raw JSON response",
        standalone_title: "Standalone Review Analysis (Agent 2)",
        target_name_label: "Hotel / accommodation / product name",
        review_text_label: "Review text (separate multiple reviews with a blank line)",
        analyze_btn: "Analyze reviews",
        settings_title: "Accounts & API Keys",
        settings_subtitle: "API keys are stored locally in your OS user profile (outside the git repository, mode 600) and are never sent back to the browser in plaintext.",
        footer_license: "MIT License · Airports: OurAirports (Public Domain) · BYOK APIs (Gemini, Google Maps/Places, Calendar, SerpApi)",
        footer_github: "GitHub Repository",
        check_all: "Test all services",
        sec_llm: "1. Primary AI Provider (LLM)",
        provider_label: "Provider",
        key_leave_blank: "Leave blank to keep existing key",
        clear_btn: "Clear",
        gemini_key_hint: "Get your key in Google AI Studio:",
        model_label: "Model",
        test_load_models: "Test & load models",
        sec_search: "2. Live Prices & Reviews (optional)",
        test_btn: "Test",
        serpapi_hint: "Google Flights & Hotels (test uses free /account.json)",
        places_hint: "Google Cloud Console → Places API (New)",
        sec_calendar: "3. Calendar (Google Calendar / .ics)",
        cal_backend_label: "Backend",
        connect_gcal: "Connect Google Calendar (OAuth)",
        gcal_paste_label: "Paste Google OAuth Desktop credentials JSON (optional)",
        save_creds_btn: "Save credentials JSON",
        sec_prefs: "4. Interface & Budget Preferences",
        ui_lang_label: "Default language",
        vot_label: "Value of Time (VoT, EUR/hour)",
        save_settings: "Save & Apply Settings",
        examples: [
          "From Bratislava to Rome for 3 nights, 2 people, budget 600 eur",
          "From Vienna to Split for 4 nights in June, 2 people",
          "From Presov to Budapest for 2 nights, solo"
        ],
        not_set: "not set",
        free_cal_msg: "Dates are free in your calendar. Save this trip to calendar?",
        click_window_hint: "Click a date window to save the trip directly to your calendar:",
        booking_window: "Saving trip to calendar...",
        approval_msg: (d, p, r) => `Calendar conflict on ${d} (priority ${p}). Reason: ${r}`,
        safety_label: "Destination Safety",
        pros: "Pros",
        cons: "Cons",
        dealbreakers: "Dealbreakers (HARD-FAIL)",
        maps_attr: "Place reviews and details: Powered by Google / Google Maps",
        saved_ok: "Settings saved and applied.",
        reset_ok: "Conversation thread reset."
      }
    };

    const PROVIDER_DEFAULTS = {
      gemini: { base_url: "https://generativelanguage.googleapis.com", model: "gemini-flash-latest" },
      ollama: { base_url: "http://127.0.0.1:11434", model: "llama3.2:3b" },
      openai_compatible: { base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" }
    };

    let lang = localStorage.getItem("tpa_lang") || "sk";
    let pendingApproval = null;
    let pendingCalendarWrite = null;
    const clearedSecrets = new Set();
    const CSRF_TOKEN = (document.querySelector('meta[name="drevel-csrf"]') || {}).content || "";

    function chatStorageKey() {
      const tid = (document.getElementById("thread_id")?.value || "default").trim() || "default";
      return `drevel_chat_${tid}`;
    }

    function loadChatHistory() {
      try {
        const raw = localStorage.getItem(chatStorageKey());
        const arr = raw ? JSON.parse(raw) : [];
        return Array.isArray(arr) ? arr : [];
      } catch {
        return [];
      }
    }

    function saveChatHistory(entries) {
      try {
        localStorage.setItem(chatStorageKey(), JSON.stringify(entries.slice(-40)));
      } catch {}
    }

    function renderChatHistory() {
      const t = I18N[lang] || I18N.sk;
      const box = document.getElementById("chat-history");
      if (!box) return;
      const entries = loadChatHistory();
      box.innerHTML = entries.map(item =>
        `<div class="chat-bubble ${item.role === 'user' ? 'user' : 'assistant'}">` +
          `<div class="chat-meta"><strong>${esc(item.role === 'user' ? t.role_user : t.role_assistant)}</strong><span>${esc(item.time || "")}</span></div>` +
          `<div class="chat-text">${esc(item.text)}</div>` +
        `</div>`
      ).join("");
      box.scrollTop = box.scrollHeight;
    }

    function appendChatMessage(role, text) {
      if (!text) return;
      const entries = loadChatHistory();
      const now = new Date();
      const hh = String(now.getHours()).padStart(2, "0");
      const mm = String(now.getMinutes()).padStart(2, "0");
      entries.push({ role, text, time: `${hh}:${mm}` });
      saveChatHistory(entries);
      renderChatHistory();
    }

    function postJson(url, body) {
      return fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-DreVel-CSRF": CSRF_TOKEN,
        },
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    }

    function esc(s) {
      return String(s ?? "").replace(/[&<>"']/g, c => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }[c]));
    }

    function applyI18n() {
      const t = I18N[lang] || I18N.sk;
      document.documentElement.lang = lang;
      document.getElementById("lang-toggle").textContent = lang === "sk" ? "EN" : "SK";
      document.querySelectorAll("[data-i18n]").forEach(el => {
        const key = el.getAttribute("data-i18n");
        if (t[key]) el.textContent = t[key];
      });
      document.querySelectorAll("[data-i18n-placeholder]").forEach(el => {
        const key = el.getAttribute("data-i18n-placeholder");
        if (t[key]) el.setAttribute("placeholder", t[key]);
      });
      const chips = document.getElementById("example-chips");
      chips.innerHTML = "";
      t.examples.forEach(ex => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "chip";
        btn.textContent = ex;
        btn.addEventListener("click", () => {
          document.getElementById("message").value = ex;
          document.getElementById("message").focus();
        });
        chips.appendChild(btn);
      });
    }

    document.getElementById("lang-toggle").addEventListener("click", () => {
      lang = lang === "sk" ? "en" : "sk";
      localStorage.setItem("tpa_lang", lang);
      applyI18n();
    });

    function switchTab(name) {
      ["planner", "reviews", "settings"].forEach(tab => {
        document.getElementById(`tab-${tab}`).classList.toggle("hidden", tab !== name);
        document.getElementById(`tab-btn-${tab}`).classList.toggle("active-tab", tab === name);
      });
      if (name === "settings") loadSettings();
    }
    document.querySelectorAll("[data-tab]").forEach(btn => {
      btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
    });

    // --- Planner rendering ---
    function renderReviewHtml(report, showMapsAttr) {
      const t = I18N[lang] || I18N.sk;
      let html = "";
      if (report.freshness_note) html += `<p class="hint" style="margin:0 0 0.35rem;">${esc(report.freshness_note)}</p>`;
      if (report.seasonality_note) html += `<p class="hint" style="margin:0 0 0.5rem;">${esc(report.seasonality_note)}</p>`;
      if (report.dealbreakers && report.dealbreakers.length) {
        html += `<div class="alert err"><strong>${esc(t.dealbreakers)}:</strong><ul>` +
          report.dealbreakers.map(d => `<li><strong>[${esc(d.category)}]</strong> ${esc(d.evidence_excerpt)}</li>`).join("") +
          `</ul></div>`;
      }
      html += `<div class="grid-2"><div><strong>${esc(t.pros)} (${(report.pros||[]).length})</strong><ul>` +
        ((report.pros && report.pros.length) ? report.pros.map(p => `<li>${esc(p)}</li>`).join("") : "<li>—</li>") +
        `</ul></div><div><strong>${esc(t.cons)} (${(report.cons||[]).length})</strong><ul>` +
        ((report.cons && report.cons.length) ? report.cons.map(c => `<li>${esc(c)}</li>`).join("") : "<li>—</li>") +
        `</ul></div></div>`;
      const attrs = (report.attributions || []).slice();
      if (showMapsAttr && !attrs.some(a => a.toLowerCase().includes("google"))) {
        attrs.unshift(t.maps_attr);
      }
      if (attrs.length) {
        html += `<div class="attribution">${attrs.map(a => esc(a)).join(" · ")}</div>`;
      }
      return html;
    }

    function renderTurn(data, options = {}) {
      const t = I18N[lang] || I18N.sk;
      document.getElementById("planner-results").classList.remove("hidden");
      document.getElementById("output").textContent = JSON.stringify(data, null, 2);
      document.getElementById("reply-text").textContent = data.reply || "";
      if (options.recordAssistant !== false && data.reply) {
        appendChatMessage("assistant", data.reply);
      } else {
        renderChatHistory();
      }

      const statusBadge = document.getElementById("result-status-badge");
      statusBadge.textContent = data.status || "completed";
      statusBadge.className = "badge " + (
        data.status === "completed" ? "ok" :
        data.status === "awaiting_approval" ? "warn" : "err"
      );

      // Warnings
      const warnBox = document.getElementById("warnings-box");
      warnBox.innerHTML = (data.warnings || []).map(w =>
        `<div class="alert warn" style="padding:0.5rem 0.75rem; font-size:0.86rem;">${esc(w)}</div>`
      ).join("");

      // Safety status
      const safetyBox = document.getElementById("safety-box");
      if (data.safety_status && data.safety_status.level) {
        const lvl = String(data.safety_status.level);
        const cls = ["low", "normal", "safe"].includes(lvl.toLowerCase()) ? "ok" : "warn";
        safetyBox.innerHTML = `<div class="alert ${cls}" style="padding:0.5rem 0.75rem; font-size:0.86rem;">
          <strong>${esc(t.safety_label)} (${esc(data.safety_status.destination || "")}):</strong>
          <span class="badge ${cls}">${esc(lvl)}</span> ${esc(data.safety_status.summary || "")}
        </div>`;
      } else {
        safetyBox.innerHTML = "";
      }

      // Approval (conflict)
      const approvalBox = document.getElementById("approval-box");
      if (data.status === "awaiting_approval" && data.approval_request) {
        const req = data.approval_request;
        pendingApproval = { thread_id: data.thread_id, approval_id: req.action_id };
        document.getElementById("approval-info").textContent =
          t.approval_msg(req.event_date, req.priority, req.reason);
        approvalBox.classList.remove("hidden");
      } else {
        pendingApproval = null;
        approvalBox.classList.add("hidden");
      }

      // Confirm new non-conflicting calendar event
      const confirmBox = document.getElementById("confirm-write-box");
      const proposed = data.metadata && data.metadata.proposed_calendar_write;
      if (data.status === "completed" && data.free_busy && !data.free_busy.is_busy && proposed) {
        pendingCalendarWrite = { thread_id: data.thread_id, calendar_request: proposed };
        document.getElementById("confirm-write-info").textContent = t.free_cal_msg;
        confirmBox.classList.remove("hidden");
      } else {
        pendingCalendarWrite = null;
        confirmBox.classList.add("hidden");
      }

      // Lodging options (3 choices, at least 1 clean, user can pick any including dealbreaker)
      const lodgingCard = document.getElementById("lodging-options-card");
      const lodgingGrid = document.getElementById("lodging-options-grid");
      const opts = data.lodging_options || [];
      if (opts.length) {
        lodgingCard.classList.remove("hidden");
        lodgingGrid.innerHTML = "";
        opts.forEach((opt) => {
          const card = document.createElement("div");
          card.className = "hotel-card" + (opt.is_selected ? " selected" : "") + (opt.has_dealbreaker ? " has-db" : "");
          const dbList = (opt.review_report && opt.review_report.dealbreakers) || [];
          const dbText = dbList.map(d => `[${esc(d.category)}] ${esc(d.evidence_excerpt)}`).join("; ");
          const statusBadge = opt.has_dealbreaker
            ? `<span class="badge err">${esc(t.hotel_dealbreaker)}</span>`
            : `<span class="badge ok">${esc(t.hotel_clean)}</span>`;
          const linkHtml = opt.source_url
            ? `<a href="${esc(opt.source_url)}" target="_blank" rel="noopener">${esc(opt.provider)}</a>`
            : esc(opt.provider);
          card.innerHTML = `
            <div>
              <div class="row" style="justify-content:space-between; align-items:flex-start;">
                <strong>${esc(opt.hotel_name)}</strong>
                <span class="badge info">${esc(opt.total_eur)} EUR</span>
              </div>
              <div class="row" style="margin-top:0.4rem;">
                ${statusBadge}
                <span class="badge">${linkHtml}</span>
              </div>
              ${dbText ? `<p class="hint" style="color:#fca5a5; margin:0.45rem 0 0;">${dbText}</p>` : ""}
            </div>
            <div>
              <button type="button" class="${opt.is_selected ? '' : 'primary'}" ${opt.is_selected ? 'disabled' : ''} data-option-id="${esc(opt.option_id)}" style="width:100%;">
                ${esc(opt.is_selected ? t.hotel_selected : t.hotel_choose)}
              </button>
            </div>
          `;
          const btn = card.querySelector("button[data-option-id]");
          if (btn && !opt.is_selected) {
            btn.addEventListener("click", async () => {
              btn.disabled = true;
              const resp = await postJson("/api/lodging/select", {
                  thread_id: data.thread_id || document.getElementById("thread_id").value.trim() || "default",
                  option_id: opt.option_id,
                });
              renderTurn(await resp.json());
            });
          }
          lodgingGrid.appendChild(card);
        });
      } else {
        lodgingCard.classList.add("hidden");
      }

      // Budget card
      const budgetCard = document.getElementById("budget-card");
      if (data.budget) {
        const b = data.budget;
        budgetCard.classList.remove("hidden");
        document.getElementById("budget-body").innerHTML = `<table>
          <tr><td>Party</td><td>${esc(b.party.mode)} (${esc(b.party.headcount)})</td></tr>
          <tr><td>Feeder</td><td>${esc(b.feeder_to_airport.mode)} ${b.feeder_to_airport.provider ? "(" + esc(b.feeder_to_airport.provider) + ")" : ""} — ${esc(b.feeder_to_airport.amount_eur)} EUR</td></tr>
          <tr><td>Main transport</td><td>${esc(b.main_transport.mode)} ${b.main_transport.provider ? "(" + esc(b.main_transport.provider) + ")" : ""} — ${esc(b.main_transport.amount_eur)} EUR</td></tr>
          <tr><td>Lodging</td><td>${esc(b.lodging_total)} EUR</td></tr>
          ${Number(b.discount_eur) > 0 ? `<tr><td>Group discount</td><td>-${esc(b.discount_eur)} EUR</td></tr>` : ""}
          <tr><th>Total</th><th>${esc(b.computed_total_eur)} EUR (${esc(b.per_person_eur)} EUR / person)</th></tr>
        </table>` + (b.degraded_data ? `<p class="hint">Includes catalog/estimated values.</p>` : "");
      } else {
        budgetCard.classList.add("hidden");
      }

      // Calendar card
      const calCard = document.getElementById("calendar-card");
      const hasCal = data.free_busy || (data.free_windows && data.free_windows.length);
      if (hasCal) {
        calCard.classList.remove("hidden");
        let calHtml = "";
        if (data.free_busy) {
          const fb = data.free_busy;
          calHtml += `<p style="margin:0 0 0.5rem;">Busy: <strong>${fb.is_busy ? "Yes" : "No"}</strong> · Conflicts: ${esc(fb.conflict_count)}</p>`;
        }
        if (data.free_windows && data.free_windows.length) {
          calHtml += `<p class="hint" style="margin:0 0 0.45rem;">${esc(t.click_window_hint)}</p>`;
        }
        document.getElementById("calendar-body").innerHTML = calHtml;
        const winChips = document.getElementById("free-windows-chips");
        winChips.innerHTML = "";
        (data.free_windows || []).forEach(w => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "chip";
          btn.textContent = `📅 ${w.start_date} – ${w.end_date}`;
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            btn.textContent = t.booking_window;
            try {
              const resp = await postJson("/api/calendar/book-window", {
                  thread_id: data.thread_id || document.getElementById("thread_id").value.trim() || "default",
                  start_date: w.start_date,
                  end_date: w.end_date,
                });
              const resData = await resp.json();
              if (!resp.ok || resData.detail || resData.error) {
                alert(resData.detail || resData.error || "Error");
                btn.disabled = false;
                btn.textContent = `📅 ${w.start_date} – ${w.end_date}`;
                return;
              }
              renderTurn(resData);
            } catch (err) {
              alert(String(err));
              btn.disabled = false;
              btn.textContent = `📅 ${w.start_date} – ${w.end_date}`;
            }
          });
          winChips.appendChild(btn);
        });
      } else {
        calCard.classList.add("hidden");
      }

      // Review card
      const revCard = document.getElementById("review-card");
      if (data.review_report) {
        revCard.classList.remove("hidden");
        const hasGoogleReviews = (data.checked_sources || []).some(
          s => s.category === "reviews" && (s.provider || "").toLowerCase().includes("google")
        );
        document.getElementById("review-card-title").textContent =
          `${t.reviews_title}: ${data.review_report.target_name}`;
        document.getElementById("review-body").innerHTML = renderReviewHtml(data.review_report, hasGoogleReviews);
      } else {
        revCard.classList.add("hidden");
      }

      // Sources card
      const srcCard = document.getElementById("sources-card");
      if (data.checked_sources && data.checked_sources.length) {
        srcCard.classList.remove("hidden");
        document.getElementById("sources-body").innerHTML = `<table>
          <thead><tr><th>Category</th><th>Provider</th><th>Mode</th><th>URL</th></tr></thead>
          <tbody>${data.checked_sources.map(s => `<tr>
            <td>${esc(s.category)}</td>
            <td>${esc(s.provider)}</td>
            <td><span class="badge ${s.data_mode === 'live_api' ? 'ok' : ''}">${esc(s.data_mode)}</span></td>
            <td><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.domain)}</a></td>
          </tr>`).join("")}</tbody></table>`;
      } else {
        srcCard.classList.add("hidden");
      }
    }

    document.getElementById("turn-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const sendBtn = document.getElementById("send-btn");
      const msgInput = document.getElementById("message");
      const msgText = msgInput.value.trim();
      if (!msgText) return;
      appendChatMessage("user", msgText);
      document.getElementById("planner-results").classList.remove("hidden");
      msgInput.value = "";
      sendBtn.disabled = true;
      try {
        const resp = await postJson("/api/turn", {
            thread_id: document.getElementById("thread_id").value.trim() || "default",
            message: msgText,
            language: lang,
          });
        renderTurn(await resp.json());
      } finally {
        sendBtn.disabled = false;
      }
    });

    document.getElementById("thread_id").addEventListener("change", () => {
      renderChatHistory();
    });

    document.getElementById("reset-thread-btn").addEventListener("click", async () => {
      const t = I18N[lang] || I18N.sk;
      const tid = document.getElementById("thread_id").value.trim() || "default";
      await postJson("/api/reset", { thread_id: tid });
      try { localStorage.removeItem(chatStorageKey()); } catch {}
      renderChatHistory();
      document.getElementById("planner-results").classList.add("hidden");
      document.getElementById("message").value = "";
      alert(t.reset_ok);
    });

    async function sendApproval(approved) {
      if (!pendingApproval) return;
      const resp = await postJson("/api/approval", { ...pendingApproval, approved });
      renderTurn(await resp.json());
    }
    document.getElementById("approve-btn").addEventListener("click", () => sendApproval(true));
    document.getElementById("reject-btn").addEventListener("click", () => sendApproval(false));

    document.getElementById("confirm-write-btn").addEventListener("click", async () => {
      if (!pendingCalendarWrite) return;
      const resp = await postJson("/api/calendar/confirm", pendingCalendarWrite);
      renderTurn(await resp.json());
    });

    // --- Automatic cross-site product review search ---
    document.getElementById("product-search-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const t = I18N[lang] || I18N.sk;
      const btn = document.getElementById("product-search-btn");
      const outBox = document.getElementById("product-search-result");
      btn.disabled = true;
      outBox.innerHTML = "<p class='hint'>Vyhľadávam recenzie naprieč stránkami...</p>";
      try {
        const resp = await postJson("/api/reviews/search", {
            query_or_url: document.getElementById("product_query_or_url").value.trim(),
            language: lang,
          });
        const data = await resp.json();
        if (!resp.ok || data.error || data.detail) {
          outBox.innerHTML = `<div class="alert err">${esc(data.detail || data.error || "Error")}</div>`;
          return;
        }
        let html = `<div class="row" style="justify-content:space-between; margin-bottom:0.5rem;">
          <h3 style="margin:0;">${esc(data.product_name)}</h3>
          <span class="badge info">${esc(data.search_mode)}</span>
        </div>`;
        (data.warnings || []).forEach(w => {
          html += `<div class="alert warn" style="padding:0.45rem 0.7rem; font-size:0.85rem;">${esc(w)}</div>`;
        });
        html += renderReviewHtml(data.report, false);
        if (data.sources && data.sources.length) {
          html += `<div style="margin-top:0.85rem;"><strong>${esc(t.checked_sites)} (${data.sources.length}):</strong><ul>` +
            data.sources.map(s => `<li><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a> <span class="hint">(${esc(s.domain)})</span></li>`).join("") +
            `</ul></div>`;
        }
        outBox.innerHTML = html;
      } finally {
        btn.disabled = false;
      }
    });

    // --- Standalone reviews ---
    document.getElementById("review-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const blocks = document.getElementById("review_text").value
        .split(/\n\s*\n/)
        .map(s => s.trim())
        .filter(Boolean);
      const reviews = (blocks.length ? blocks : [document.getElementById("review_text").value.trim()])
        .map(text => ({ source: "web", text }));
      const resp = await postJson("/api/reviews/standalone", {
          target_name: document.getElementById("target_name").value,
          reviews,
          language: lang,
        });
      const data = await resp.json();
      document.getElementById("review-output").textContent = JSON.stringify(data, null, 2);
      document.getElementById("standalone-review-result").innerHTML = renderReviewHtml(data, false);
    });

    // --- Settings tab ---
    function updateKeyBadge(id, info) {
      const t = I18N[lang] || I18N.sk;
      const el = document.getElementById(id);
      if (!el) return;
      if (info && info.is_set) {
        el.textContent = info.masked;
        el.className = "badge ok";
      } else {
        el.textContent = t.not_set;
        el.className = "badge";
      }
    }

    async function loadSettings() {
      const resp = await fetch("/api/settings");
      if (!resp.ok) return;
      const data = await resp.json();
      if (data.error) return;
      const storageLine = document.getElementById("storage-dir-line");
      if (storageLine && data.storage_dir) {
        storageLine.textContent = `Local profile dir: ${data.storage_dir}`;
      }
      if (data.ui && data.ui.repo_url) {
        const ghLink = document.getElementById("footer-github-link");
        const licLink = document.getElementById("footer-license-link");
        if (ghLink) ghLink.href = data.ui.repo_url;
        if (licLink) licLink.href = `${data.ui.repo_url.replace(/\/$/, "")}/blob/main/LICENSE`;
      }
      document.getElementById("active-llm-badge").textContent = `LLM: ${data.llm.provider} (${data.llm.model})`;
      document.getElementById("llm_provider").value = data.llm.provider;
      document.getElementById("llm_base_url").value = data.llm.base_url;
      document.getElementById("llm_model").value = data.llm.model;
      document.getElementById("cal_backend").value = data.calendar.backend;
      document.getElementById("cal_id").value = data.calendar.calendar_id;
      document.getElementById("ui_language").value = data.ui.language;
      document.getElementById("budget_vot").value = data.budget.vo_t_eur_per_hour;

      if (!localStorage.getItem("tpa_lang") && data.ui.language) {
        lang = data.ui.language;
        applyI18n();
      }
      if (data.ui.default_thread_id && document.getElementById("thread_id").value === "default") {
        document.getElementById("thread_id").value = data.ui.default_thread_id;
      }

      updateKeyBadge("gemini_key_badge", data.secrets.GEMINI_API_KEY);
      updateKeyBadge("openai_key_badge", data.secrets.OPENAI_API_KEY);
      updateKeyBadge("serpapi_key_badge", data.secrets.SERPAPI_API_KEY);
      updateKeyBadge("places_key_badge", data.secrets.GOOGLE_PLACES_API_KEY);

      const credsBadge = document.getElementById("gcal-creds-badge");
      credsBadge.textContent = `Credentials: ${data.calendar.has_credentials ? "OK" : "missing"}`;
      credsBadge.className = "badge " + (data.calendar.has_credentials ? "ok" : "warn");

      const tokenBadge = document.getElementById("gcal-token-badge");
      tokenBadge.textContent = `OAuth token: ${data.calendar.has_token ? "OK" : "missing"}`;
      tokenBadge.className = "badge " + (data.calendar.has_token ? "ok" : "warn");
    }

    document.getElementById("llm_provider").addEventListener("change", (e) => {
      const def = PROVIDER_DEFAULTS[e.target.value];
      if (def) {
        document.getElementById("llm_base_url").value = def.base_url;
        document.getElementById("llm_model").value = def.model;
      }
    });

    function bindClear(btnId, inputId, envKey, badgeId) {
      document.getElementById(btnId).addEventListener("click", () => {
        document.getElementById(inputId).value = "";
        clearedSecrets.add(envKey);
        updateKeyBadge(badgeId, { is_set: false });
      });
    }
    bindClear("clear-gemini-key", "gemini_api_key", "GEMINI_API_KEY", "gemini_key_badge");
    bindClear("clear-openai-key", "openai_api_key", "OPENAI_API_KEY", "openai_key_badge");
    bindClear("clear-serpapi-key", "serpapi_api_key", "SERPAPI_API_KEY", "serpapi_key_badge");
    bindClear("clear-places-key", "google_places_api_key", "GOOGLE_PLACES_API_KEY", "places_key_badge");

    async function testService(service, statusElId, extra = {}) {
      const el = document.getElementById(statusElId);
      el.textContent = "...";
      el.className = "status-line";
      const resp = await postJson("/api/settings/test", { service, ...extra });
      const res = await resp.json();
      el.textContent = res.message || JSON.stringify(res);
      el.className = "status-line " + (res.ok ? "ok" : (res.status === "not_configured" ? "warn" : "err"));
      if (res.models && res.models.length) {
        const dl = document.getElementById("llm-models-datalist");
        dl.innerHTML = res.models.map(m => `<option value="${esc(m)}"></option>`).join("");
        const modelInput = document.getElementById("llm_model");
        if (!res.models.includes(modelInput.value)) {
          modelInput.value = res.models[0];
        }
      }
      return res;
    }

    document.getElementById("test-llm-btn").addEventListener("click", () => {
      const prov = document.getElementById("llm_provider").value;
      const base_url = document.getElementById("llm_base_url").value.trim();
      const api_key = prov === "gemini"
        ? (document.getElementById("gemini_api_key").value.trim() || null)
        : prov === "openai_compatible"
          ? (document.getElementById("openai_api_key").value.trim() || null)
          : null;
      testService(prov, "llm-check-status", { base_url, api_key });
    });

    document.getElementById("test-serpapi-btn").addEventListener("click", () => {
      testService("serpapi", "serpapi-check-status", {
        api_key: document.getElementById("serpapi_api_key").value.trim() || null
      });
    });

    document.getElementById("test-places-btn").addEventListener("click", () => {
      testService("google_places", "places-check-status", {
        api_key: document.getElementById("google_places_api_key").value.trim() || null
      });
    });

    document.getElementById("test-gcal-btn").addEventListener("click", () => {
      testService("google_calendar", "gcal-check-status");
    });

    document.getElementById("upload-gcal-creds-btn").addEventListener("click", async () => {
      const raw = document.getElementById("gcal_creds_json").value.trim();
      const el = document.getElementById("gcal-check-status");
      if (!raw) return;
      const resp = await postJson("/api/settings/google-credentials", { credentials_json: raw });
      const res = await resp.json();
      el.textContent = res.message || res.detail || "OK";
      el.className = "status-line " + (resp.ok ? "ok" : "err");
      if (resp.ok) {
        document.getElementById("gcal_creds_json").value = "";
        loadSettings();
      }
    });

    document.getElementById("oauth-gcal-btn").addEventListener("click", async () => {
      const el = document.getElementById("gcal-check-status");
      el.textContent = "Opening browser for Google OAuth...";
      el.className = "status-line warn";
      const resp = await postJson("/api/settings/google-oauth");
      const res = await resp.json();
      el.textContent = res.message || JSON.stringify(res);
      el.className = "status-line " + (res.ok ? "ok" : "err");
      loadSettings();
    });

    document.getElementById("run-doctor-btn").addEventListener("click", async () => {
      const box = document.getElementById("doctor-summary");
      box.innerHTML = "<p class='hint'>Checking...</p>";
      const resp = await postJson("/api/settings/doctor");
      const data = await resp.json();
      box.innerHTML = `<table><thead><tr><th>Service</th><th>Status</th><th>Details</th></tr></thead><tbody>` +
        (data.checks || []).map(c => `<tr>
          <td>${esc(c.service)}</td>
          <td><span class="badge ${c.ok ? 'ok' : (c.status === 'not_configured' ? 'warn' : 'err')}">${esc(c.status)}</span></td>
          <td>${esc(c.message)}</td>
        </tr>`).join("") + `</tbody></table>`;
    });

    document.getElementById("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const t = I18N[lang] || I18N.sk;
      const provider = document.getElementById("llm_provider").value;
      const keyEnvMap = { gemini: "GEMINI_API_KEY", openai_compatible: "OPENAI_API_KEY", ollama: null };
      const secrets = {};
      const secretInputs = {
        GEMINI_API_KEY: "gemini_api_key",
        OPENAI_API_KEY: "openai_api_key",
        SERPAPI_API_KEY: "serpapi_api_key",
        GOOGLE_PLACES_API_KEY: "google_places_api_key"
      };
      for (const [k, inputId] of Object.entries(secretInputs)) {
        const val = document.getElementById(inputId).value.trim();
        if (val) {
          secrets[k] = val;
        } else if (clearedSecrets.has(k)) {
          secrets[k] = "";
        }
      }

      const payload = {
        llm: {
          provider,
          base_url: document.getElementById("llm_base_url").value.trim(),
          model: document.getElementById("llm_model").value.trim(),
          api_key_env: keyEnvMap[provider],
        },
        calendar: {
          backend: document.getElementById("cal_backend").value,
          calendar_id: document.getElementById("cal_id").value.trim() || "primary",
        },
        budget: {
          vo_t_eur_per_hour: document.getElementById("budget_vot").value.trim() || "12.00",
        },
        ui: {
          language: document.getElementById("ui_language").value,
        },
        secrets,
      };
      const resp = await postJson("/api/settings", payload);
      const st = document.getElementById("save-settings-status");
      if (resp.ok) {
        clearedSecrets.clear();
        Object.values(secretInputs).forEach(id => { document.getElementById(id).value = ""; });
        st.textContent = t.saved_ok;
        st.className = "status-line ok";
        await loadSettings();
      } else {
        const err = await resp.json();
        st.textContent = err.detail || err.error || "Error";
        st.className = "status-line err";
      }
    });

    applyI18n();
    loadSettings();
  </script>
</body>
</html>
"""
