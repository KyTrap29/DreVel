from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from rich.console import Console

from drevel.agents.calendar_guardian import ApprovalStore, CalendarGuardianAgent
from drevel.agents.review_analyst import ReviewAnalystAgent
from drevel.agents.travel_planner import TravelPlannerAgent
from drevel.bootstrap import build_suite
from drevel.contracts import (
    CalendarWriteRequest,
    PartyConfig,
    PartyMode,
    PriorityLevel,
)
from drevel.core import LLMResult, SQLiteTTLCache, load_dotenv_file
from drevel.data import (
    CompositeTravelSearchConnector,
    GoogleCalendarStorage,
    IcsCalendarStorage,
    SourceTrustPolicy,
    UntrustedSourceError,
)
from drevel.interfaces.tui import run_tui
from drevel.interfaces.tui.renderer import render_turn_result
from drevel.orchestrator import SuiteOrchestrator

DATA_FIXTURES = Path("data/fixtures")


class _FallbackRouter:
    async def generate(self, prompt, schema=None, *, allow_fallback=True, fallback_factory=None, **kwargs):
        return LLMResult(
            content="{}",
            model="offline",
            used_fallback=True,
            parsed=fallback_factory() if fallback_factory else None,
        )


class _FakeGoogleRequest:
    def __init__(self, payload: Any) -> None:
        self._payload = payload

    def execute(self) -> Any:
        return self._payload


class _FakeGoogleEventsResource:
    def __init__(self, initial_items: list[dict[str, Any]] | None = None) -> None:
        self.items: list[dict[str, Any]] = list(initial_items or [])
        self.patched: list[tuple[str, str, dict[str, Any]]] = []
        self.inserted: list[tuple[str, dict[str, Any]]] = []

    def list(self, **kwargs: Any) -> _FakeGoogleRequest:
        return _FakeGoogleRequest({"items": list(self.items)})

    def patch(self, calendarId: str, eventId: str, body: dict[str, Any]) -> _FakeGoogleRequest:
        for item in self.items:
            if item.get("id") == eventId:
                item.update(body)
                self.patched.append((calendarId, eventId, body))
                return _FakeGoogleRequest(dict(item))
        raise KeyError(f"Event not found: {eventId}")

    def insert(self, calendarId: str, body: dict[str, Any]) -> _FakeGoogleRequest:
        new_id = f"gcal-new-{len(self.inserted) + 1}"
        saved = {"id": new_id, **body}
        self.items.append(saved)
        self.inserted.append((calendarId, body))
        return _FakeGoogleRequest(saved)


class _FakeGoogleService:
    def __init__(self, initial_items: list[dict[str, Any]] | None = None) -> None:
        self._events = _FakeGoogleEventsResource(initial_items)

    def events(self) -> _FakeGoogleEventsResource:
        return self._events


def test_load_dotenv_file_parses_and_respects_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment line\n"
        "\n"
        "export TEST_DOTENV_A='alpha'\n"
        'TEST_DOTENV_B="beta=123"\n'
        "TEST_DOTENV_EXISTING=from_file\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("TEST_DOTENV_A", raising=False)
    monkeypatch.delenv("TEST_DOTENV_B", raising=False)
    monkeypatch.setenv("TEST_DOTENV_EXISTING", "already_set")

    count = load_dotenv_file(env_file, override=False)
    assert count == 2
    assert os.environ["TEST_DOTENV_A"] == "alpha"
    assert os.environ["TEST_DOTENV_B"] == "beta=123"
    assert os.environ["TEST_DOTENV_EXISTING"] == "already_set"

    count_override = load_dotenv_file(env_file, override=True)
    assert count_override == 3
    assert os.environ["TEST_DOTENV_EXISTING"] == "from_file"


