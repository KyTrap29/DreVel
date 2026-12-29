from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import sys
import webbrowser
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from drevel.core.settings_store import (
    PROVIDER_DEFAULT_BASE_URLS,
    PROVIDER_DEFAULT_KEY_ENVS,
    ServiceCheckResult,
    SettingsStore,
    run_google_calendar_oauth,
    save_google_credentials_json,
)

InputFn = Callable[[str], str]
CheckFn = Callable[..., Awaitable[ServiceCheckResult]]


_TEXTS: dict[str, dict[str, str]] = {
    "sk": {
        "wizard_title": "DreVel (Dream traVel) – Sprievodca nastavením",
        "wizard_intro": (
            "Tento sprievodca uloží API kľúče a nastavenia lokálne do tvojho používateľského profilu OS "
            "(mimo git repozitára, s právami 0600 na Linux/macOS), takže ich nebudeš musieť zadávať zakaždým "
            "a nehrozí ich omylom zverejniť."
        ),
        "llm_header": "\n[bold cyan]1. Hlavný AI poskytovateľ (LLM)[/bold cyan]",
        "llm_choices": "  1 = Google Gemini API (odporúčané)\n  2 = Ollama (lokálne offline)\n  3 = OpenAI / OpenAI-compatible",
        "gemini_hint": (
            "Kľúč získaš v Google AI Studio: https://aistudio.google.com/apikey\n"
            "(Pri predplatnom Google AI Pro/Ultra si môžeš v AI Studio uplatniť mesačné API kredity.)"
        ),
        "serpapi_header": "\n[bold cyan]2. Živé ceny letov a hotelov – SerpApi (voliteľné)[/bold cyan]",
        "serpapi_hint": "Bezplatný plán (mesačná kvóta) na https://serpapi.com – bez kľúča sa použije offline katalóg.",
        "places_header": "\n[bold cyan]3. Živé recenzie hotelov – Google Places API (New) (voliteľné)[/bold cyan]",
        "places_hint": "Zapni 'Places API (New)' v Google Cloud Console a vygeneruj API kľúč.",
        "cal_header": "\n[bold cyan]4. Kalendár (Google Calendar alebo lokálny .ics)[/bold cyan]",
        "cal_choices": "  1 = auto (Google Calendar ak je nastavený, inak .ics)\n  2 = google (Google Calendar OAuth)\n  3 = ics (čisto lokálny .ics súbor)",
        "cal_hint": (
            "Pre Google Calendar stiahni OAuth Desktop credentials JSON z Google Cloud Console "
            "(podrobný návod v docs/google-calendar-setup.md)."
        ),
        "saved": "Nastavenia boli uložené lokálne do tvojho používateľského profilu.",
        "keep_hint": "Enter = ponechať aktuálnu hodnotu",
        "skip_hint": "Enter = preskočiť",
    },
    "en": {
        "wizard_title": "DreVel (Dream traVel) – Setup Wizard",
        "wizard_intro": (
            "This wizard saves API keys and preferences locally in your OS user profile "
            "(outside the git repository, mode 0600 on Linux/macOS), so you never have to re-enter them "
            "and they can never be accidentally committed."
        ),
        "llm_header": "\n[bold cyan]1. Primary AI Provider (LLM)[/bold cyan]",
        "llm_choices": "  1 = Google Gemini API (recommended)\n  2 = Ollama (local offline)\n  3 = OpenAI / OpenAI-compatible",
        "gemini_hint": (
            "Create a key in Google AI Studio: https://aistudio.google.com/apikey\n"
            "(Google AI Pro/Ultra subscribers may claim monthly API credits inside AI Studio.)"
        ),
        "serpapi_header": "\n[bold cyan]2. Live Flight & Hotel Prices – SerpApi (optional)[/bold cyan]",
        "serpapi_hint": "Free tier available at https://serpapi.com — without a key, the offline catalog is used.",
        "places_header": "\n[bold cyan]3. Live Hotel Reviews – Google Places API (New) (optional)[/bold cyan]",
        "places_hint": "Enable 'Places API (New)' in Google Cloud Console and create an API key.",
        "cal_header": "\n[bold cyan]4. Calendar (Google Calendar or local .ics)[/bold cyan]",
        "cal_choices": "  1 = auto (Google Calendar when configured, else .ics)\n  2 = google (Google Calendar OAuth)\n  3 = ics (local .ics file only)",
        "cal_hint": (
            "For Google Calendar, download an OAuth Desktop client JSON from Google Cloud Console "
            "(step-by-step guide in docs/google-calendar-setup.md)."
        ),
        "saved": "Settings saved locally to your OS user profile.",
        "keep_hint": "Enter = keep current value",
        "skip_hint": "Enter = skip",
    },
}


