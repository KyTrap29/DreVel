from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import types
import typing
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel
from rich.console import Console

from drevel.agents.calendar_guardian import ApprovalStore, CalendarGuardianAgent
from drevel.agents.calendar_guardian.redaction import sanitize_reason
from drevel.agents.review_analyst import ReviewAnalystAgent
from drevel.agents.travel_planner import (
    BudgetPolicyConfig,
    TravelPlannerAgent,
    evaluate_budget,
)
from drevel.bootstrap import build_suite
from drevel.contracts import (
    CalendarWriteRequest,
    InternalCalendarEvent,
    LegCost,
    PartyConfig,
    PartyMode,
    PriorityLevel,
    ReviewItem,
    TransportMode,
)
from drevel.core import (
    LLMResult,
    LLMRouter,
    LLMRouterConfig,
    SQLiteTTLCache,
    load_app_config,
)
from drevel.data import (
    IcsCalendarStorage,
    OfflineRoutingConnector,
    load_review_fixtures,
)
from drevel.interfaces.tui import run_tui
from drevel.interfaces.web import create_web_app
from drevel.orchestrator import SuiteOrchestrator

FIXTURES = Path("tests/fixtures")


class _SimpleSummary(BaseModel):
    ok: bool


class _OfflineFallbackRouter:
    async def generate(self, prompt, schema=None, *, allow_fallback=True, fallback_factory=None, **kwargs):
        return LLMResult(
            content="{}",
            model="offline-fallback",
            used_fallback=True,
            parsed=fallback_factory() if fallback_factory else None,
        )


def test_config_and_bootstrap_offline_wiring(tmp_path: Path) -> None:
    cfg = load_app_config("config/default.toml")
    assert cfg.llm.provider == "gemini"
    assert cfg.llm.api_key_env == "GEMINI_API_KEY"
    assert cfg.llm.cloud.enabled is False
    assert cfg.paths.calendar_ics == Path("data/fixtures/demo_calendar.ics")

    custom_cfg = tmp_path / "test.toml"
    custom_cfg.write_text(
        f"""
[paths]
fixtures_dir = "{(tmp_path / 'fx').as_posix()}"
runtime_dir = "{(tmp_path / 'rt').as_posix()}"
calendar_ics = "{(tmp_path / 'fx' / 'cal.ics').as_posix()}"
routing_fixtures = "{(FIXTURES / 'routing_fixtures.json').as_posix()}"
advisory_fixtures = "{(FIXTURES / 'advisory_fixtures.json').as_posix()}"
reviews_fixtures = "{(FIXTURES / 'reviews_fixtures.json').as_posix()}"
approvals_db = "{(tmp_path / 'rt' / 'approvals.sqlite').as_posix()}"
checkpoints_db = "{(tmp_path / 'rt' / 'checkpoints.sqlite').as_posix()}"
cache_db = "{(tmp_path / 'rt' / 'cache.sqlite').as_posix()}"
""",
        encoding="utf-8",
    )
    bundle = build_suite(custom_cfg)
    assert bundle.orchestrator.checkpoint_db_path == tmp_path / "rt" / "checkpoints.sqlite"
    assert (tmp_path / "fx" / "cal.ics").exists()
    asyncio.run(bundle.llm_router.aclose())


def test_cache_type_hints_and_routing_connector_with_sqlite_cache(tmp_path: Path) -> None:
    hints = typing.get_type_hints(SQLiteTTLCache.restore_model)
    assert "model_cls" in hints

    cache = SQLiteTTLCache(tmp_path / "cache.sqlite")
    connector = OfflineRoutingConnector(FIXTURES / "routing_fixtures.json", cache=cache)

    first = asyncio.run(connector.estimate_leg("KSC", "VIE", round_trip=True, nights=2))
    second = asyncio.run(connector.estimate_leg("KSC", "VIE", round_trip=True, nights=2))
    assert first == second
    assert first.cost.amount_eur == Decimal("95.00")
    assert first.eta_minutes == 360