def test_source_trust_policy_allow_and_reject() -> None:
    policy = SourceTrustPolicy()

    for good in (
        "https://www.zssk.sk/",
        "https://www.booking.com/city/it/rome.html",
        "https://api.amadeus.com/v2/shopping/flight-offers",
        "https://serpapi.com/search.json",
        "https://maps.google.com/?q=Rome",
    ):
        assert policy.is_trusted_url(good) is True
        cit = policy.build_citation(category="flight", provider="Test", url=good)
        assert cit.verified_trusted is True

    for bad in (
        "http://www.booking.com/",
        "https://cheap-scam-tickets.xyz/rome",
        "https://192.168.1.1/deals",
        "https://xn--boking-0va.com/",
        "https://user:pass@booking.com/",
    ):
        assert policy.is_trusted_url(bad) is False
        with pytest.raises(UntrustedSourceError):
            policy.build_citation(category="flight", provider="Bad", url=bad)


@pytest.mark.asyncio
async def test_exact_user_prompt_presov_to_rim_verified_catalog_and_free_windows(
    tmp_path: Path,
) -> None:
    cache = SQLiteTTLCache(tmp_path / "cache.sqlite")
    ics_path = tmp_path / "cal.ics"
    ics_path.write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", encoding="utf-8")

    search = CompositeTravelSearchConnector(
        routing_fixtures_path=DATA_FIXTURES / "routing_fixtures.json",
        flight_catalog_path=DATA_FIXTURES / "flight_catalog.json",
        lodging_catalog_path=DATA_FIXTURES / "lodging_catalog.json",
        reviews_fixtures_path=Path("tests/fixtures/reviews_fixtures.json"),
        trust_policy=SourceTrustPolicy(),
        cache=cache,
    )
    cg = CalendarGuardianAgent(IcsCalendarStorage(ics_path), ApprovalStore(tmp_path / "appr.sqlite"))
    ra = ReviewAnalystAgent(_FallbackRouter())  # type: ignore[arg-type]
    tp = TravelPlannerAgent(
        llm_router=_FallbackRouter(),  # type: ignore[arg-type]
        calendar_guardian=cg,
        review_analyst=ra,
        travel_search=search,
    )
    orch = SuiteOrchestrator(
        travel_planner=tp,
        review_analyst=ra,
        calendar_guardian=cg,
        checkpoint_db_path=tmp_path / "cp.sqlite",
    )

    result = await orch.handle_message(
        "user-prompt",
        "dovolenka Presov -> Rim, 2 osoby max 300 Eur, 3 noci aj spiatocna cesta",
    )

    saved = orch.store.load("user-prompt")
    assert saved is not None
    flt = saved["travel_state"]["filters"]
    assert flt["origin"] == "Presov"
    assert flt["destination"] == "Rim"
    assert flt["party"]["mode"] == "couple"
    assert flt["party"]["headcount"] == 2
    assert flt["nights"] == 3
    assert flt["round_trip"] is True
    assert Decimal(str(flt["max_budget_eur"])) == Decimal("300")

    # Žiadny chýbajúci fallback oznam pre kandidátov
    assert not any("Chýbajú kandidáti" in w for w in result.warnings)
    assert not any("Chýba cena hlavnej dopravy" in w for w in result.warnings)
    assert not any("Chýba cena ubytovania" in w for w in result.warnings)

    assert result.budget is not None
    assert result.budget.party.headcount == 2
    assert result.checked_sources
    assert all(s.verified_trusted for s in result.checked_sources)
    assert result.free_windows

    console = Console(record=True, width=120)
    render_turn_result(console, result)
    rendered = console.export_text()
    assert "Overené zdroje" in rendered
    assert "Voľné termíny v kalendári" in rendered