def _prompt_model_choice(
    console: Console,
    models: list[str],
    current_model: str,
    input_fn: InputFn,
    lang: str,
) -> str:
    if models:
        shown = models[:12]
        console.print(
            "Dostupné modely:" if lang == "sk" else "Available models:"
        )
        for idx, m in enumerate(shown, start=1):
            marker = " *" if m == current_model else ""
            console.print(f"  {idx}. {m}{marker}")
        prompt = (
            f"Vyber číslo modelu alebo zadaj vlastný názov [{shown[0]}]: "
            if lang == "sk"
            else f"Select model number or enter custom model ID [{shown[0]}]: "
        )
        raw = input_fn(prompt).strip()
        if not raw:
            return current_model if current_model in shown else shown[0]
        if raw.isdigit():
            idx = int(raw)
            if 1 <= idx <= len(shown):
                return shown[idx - 1]
        return raw

    prompt = (
        f"Názov modelu [{current_model}]: "
        if lang == "sk"
        else f"Model name [{current_model}]: "
    )
    return input_fn(prompt).strip() or current_model


async def run_setup_wizard(
    store: SettingsStore,
    *,
    console: Console | None = None,
    input_fn: InputFn | None = None,
    secret_input_fn: InputFn | None = None,
    oauth_fn: Callable[[Path, Path, str], ServiceCheckResult] | None = None,
) -> dict[str, Any]:
    """Interaktívny sprievodca nastavením účtov, API kľúčov a kalendára."""
    con = console or Console()
    ask = input_fn or input
    ask_secret = secret_input_fn or getpass.getpass
    run_oauth = oauth_fn or run_google_calendar_oauth

    state = store.get_redacted_state()
    default_lang = state["ui"]["language"]

    lang_raw = ask(
        f"Jazyk / Language [1 = Slovenčina, 2 = English] ({default_lang}): "
    ).strip().lower()
    if lang_raw in {"2", "en", "english"}:
        lang = "en"
    elif lang_raw in {"1", "sk", "slovencina", "slovenčina"}:
        lang = "sk"
    else:
        lang = default_lang

    t = _TEXTS[lang]
    con.print(Panel(t["wizard_intro"], title=t["wizard_title"], border_style="cyan"))

    secret_updates: dict[str, str | None] = {}
    config_updates: dict[str, Any] = {"ui": {"language": lang}}

    # --- 1. Primary LLM ---
    con.print(t["llm_header"])
    con.print(t["llm_choices"])
    cur_provider = state["llm"]["provider"]
    default_choice = {"gemini": "1", "ollama": "2", "openai_compatible": "3"}.get(
        cur_provider, "1"
    )
    p_choice = ask(f"Provider [1/2/3] ({default_choice}): ").strip() or default_choice
    provider = {"1": "gemini", "2": "ollama", "3": "openai_compatible"}.get(
        p_choice, "gemini"
    )

    base_url_default = (
        state["llm"]["base_url"]
        if provider == cur_provider
        else PROVIDER_DEFAULT_BASE_URLS[provider]
    )
    key_env = PROVIDER_DEFAULT_KEY_ENVS[provider]
    selected_model = (
        state["llm"]["model"]
        if provider == cur_provider
        else ("gemini-flash-latest" if provider == "gemini" else "llama3.2:3b" if provider == "ollama" else "gpt-4o-mini")
    )

    if provider == "gemini":
        con.print(f"[dim]{t['gemini_hint']}[/dim]")
        cur_masked = state["secrets"]["GEMINI_API_KEY"]["masked"]
        hint = f"{cur_masked}, {t['keep_hint']}" if cur_masked else t["skip_hint"]
        entered_key = ask_secret(f"GEMINI_API_KEY ({hint}): ").strip()
        effective_key = entered_key or None
        if entered_key:
            secret_updates["GEMINI_API_KEY"] = entered_key
        base_url = base_url_default
        check = await store.check_service("gemini", api_key=effective_key, base_url=base_url)
        color = "green" if check.ok else "yellow"
        con.print(f"[{color}]{check.message}[/{color}]")
        selected_model = _prompt_model_choice(con, check.models, selected_model, ask, lang)
    elif provider == "ollama":
        base_url = ask(f"Ollama URL [{base_url_default}]: ").strip() or base_url_default
        check = await store.check_service("ollama", base_url=base_url)
        color = "green" if check.ok else "yellow"
        con.print(f"[{color}]{check.message}[/{color}]")
        selected_model = _prompt_model_choice(con, check.models, selected_model, ask, lang)
    else:
        base_url = ask(f"OpenAI-compatible base URL [{base_url_default}]: ").strip() or base_url_default
        cur_masked = state["secrets"]["OPENAI_API_KEY"]["masked"]
        hint = f"{cur_masked}, {t['keep_hint']}" if cur_masked else t["skip_hint"]
        entered_key = ask_secret(f"OPENAI_API_KEY ({hint}): ").strip()
        effective_key = entered_key or None
        if entered_key:
            secret_updates["OPENAI_API_KEY"] = entered_key
        check = await store.check_service(
            "openai_compatible", api_key=effective_key, base_url=base_url
        )
        color = "green" if check.ok else "yellow"
        con.print(f"[{color}]{check.message}[/{color}]")
        selected_model = _prompt_model_choice(con, check.models, selected_model, ask, lang)

    config_updates["llm"] = {
        "provider": provider,
        "base_url": base_url,
        "model": selected_model,
        "api_key_env": key_env or "",
    }
    if key_env is None:
        config_updates["llm"].pop("api_key_env", None)

    # --- 2. SerpApi ---
    con.print(t["serpapi_header"])
    con.print(f"[dim]{t['serpapi_hint']}[/dim]")
    serp_masked = state["secrets"]["SERPAPI_API_KEY"]["masked"]
    serp_hint = f"{serp_masked}, {t['keep_hint']}" if serp_masked else t["skip_hint"]
    serp_entered = ask_secret(f"SERPAPI_API_KEY ({serp_hint}): ").strip()
    if serp_entered:
        secret_updates["SERPAPI_API_KEY"] = serp_entered
    if serp_entered or serp_masked:
        serp_check = await store.check_service(
            "serpapi", api_key=serp_entered or None
        )
        con.print(f"[{'green' if serp_check.ok else 'yellow'}]{serp_check.message}[/]")

    # --- 3. Google Places ---
    con.print(t["places_header"])
    con.print(f"[dim]{t['places_hint']}[/dim]")
    places_masked = state["secrets"]["GOOGLE_PLACES_API_KEY"]["masked"]
    places_hint = f"{places_masked}, {t['keep_hint']}" if places_masked else t["skip_hint"]
    places_entered = ask_secret(f"GOOGLE_PLACES_API_KEY ({places_hint}): ").strip()
    if places_entered:
        secret_updates["GOOGLE_PLACES_API_KEY"] = places_entered
    if places_entered or places_masked:
        places_check = await store.check_service(
            "google_places", api_key=places_entered or None
        )
        con.print(f"[{'green' if places_check.ok else 'yellow'}]{places_check.message}[/]")

    # --- 4. Calendar ---
    con.print(t["cal_header"])
    con.print(t["cal_choices"])
    cur_cal_backend = state["calendar"]["backend"]
    cal_default = {"auto": "1", "google": "2", "ics": "3"}.get(cur_cal_backend, "1")
    cal_choice = ask(f"Calendar [1/2/3] ({cal_default}): ").strip() or cal_default
    cal_backend = {"1": "auto", "2": "google", "3": "ics"}.get(cal_choice, "auto")
    config_updates["calendar"] = {"backend": cal_backend}

    if cal_backend in {"auto", "google"}:
        con.print(f"[dim]{t['cal_hint']}[/dim]")
        cfg = store.load_config()
        creds_path, token_path = store.google_oauth_paths(for_write=True)
        has_creds = state["calendar"]["has_credentials"]
        status_str = (
            f"OK ({creds_path.as_posix()})"
            if has_creds
            else f"chýba ({creds_path.as_posix()})" if lang == "sk" else f"missing ({creds_path.as_posix()})"
        )
        con.print(f"Google OAuth credentials: {status_str}")
        creds_prompt = (
            f"Cesta k stiahnutému Google OAuth JSON ({t['skip_hint']}): "
            if lang == "sk"
            else f"Path to downloaded Google OAuth JSON ({t['skip_hint']}): "
        )
        src_path_raw = ask(creds_prompt).strip()
        if src_path_raw:
            src_file = Path(src_path_raw).expanduser()
            if src_file.exists():
                try:
                    save_google_credentials_json(
                        creds_path, src_file.read_text(encoding="utf-8")
                    )
                    has_creds = True
                    con.print(f"[green]Uložené do {creds_path.as_posix()}[/green]")
                except ValueError as exc:
                    con.print(f"[red]{exc}[/red]")
            else:
                con.print(f"[red]Súbor neexistuje: {src_file}[/red]")

        if has_creds and not state["calendar"]["has_token"]:
            oauth_q = (
                "Spustiť teraz prihlásenie Google Calendar v prehliadači? [y/N]: "
                if lang == "sk"
                else "Run Google Calendar browser OAuth login now? [y/N]: "
            )
            if ask(oauth_q).strip().lower() in {"y", "yes", "a", "ano", "áno"}:
                oauth_res = await asyncio.to_thread(
                    run_oauth, creds_path, token_path, cfg.calendar.calendar_id
                )
                con.print(f"[{'green' if oauth_res.ok else 'yellow'}]{oauth_res.message}[/]")

    store.save_settings(config_updates=config_updates, secret_updates=secret_updates)
    con.print(Panel(t["saved"], border_style="green"))
    return store.get_redacted_state()