@pytest.mark.asyncio
async def test_llm_router_cloud_providers_cache_and_privacy_guard(tmp_path: Path) -> None:
    cache = SQLiteTTLCache(tmp_path / "llm_cache.sqlite")
    local_calls = 0
    cloud_calls = 0

    async def local_down(_request: httpx.Request) -> httpx.Response:
        nonlocal local_calls
        local_calls += 1
        raise httpx.ConnectError("Ollama down")

    async def openai_ok(request: httpx.Request) -> httpx.Response:
        nonlocal cloud_calls
        cloud_calls += 1
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"ok": true}'}}]},
        )

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(local_down), base_url="http://127.0.0.1:11434") as lc,
        httpx.AsyncClient(transport=httpx.MockTransport(openai_ok), base_url="https://api.openai.com/v1") as cc,
    ):
        router = LLMRouter(
            config=LLMRouterConfig(
                provider="ollama",
                max_retries=0,
                retry_backoff_sec=0.0,
                cloud_fallback=LLMRouterConfig(
                    provider="openai_compatible",
                    base_url="https://api.openai.com/v1",
                    model="gpt-4o-mini",
                    api_key="test-key",
                    max_retries=0,
                ),
            ),
            client=lc,
            cloud_client=cc,
            cache=cache,
        )

        # Privacy-sensitive prompt must NOT escalate to cloud
        sensitive = await router.generate(
            "Tajný kalendárový záznam",
            schema=_SimpleSummary,
            privacy_sensitive=True,
        )
        assert sensitive.used_fallback is True
        assert cloud_calls == 0

        # Non-sensitive prompt escalates to cloud and populates TTL cache
        res1 = await router.generate("Public travel query", schema=_SimpleSummary)
        assert res1.used_fallback is False
        assert res1.provider == "openai_compatible"
        assert res1.from_cache is False
        assert res1.parsed == _SimpleSummary(ok=True)
        assert cloud_calls == 1

        # Second identical call is served from SQLiteTTLCache without HTTP call
        res2 = await router.generate("Public travel query", schema=_SimpleSummary)
        assert res2.from_cache is True
        assert res2.parsed == _SimpleSummary(ok=True)
        assert cloud_calls == 1
        assert local_calls == 2

    # Gemini provider smoke test
    async def gemini_ok(request: httpx.Request) -> httpx.Response:
        assert "generateContent" in request.url.path
        assert request.headers["x-goog-api-key"] == "gem-key"
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(gemini_ok),
        base_url="https://generativelanguage.googleapis.com",
    ) as gc:
        gem_router = LLMRouter(
            config=LLMRouterConfig(
                provider="gemini",
                base_url="https://generativelanguage.googleapis.com",
                model="gemini-2.0-flash",
                api_key="gem-key",
                max_retries=0,
            ),
            client=gc,
        )
        gem_res = await gem_router.generate("Check Gemini", schema=_SimpleSummary)
        assert gem_res.provider == "gemini"
        assert gem_res.parsed == _SimpleSummary(ok=True)


@pytest.mark.asyncio
async def test_review_analyst_no_rat_substring_false_positive_and_fixtures() -> None:
    agent = ReviewAnalystAgent(_OfflineFallbackRouter())  # type: ignore[arg-type]

    clean_reviews = load_review_fixtures(FIXTURES / "reviews_fixtures.json")
    assert len(clean_reviews) >= 2
    clean_report = await agent.analyze("hotel", clean_reviews)
    assert clean_report.has_hard_fail is False
    assert clean_report.is_acceptable is True

    # Explicit 'rat' as standalone word MUST still trigger hard-fail
    bad_report = await agent.analyze(
        "hotel",
        [ReviewItem(source="Booking", text="Found a rat in the kitchen.", rating_raw=1.0)],
    )
    assert bad_report.has_hard_fail is True
    assert bad_report.is_acceptable is False
    assert bad_report.dealbreakers[0].category.value == "hygiene"