@pytest.mark.asyncio
async def test_serpapi_flights_hotels_and_google_places_live_mock_and_cache(
    tmp_path: Path,
) -> None:
    calls: dict[str, int] = {"flights": 0, "hotels": 0, "places": 0}
    flight_params_seen: list[dict[str, str]] = []
    hotel_params_seen: list[dict[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        params = dict(request.url.params)
        if path == "/search.json" and params.get("engine") == "google_flights":
            calls["flights"] += 1
            flight_params_seen.append(params)
            return httpx.Response(
                200,
                json={
                    "best_flights": [
                        {
                            "price": 148,
                            "total_duration": 110,
                            "flights": [
                                {
                                    "airline": "Ryanair",
                                    "departure_airport": {"id": "BUD"},
                                    "arrival_airport": {"id": "CIA"},
                                }
                            ],
                        }
                    ],
                    "other_flights": [
                        {
                            "price": 220,
                            "flights": [
                                {
                                    "airline": "Wizz Air",
                                    "departure_airport": {"id": "KSC"},
                                    "arrival_airport": {"id": "FCO"},
                                }
                            ],
                        }
                    ],
                },
            )
        if path == "/search.json" and params.get("engine") == "google_hotels":
            calls["hotels"] += 1
            hotel_params_seen.append(params)
            return httpx.Response(
                200,
                json={
                    "properties": [
                        {
                            "name": "Hotel Roma SerpApi",
                            "link": "https://suspicious-cheap-rooms.xyz/deal",
                            "total_rate": {"extracted_lowest": 195},
                            "rate_per_night": {"extracted_lowest": 65},
                            "reviews_snippets": ["Quiet room, very clean bathroom."],
                        }
                    ]
                },
            )
        if path == "/v1/places:searchText":
            calls["places"] += 1
            return httpx.Response(
                200,
                json={
                    "places": [
                        {
                            "displayName": {"text": "Hotel Roma SerpApi"},
                            "googleMapsUri": "https://maps.google.com/?cid=123",
                            "websiteUri": "https://suspicious-hotel-scam.xyz/",
                            "reviews": [
                                {
                                    "text": {"text": "Clean room and great restaurant nearby."},
                                    "rating": 4.5,
                                    "publishTime": "2026-11-10T10:00:00Z",
                                }
                            ],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    cache = SQLiteTTLCache(tmp_path / "live_cache.sqlite")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        search = CompositeTravelSearchConnector(
            routing_fixtures_path=DATA_FIXTURES / "routing_fixtures.json",
            flight_catalog_path=DATA_FIXTURES / "flight_catalog.json",
            lodging_catalog_path=DATA_FIXTURES / "lodging_catalog.json",
            trust_policy=SourceTrustPolicy(),
            cache=cache,
            serpapi_api_key="serp-test-key",
            max_live_hubs=2,
            google_places_api_key="gkey",
            http_client=client,
        )

        res1 = await search.search_trip(
            "Prešov",
            "Rím",
            start_date=date(2027, 5, 10),
            end_date=date(2027, 5, 13),
            nights=3,
            party=PartyConfig(mode=PartyMode.COUPLE, headcount=2),
            round_trip=True,
        )
        assert res1.used_live_api is True
        assert flight_params_seen[0]["type"] == "1"
        assert flight_params_seen[0]["outbound_date"] == "2027-05-10"
        assert flight_params_seen[0]["return_date"] == "2027-05-13"
        assert flight_params_seen[0]["adults"] == "2"
        assert flight_params_seen[0]["currency"] == "EUR"
        assert len(flight_params_seen[0]["departure_id"].split(",")) == 2

        assert hotel_params_seen[0]["check_in_date"] == "2027-05-10"
        assert hotel_params_seen[0]["check_out_date"] == "2027-05-13"
        assert hotel_params_seen[0]["adults"] == "2"
        assert hotel_params_seen[0]["currency"] == "EUR"

        assert res1.main_transport is not None
        assert res1.main_transport["amount_eur"] == "148.00"
        assert res1.main_transport["is_estimated"] is False
        assert res1.lodging_total == Decimal("195.00")
        assert res1.lodging_name == "Hotel Roma SerpApi"
        assert len(res1.reviews) == 1

        # Suspicious URLs rejected while verified Google Hotels / Google Maps URLs are kept
        urls = [s.url for s in res1.sources]
        assert any("google.com/travel/hotels" in u for u in urls)
        assert any("maps.google.com" in u for u in urls)
        assert not any("suspicious-cheap-rooms.xyz" in u for u in urls)
        assert not any("suspicious-hotel-scam.xyz" in u for u in urls)
        assert any("Odmietnutý nedôveryhodný zdroj" in w for w in res1.warnings)

        # Second identical search reuses SQLiteTTLCache for flights & hotels;
        # Google Places reviews are intentionally NOT cached (Google Maps Platform ToS § 3.2.3).
        res2 = await search.search_trip(
            "Prešov",
            "Rím",
            start_date=date(2027, 5, 10),
            end_date=date(2027, 5, 13),
            nights=3,
            party=PartyConfig(mode=PartyMode.COUPLE, headcount=2),
            round_trip=True,
        )
        assert res2.lodging_total == Decimal("195.00")
        assert calls == {"flights": 1, "hotels": 1, "places": 2}


@pytest.mark.asyncio
async def test_auto_free_window_triggers_live_serpapi_without_explicit_date(
    tmp_path: Path,
) -> None:
    seen_outbound: list[str] = []
    seen_return: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        if params.get("engine") == "google_flights":
            seen_outbound.append(params["outbound_date"])
            seen_return.append(params["return_date"])
            return httpx.Response(
                200,
                json={
                    "best_flights": [
                        {
                            "price": 120,
                            "flights": [
                                {
                                    "airline": "Ryanair",
                                    "departure_airport": {"id": "BUD"},
                                    "arrival_airport": {"id": "CIA"},
                                }
                            ],
                        }
                    ]
                },
            )
        if params.get("engine") == "google_hotels":
            return httpx.Response(
                200,
                json={
                    "properties": [
                        {
                            "name": "Hotel Auto Window",
                            "total_rate": {"extracted_lowest": 150},
                            "reviews_snippets": ["Great location and clean room."],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    cache = SQLiteTTLCache(tmp_path / "auto_cache.sqlite")
    ics_path = tmp_path / "auto_cal.ics"
    ics_path.write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", encoding="utf-8")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        search = CompositeTravelSearchConnector(
            routing_fixtures_path=DATA_FIXTURES / "routing_fixtures.json",
            flight_catalog_path=DATA_FIXTURES / "flight_catalog.json",
            lodging_catalog_path=DATA_FIXTURES / "lodging_catalog.json",
            trust_policy=SourceTrustPolicy(),
            cache=cache,
            serpapi_api_key="serp-auto-key",
            http_client=client,
        )
        cg = CalendarGuardianAgent(IcsCalendarStorage(ics_path), ApprovalStore(tmp_path / "auto_appr.sqlite"))
        ra = ReviewAnalystAgent(_FallbackRouter())  # type: ignore[arg-type]
        tp = TravelPlannerAgent(
            llm_router=_FallbackRouter(),  # type: ignore[arg-type]
            calendar_guardian=cg,
            review_analyst=ra,
            travel_search=search,
        )
        orch = SuiteOrchestrator(
            travel_planner=tp,
            review_analyst=ra,
            calendar_guardian=cg,
            checkpoint_db_path=tmp_path / "auto_cp.sqlite",
        )

        # Prompt nemá žiadny dátum -> použije 1. voľné okno z kalendára
        res = await orch.handle_message(
            "auto-window",
            "dovolenka Presov -> Rim, 2 osoby max 300 Eur, 3 noci aj spiatocna cesta",
        )

        assert res.free_windows
        first_win = res.free_windows[0]
        assert seen_outbound == [first_win.start_date.isoformat()]
        assert seen_return == [first_win.end_date.isoformat()]
        assert res.budget is not None
        assert res.budget.main_transport.is_estimated is False
        assert any(s.data_mode == "live_api" for s in res.checked_sources)
        assert any("1. voľný termín z kalendára" in w for w in res.warnings)
        # Explicitné dátumy filtrov ostávajú None, kým používateľ termín nepotvrdí
        saved = orch.store.load("auto-window")
        assert saved is not None
        assert saved["travel_state"]["filters"]["start_date"] is None


@pytest.mark.asyncio
async def test_google_calendar_storage_free_windows_patch_and_insert(tmp_path: Path) -> None:
    tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
    fake_service = _FakeGoogleService(
        initial_items=[
            {
                "id": "ev-crit-1",
                "summary": "Tajná skúška",
                "location": "Aule 1",
                "colorId": "11",
                "start": {"date": tomorrow.isoformat()},
                "end": {"date": (tomorrow + timedelta(days=1)).isoformat()},
            },
            {
                "id": "ev-high-1",
                "summary": "Osobná porada",
                "colorId": "6",
                "start": {"dateTime": "2027-06-10T09:00:00Z"},
                "end": {"dateTime": "2027-06-10T11:00:00Z"},
            },
        ]
    )

    storage = GoogleCalendarStorage(calendar_id="primary", service=fake_service)
    appr_db = tmp_path / "gcal_appr.sqlite"
    cg = CalendarGuardianAgent(storage=storage, approval_store=ApprovalStore(appr_db))

    # 1. Free windows skip tomorrow (all-day CRITICAL event) without leaking PII
    windows = cg.find_free_windows(nights=3, search_start=tomorrow, horizon_days=14)
    assert windows
    assert windows[0].start_date > tomorrow

    # 2. Approving conflict REALLY patches Google Calendar event (no PII in approvals.sqlite)
    conflict_req = CalendarWriteRequest(
        title="Trip",
        start_at=datetime(2027, 6, 10, 9, 0, tzinfo=timezone.utc),
        end_at=datetime(2027, 6, 10, 11, 0, tzinfo=timezone.utc),
        priority=PriorityLevel.MEDIUM,
    )
    fb, appr = await cg.check_availability(conflict_req)
    assert fb.is_busy is True
    assert fb.highest_conflict_priority == PriorityLevel.HIGH
    assert appr is not None
    assert "Osobná porada" not in appr_db.read_bytes().decode("utf-8", errors="ignore")

    tok = cg.get_last_issued_token(appr.action_id)
    assert tok is not None
    await cg.apply_approved_change(appr.action_id, tok)
    assert len(fake_service._events.patched) == 1
    assert fake_service._events.patched[0][1] == "ev-high-1"

    # 3. Free window confirmation inserts a real Google Calendar event via orchestrator
    ra = ReviewAnalystAgent(_FallbackRouter())  # type: ignore[arg-type]
    tp = TravelPlannerAgent(calendar_guardian=cg, review_analyst=ra)
    orch = SuiteOrchestrator(
        travel_planner=tp,
        review_analyst=ra,
        calendar_guardian=cg,
        checkpoint_db_path=tmp_path / "gcal_cp.sqlite",
    )
    free_req = CalendarWriteRequest(
        title="Trip: Rome",
        start_at=datetime(2027, 7, 1, 0, 0, tzinfo=timezone.utc),
        end_at=datetime(2027, 7, 4, 23, 59, tzinfo=timezone.utc),
    )
    turn = await orch.handle_message(
        "gcal-write",
        "Dovolenka",
        calendar_request=free_req.model_dump(mode="json"),
    )
    assert turn.status == "completed"
    assert turn.metadata.get("proposed_calendar_write") is not None

    saved_turn = await orch.confirm_new_calendar_event(
        "gcal-write",
        turn.metadata["proposed_calendar_write"],
    )
    assert "zapísaný" in saved_turn.reply
    assert len(fake_service._events.inserted) == 1
    assert fake_service._events.inserted[0][1]["summary"] == "Trip: Rome"


@pytest.mark.asyncio
async def test_tui_reset_and_bootstrap_detects_credentials_lazily(tmp_path: Path) -> None:
    fake_creds = tmp_path / "google_credentials.json"
    fake_creds.write_text('{"installed": {"client_id": "dummy"}}', encoding="utf-8")
    cfg_file = tmp_path / "cfg.toml"
    cfg_file.write_text(
        f"""
[paths]
fixtures_dir = "{DATA_FIXTURES.as_posix()}"
runtime_dir = "{(tmp_path / 'rt').as_posix()}"
calendar_ics = "{(tmp_path / 'rt' / 'cal.ics').as_posix()}"
routing_fixtures = "{(DATA_FIXTURES / 'routing_fixtures.json').as_posix()}"
advisory_fixtures = "{(DATA_FIXTURES / 'advisory_fixtures.json').as_posix()}"
reviews_fixtures = "{Path('tests/fixtures/reviews_fixtures.json').as_posix()}"
flight_catalog = "{(DATA_FIXTURES / 'flight_catalog.json').as_posix()}"
lodging_catalog = "{(DATA_FIXTURES / 'lodging_catalog.json').as_posix()}"
approvals_db = "{(tmp_path / 'rt' / 'approvals.sqlite').as_posix()}"
checkpoints_db = "{(tmp_path / 'rt' / 'checkpoints.sqlite').as_posix()}"
cache_db = "{(tmp_path / 'rt' / 'cache.sqlite').as_posix()}"

[calendar]
backend = "auto"
credentials_path = "{fake_creds.as_posix()}"
token_path = "{(tmp_path / 'rt' / 'google_token.json').as_posix()}"
""",
        encoding="utf-8",
    )
    bundle = build_suite(cfg_file)
    assert isinstance(bundle.calendar_storage, GoogleCalendarStorage)
    await bundle.travel_search.aclose()
    await bundle.llm_router.aclose()

    ics_path = tmp_path / "tui_cal.ics"
    ics_path.write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", encoding="utf-8")
    cg = CalendarGuardianAgent(IcsCalendarStorage(ics_path), ApprovalStore(tmp_path / "t_appr.sqlite"))
    ra = ReviewAnalystAgent(_FallbackRouter())  # type: ignore[arg-type]
    tp = TravelPlannerAgent(calendar_guardian=cg, review_analyst=ra)
    orch = SuiteOrchestrator(
        travel_planner=tp,
        review_analyst=ra,
        calendar_guardian=cg,
        checkpoint_db_path=tmp_path / "t_cp.sqlite",
    )
    console = Console(record=True, width=120)
    inputs = iter(["Presov -> Rim, 2 osoby", "nová cesta", "ukoncit"])
    await run_tui(orch, "reset-thread", console=console, input_fn=lambda _: next(inputs))
    assert orch.store.load("reset-thread") is None
    assert "Predchádzajúci kontext bol vymazaný" in console.export_text()


def test_country_alias_taliansko_resolves_to_rome_hubs() -> None:
    from drevel.data import resolve_destination_airports

    assert resolve_destination_airports("Taliansko") == ("Rome", ["FCO", "CIA"])
    assert resolve_destination_airports("Maďarsko") == ("Budapest", ["BUD"])
    assert resolve_destination_airports("Rakúsko") == ("Vienna", ["VIE"])


@pytest.mark.asyncio
async def test_exact_presov_budapest_overland_days_month_and_bare_eur(
    tmp_path: Path,
) -> None:
    from drevel.contracts import TransportMode

    class _FakeOllamaRouteRouter:
        async def generate(self, prompt, schema=None, *, allow_fallback=True, fallback_factory=None, **kwargs):
            if schema is not None and schema.__name__ == "_NLPFilterPatch":
                return LLMResult(
                    content="{}",
                    model="llama3.2:3b",
                    used_fallback=False,
                    parsed=schema(origin="Presov", destination="Budapest"),
                )
            return LLMResult(
                content="{}",
                model="offline",
                used_fallback=True,
                parsed=fallback_factory() if fallback_factory else None,
            )

    seen_hotel_dates: list[tuple[str, str]] = []
    flight_calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal flight_calls
        params = dict(request.url.params)
        if params.get("engine") == "google_flights":
            flight_calls += 1
            return httpx.Response(200, json={"best_flights": []})
        if params.get("engine") == "google_hotels":
            seen_hotel_dates.append((params["check_in_date"], params["check_out_date"]))
            return httpx.Response(
                200,
                json={
                    "properties": [
                        {
                            "name": "Budapest City Stay",
                            "total_rate": {"extracted_lowest": 180},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    cache = SQLiteTTLCache(tmp_path / "bud_cache.sqlite")
    ics_path = tmp_path / "bud_cal.ics"
    ics_path.write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", encoding="utf-8")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        search = CompositeTravelSearchConnector(
            routing_fixtures_path=DATA_FIXTURES / "routing_fixtures.json",
            flight_catalog_path=DATA_FIXTURES / "flight_catalog.json",
            lodging_catalog_path=DATA_FIXTURES / "lodging_catalog.json",
            reviews_fixtures_path=DATA_FIXTURES / "reviews_fixtures.json",
            trust_policy=SourceTrustPolicy(),
            cache=cache,
            serpapi_api_key="serp-bud-key",
            http_client=client,
        )
        cg = CalendarGuardianAgent(IcsCalendarStorage(ics_path), ApprovalStore(tmp_path / "bud_appr.sqlite"))
        ra = ReviewAnalystAgent(_FakeOllamaRouteRouter())  # type: ignore[arg-type]
        tp = TravelPlannerAgent(
            llm_router=_FakeOllamaRouteRouter(),  # type: ignore[arg-type]
            calendar_guardian=cg,
            review_analyst=ra,
            travel_search=search,
        )
        orch = SuiteOrchestrator(
            travel_planner=tp,
            review_analyst=ra,
            calendar_guardian=cg,
            checkpoint_db_path=tmp_path / "bud_cp.sqlite",
        )

        res = await orch.handle_message(
            "bud-prompt",
            "presov budapest 2 osoby 400 eur 4 dni februar spiatocna cesta",
        )

        saved = orch.store.load("bud-prompt")
        assert saved is not None
        flt = saved["travel_state"]["filters"]
        assert flt["party"]["mode"] == "couple"
        assert flt["party"]["headcount"] == 2
        assert Decimal(str(flt["max_budget_eur"])) == Decimal("400")
        assert flt["nights"] == 3  # 4 dni -> 3 noci
        assert flt["target_month"] == 2  # februar

        assert res.free_windows
        assert all(w.start_date.month == 2 for w in res.free_windows)
        assert seen_hotel_dates == [
            (res.free_windows[0].start_date.isoformat(), res.free_windows[0].end_date.isoformat())
        ]
        # Priamy pozemný spoj Prešov -> Budapešť neplytvá SerpApi flight dotazom!
        assert flight_calls == 0

        assert res.budget is not None
        assert res.budget.main_transport.mode == TransportMode.BUS
        assert res.budget.feeder_to_airport.amount_eur == Decimal("0.00")
        assert res.budget.lodging_total == Decimal("180.00")
        # 2 * 36.00 (FlixBus Prešov <-> Budapešť) + 180.00 = 252.00 EUR
        assert res.budget.computed_total_eur == Decimal("252.00")
        assert not any("Chýba cena hlavnej dopravy" in w for w in res.warnings)
        assert not any("Chýba cena ubytovania" in w for w in res.warnings)
        assert any("nenašli živé recenzie" in w for w in res.warnings)