async def run_doctor_command(
    store: SettingsStore,
    *,
    console: Console | None = None,
    as_json: bool = False,
) -> list[ServiceCheckResult]:
    con = console or Console()
    state = store.get_redacted_state()
    results = await store.run_doctor()

    if as_json:
        payload = {
            "config": state,
            "checks": [r.model_dump(mode="json") for r in results],
        }
        con.print(
            json.dumps(payload, indent=2, ensure_ascii=False),
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        return results

    table = Table(title="DreVel doctor", show_header=True)
    table.add_column("Service")
    table.add_column("Status")
    table.add_column("Details")

    for res in results:
        if res.ok:
            badge = "[green]OK[/green]"
        elif res.status in {"not_configured", "needs_oauth"}:
            badge = f"[yellow]{res.status.upper()}[/yellow]"
        else:
            badge = f"[red]{res.status.upper()}[/red]"
        table.add_row(res.service, badge, res.message)

    con.print(table)

    sec_table = Table(title="API Keys (masked)", show_header=True)
    sec_table.add_column("Variable")
    sec_table.add_column("Status")
    for key, info in state["secrets"].items():
        sec_table.add_row(
            key,
            f"[green]{info['masked']}[/green]" if info["is_set"] else "[dim]not set[/dim]",
        )
    con.print(sec_table)
    return results


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="drevel",
        description="DreVel (Dream traVel) — Privacy-first multi-agent travel planner & review analyst.",
    )
    parser.add_argument(
        "--config",
        default="config/default.toml",
        help="Path to base TOML config (default: config/default.toml).",
    )
    parser.add_argument(
        "--env",
        default=None,
        help="Optional explicit path to .env file (default: OS user profile with local .env fallback).",
    )
    sub = parser.add_subparsers(dest="command")

    web_p = sub.add_parser("web", help="Start the local Web UI (default).")
    web_p.add_argument("--host", default=None, help="Bind host (default from config: 127.0.0.1).")
    web_p.add_argument("--port", type=int, default=None, help="Bind port (default from config: 8765).")
    web_p.add_argument("--open", action="store_true", help="Open Web UI in default browser.")

    tui_p = sub.add_parser("tui", help="Start the interactive terminal UI (TUI).")
    tui_p.add_argument("--thread", default=None, help="Conversation thread ID.")

    sub.add_parser("setup", help="Interactive setup wizard for API keys, LLM provider, and calendar.")

    doc_p = sub.add_parser("doctor", help="Check status of all configured services and keys.")
    doc_p.add_argument("--json", action="store_true", help="Output diagnostics as JSON.")

    return parser