def test_budget_one_way_consistency_and_group_discounts() -> None:
    one_way_eval = evaluate_budget(
        party=PartyConfig(mode=PartyMode.SOLO, headcount=1),
        nights=2,
        feeder=LegCost(mode=TransportMode.TRAIN, amount_eur=Decimal("20.00"), is_round_trip=True),
        flight=LegCost(mode=TransportMode.FLIGHT, amount_eur=Decimal("100.00"), is_round_trip=False),
        lodging=LegCost(mode=TransportMode.OTHER, amount_eur=Decimal("50.00"), is_round_trip=True),
        flight_limit=Decimal("150.00"),
        total_limit=Decimal("200.00"),
    )
    assert one_way_eval.computed_total_eur == Decimal("170.00")

    group_eval = evaluate_budget(
        party=PartyConfig(mode=PartyMode.GROUP, headcount=5),
        nights=2,
        feeder=LegCost(mode=TransportMode.BUS, amount_eur=Decimal("100.00"), is_total_for_party=True, is_round_trip=True),
        flight=LegCost(mode=TransportMode.FLIGHT, amount_eur=Decimal("500.00"), is_total_for_party=True, is_round_trip=True),
        lodging=LegCost(mode=TransportMode.OTHER, amount_eur=Decimal("400.00"), is_total_for_party=True, is_round_trip=True),
        flight_limit=None,
        total_limit=None,
        policy=BudgetPolicyConfig(enable_group_discounts=True),
    )
    # Subtotal = 1000.00; 5 people -> 10% group discount = 100.00 -> total 900.00
    assert group_eval.discount_eur == Decimal("100.00")
    assert group_eval.computed_total_eur == Decimal("900.00")
    assert group_eval.per_person_eur == Decimal("180.00")


@pytest.mark.asyncio
async def test_travel_planner_nlp_dates_semester_and_budget_selection() -> None:
    agent = TravelPlannerAgent(
        budget_policy=BudgetPolicyConfig(enable_group_discounts=True),
    )
    state = {
        "candidates": {
            "feeders": [
                {"mode": "bus", "amount_eur": "15.00", "is_total_for_party": True, "is_round_trip": True, "duration_min": 240},
                {"mode": "train", "amount_eur": "25.00", "is_total_for_party": True, "is_round_trip": True, "duration_min": 60},
            ],
            "main_transport": {"mode": "flight", "amount_eur": "300.00", "is_total_for_party": True, "is_round_trip": True},
            "lodging_total": "275.00",
        }
    }

    o1 = await agent.plan_turn("Chcem letieť do Paríža pre 4 ľudí, limit 1500 eur", state)
    assert o1.filters.party.mode == PartyMode.GROUP
    assert o1.filters.party.headcount == 4
    assert o1.filters.destination == "Paríža"
    # Faster train wins on VoT (25 + 12 = 37 < 15 + 48 = 63)
    assert o1.budget_evaluation is not None
    assert o1.budget_evaluation.feeder_to_airport.mode == TransportMode.TRAIN
    assert o1.budget_evaluation.discount_eur == Decimal("30.00")  # 5% of 600.00
    assert o1.budget_evaluation.computed_total_eur == Decimal("570.00")

    o2 = await agent.plan_turn(
        "Samozrejme, ideme 4 ľudia od 2026-07-10 do 2026-07-14, letný semester mimo skúškového",
        o1.updated_state,
    )
    assert o2.filters.party.headcount == 4
    assert o2.filters.start_date == date(2026, 7, 10)
    assert o2.filters.end_date == date(2026, 7, 14)
    assert o2.filters.semester_context == "summer_semester"
    assert o2.filters.avoid_exam_periods is True
    assert o2.filters.max_budget_eur == Decimal("1500")

    o3 = await agent.plan_turn("Idem bez Viedne do Ríma", {})
    assert o3.filters.origin is None
    assert o3.filters.destination == "Ríma"

    o4 = await agent.plan_turn("Od 10.08.2026 do 14.08.2026 do Prahy", {})
    assert o4.filters.start_date == date(2026, 8, 10)
    assert o4.filters.end_date == date(2026, 8, 14)