def run_cli(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    command = args.command or "web"

    store = SettingsStore(config_path=args.config, env_path=args.env)
    console = Console()

    if command == "setup":
        asyncio.run(run_setup_wizard(store, console=console))
        return 0

    if command == "doctor":
        asyncio.run(run_doctor_command(store, console=console, as_json=bool(getattr(args, "json", False))))
        return 0

    from drevel.bootstrap import build_suite

    if command == "tui":
        async def _run_tui_session() -> None:
            bundle = build_suite(args.config, env_path=args.env)
            thread_id = getattr(args, "thread", None) or bundle.config.ui.default_thread_id
            try:
                from drevel.interfaces.tui import run_tui

                await run_tui(bundle.orchestrator, thread_id)
            finally:
                await bundle.product_review_search.aclose()
                await bundle.travel_search.aclose()
                await bundle.llm_router.aclose()

        asyncio.run(_run_tui_session())
        return 0

    if command == "web":
        from drevel.interfaces.web import WebUiConfig, run_web_server

        bundle = build_suite(args.config, env_path=args.env)
        host = getattr(args, "host", None) or bundle.config.web.host
        port = getattr(args, "port", None) or bundle.config.web.port
        web_cfg = WebUiConfig(
            title=bundle.config.web.title,
            host=host,
            port=port,
        )
        if getattr(args, "open", False):
            webbrowser.open(f"http://{host}:{port}")
        try:
            run_web_server(
                bundle.orchestrator,
                review_analyst=bundle.review_analyst,
                product_review_search=bundle.product_review_search,
                config=web_cfg,
                settings_store=store,
                bundle_factory=lambda: build_suite(args.config, env_path=args.env),
            )
        except RuntimeError as exc:
            console.print(f"[red]{exc}[/red]")
            console.print(
                "[yellow]Tip:[/yellow] Run [bold]drevel tui[/bold] for the terminal UI, "
                "or install web extras with [bold]pip install -e '.[web]'[/bold]."
            )
            return 1
        return 0

    parser.print_help()
    return 1


def main() -> None:
    raise SystemExit(run_cli(sys.argv[1:]))