@pytest.mark.asyncio
async def test_calendar_guardian_naive_dt_same_day_eta_redaction_and_real_ics_write(
    tmp_path: Path,
) -> None:
    ics_path = tmp_path / "cal.ics"
    ics_path.write_text(
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//test//EN\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:ev-high-1\r\n"
        "DTSTART:20260510T080000Z\r\n"
        "DTEND:20260510T100000Z\r\n"
        "SUMMARY:Mária Kováčová - kardiológia\r\n"
        "LOCATION:Poliklinika Košice\r\n"
        "X-PRIORITY:HIGH\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n",
        encoding="utf-8",
    )

    storage = IcsCalendarStorage(ics_path)
    approvals_db = tmp_path / "approvals.sqlite"
    guardian = CalendarGuardianAgent(
        storage=storage,
        approval_store=ApprovalStore(approvals_db),
        default_same_day_eta_minutes=90,
    )

    # 1. Strict allowlist redaction blocks non-blocklisted names/diagnoses
    redacted = sanitize_reason(
        "Konflikt s Ján Novák - kardiológia",
        date(2026, 5, 10),
        PriorityLevel.HIGH,
    )
    assert "Ján" not in redacted
    assert "Novák" not in redacted
    assert "kardiológia" not in redacted

    # 2. Naive datetime works against UTC .ics without TypeError
    # 3. Same-day non-overlapping event (11:00-13:00 vs 08:00-10:00) triggers 90-min ETA collision
    req = CalendarWriteRequest(
        title="Trip",
        start_at=datetime(2026, 5, 10, 11, 0),
        end_at=datetime(2026, 5, 10, 13, 0),
    )
    fb, approval = await guardian.check_availability(req)
    assert fb.is_busy is True
    assert approval is not None
    assert "ETA 90 min" in approval.reason
    assert "Mária" not in approvals_db.read_bytes().decode("utf-8", errors="ignore")

    # 4. Approving REALLY reschedules DTSTART/DTEND in .ics while preserving private SUMMARY/LOCATION
    token = guardian.get_last_issued_token(approval.action_id)
    assert token is not None
    applied = await guardian.apply_approved_change(approval.action_id, token)
    assert applied.is_busy is True

    updated_events = storage.list_events_in_range(
        datetime(2026, 5, 10, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc),
    )
    assert len(updated_events) == 1
    assert updated_events[0].start == approval.proposed_new_start
    assert updated_events[0].end == approval.proposed_new_end
    assert updated_events[0].title == "Mária Kováčová - kardiológia"
    assert updated_events[0].location == "Poliklinika Košice"


@pytest.mark.asyncio
async def test_orchestrator_real_integration_budget_token_security_no_dupes_and_no_stale_state(
    tmp_path: Path,
) -> None:
    ics_path = tmp_path / "cal.ics"
    ics_path.write_text(
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//test//EN\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:ev-orch-1\r\n"
        "DTSTART:20260810T090000Z\r\n"
        "DTEND:20260810T110000Z\r\n"
        "SUMMARY:Tajná porada\r\n"
        "X-PRIORITY:HIGH\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n",
        encoding="utf-8",
    )
    appr_db = tmp_path / "approvals.sqlite"
    cp_db = tmp_path / "checkpoints.sqlite"

    storage = IcsCalendarStorage(ics_path)
    cg = CalendarGuardianAgent(storage=storage, approval_store=ApprovalStore(appr_db))
    ra = ReviewAnalystAgent(llm_router=_OfflineFallbackRouter())  # type: ignore[arg-type]
    tp = TravelPlannerAgent(
        llm_router=_OfflineFallbackRouter(),  # type: ignore[arg-type]
        calendar_guardian=cg,
        review_analyst=ra,
    )
    orch = SuiteOrchestrator(
        travel_planner=tp,
        review_analyst=ra,
        calendar_guardian=cg,
        checkpoint_db_path=cp_db,
    )

    # Turn 1: natural message with dates -> travel_node proposes calendar write -> calendar_node pauses ONCE
    t1 = await orch.handle_message(
        "thread-int",
        "Chcem ísť z Košíc do Ríma od 2026-08-10 do 2026-08-10, limit 900 eur",
    )
    assert t1.budget is not None
    assert t1.status == "awaiting_approval"
    assert t1.approval_request is not None

    # Zero duplicate approvals created in pending_approvals
    conn = sqlite3.connect(appr_db)
    try:
        approval_count = conn.execute("SELECT COUNT(*) FROM pending_approvals").fetchone()[0]
    finally:
        conn.close()
    assert approval_count == 1

    # Zero plaintext token in orchestrator checkpoints SQLite file
    tok = cg.get_last_issued_token(t1.approval_request.action_id)
    assert tok is not None
    assert tok.encode("utf-8") not in cp_db.read_bytes()

    # Turn 2: budget-only update WITHOUT calendar_request clears stale approval_request & free_busy
    t2 = await orch.handle_message("thread-no-stale", "Zmeň limit na 800 eur")
    assert t2.status == "completed"
    assert t2.approval_request is None
    assert t2.free_busy is None

    # Resume approval on thread-int succeeds and updates .ics
    resumed = await orch.resume_approval("thread-int", t1.approval_request.action_id, approved=True)
    assert resumed.status == "completed"
    events_after = storage.list_events_in_range(
        datetime(2026, 8, 10, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 8, 12, 0, 0, tzinfo=timezone.utc),
    )
    assert events_after[0].start == t1.approval_request.proposed_new_start


@pytest.mark.asyncio
async def test_tui_ascii_exit_export_and_web_standalone_real_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cp_db = tmp_path / "cp.sqlite"
    appr_db = tmp_path / "appr.sqlite"
    ics_path = tmp_path / "cal.ics"
    ics_path.write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", encoding="utf-8")

    cg = CalendarGuardianAgent(IcsCalendarStorage(ics_path), ApprovalStore(appr_db))
    ra = ReviewAnalystAgent(_OfflineFallbackRouter())  # type: ignore[arg-type]
    tp = TravelPlannerAgent(calendar_guardian=cg, review_analyst=ra)
    orch = SuiteOrchestrator(
        travel_planner=tp,
        review_analyst=ra,
        calendar_guardian=cg,
        checkpoint_db_path=cp_db,
    )

    out_dir = tmp_path / "snapshots"
    console = Console(record=True, width=120)
    inputs = iter(["export zaloha", "2", str(out_dir), "ukoncit"])
    await run_tui(
        orch,
        "real-tui",
        console=console,
        input_fn=lambda _: next(inputs),
    )
    text = console.export_text()
    assert "Snapshot uložený:" in text
    assert "Ukončujem TUI." in text
    assert any(out_dir.glob("orchestrator_snapshot_*.sqlite"))

    # Web standalone reviews route with REAL ReviewAnalystAgent
    routes: dict[tuple[str, str], object] = {}

    class FakeFastAPI:
        def __init__(self, title: str = "") -> None:
            self.title = title

        def get(self, path: str, **kwargs):
            return lambda fn: routes.setdefault(("GET", path), fn)

        def post(self, path: str, **kwargs):
            return lambda fn: routes.setdefault(("POST", path), fn)

    fake_fastapi = types.ModuleType("fastapi")
    fake_fastapi.FastAPI = FakeFastAPI  # type: ignore[attr-defined]
    fake_responses = types.ModuleType("fastapi.responses")
    fake_responses.HTMLResponse = str  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastapi", fake_fastapi)
    monkeypatch.setitem(sys.modules, "fastapi.responses", fake_responses)

    create_web_app(orch, review_analyst=ra)
    reviews_fn = routes[("POST", "/api/reviews/standalone")]
    resp = await reviews_fn(  # type: ignore[misc]
        SimpleNamespace(
            target_name="Hotel Test",
            reviews=[{"text": "Great restaurant in Bratislava, clean room."}],
        )
    )
    assert resp["target_name"] == "Hotel Test"
    assert resp["has_hard_fail"] is False
