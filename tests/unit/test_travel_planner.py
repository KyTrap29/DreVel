from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
import pytest

from agent_suite.agents.travel_planner.planner import TravelPlannerAgent
from agent_suite.contracts.calendar import ApprovalRequest, PrivacyFreeBusyResponse
from agent_suite.contracts.enums import DealbreakerCategory, PriorityLevel, PartyMode
from agent_suite.contracts.reviews import DealbreakerFlag, ReviewAnalysisReport, ReviewItem


@pytest.mark.asyncio
async def test_ongoing_limit_update_preserves_context() -> None:
    agent = TravelPlannerAgent()
    state = {
        "candidates": {
            "feeders": [{"mode": "train", "amount_eur": "30.00", "is_round_trip": True}],
            "main_transport": {"mode": "flight", "amount_eur": "150.00", "is_round_trip": True},
            "lodging_total": "200.00",
        }
    }

    turn1 = await agent.plan_turn("Chcem ísť z Košíc do Lisabonu, limit 900 eur", state)
    assert turn1.filters.origin == "Košíc"
    assert turn1.filters.destination == "Lisabonu"
    assert turn1.filters.max_budget_eur == Decimal("900")

    turn2 = await agent.plan_turn("Zmeň limit na 350 eur", turn1.updated_state)
    # Pôvodná destinácia, odlet aj kandidáti musia zostať zachované
    assert turn2.filters.origin == "Košíc"
    assert turn2.filters.destination == "Lisabonu"
    assert turn2.filters.max_budget_eur == Decimal("350")
    assert any("prekračuje limit" in w for w in turn2.warnings)


@pytest.mark.asyncio
async def test_party_mode_update_without_losing_budget() -> None:
    agent = TravelPlannerAgent()
    state = {
        "candidates": {
            "feeders": [{"mode": "bus", "amount_eur": "20.00", "is_round_trip": True}],
            "main_transport": {"mode": "flight", "amount_eur": "100.00", "is_round_trip": True},
            "lodging_total": "180.00",
        }
    }

    turn1 = await agent.plan_turn("z Viedne do Porta, limit 1200 eur", state)
    turn2 = await agent.plan_turn("ideme ako pár", turn1.updated_state)

    assert turn2.filters.destination == "Porta"
    assert turn2.filters.max_budget_eur == Decimal("1200")
    assert turn2.filters.party.mode == PartyMode.COUPLE
    assert turn2.filters.party.headcount == 2


@pytest.mark.asyncio
async def test_estimate_route_eta_fallback() -> None:
    agent = TravelPlannerAgent()
    eta = await agent.estimate_route_eta("Košice", "Viedeň")
    assert eta == 90


@pytest.mark.asyncio
async def test_calendar_conflict_and_proposed_write_contract() -> None:
    window_start = datetime(2026, 7, 10, 0, 0, tzinfo=timezone.utc)
    window_end = datetime(2026, 7, 12, 23, 59, 59, 999999, tzinfo=timezone.utc)

    free_busy = PrivacyFreeBusyResponse(
        window_start=window_start,
        window_end=window_end,
        is_busy=True,
        highest_conflict_priority=PriorityLevel.HIGH,
        conflict_count=1,
    )
    approval = ApprovalRequest(
        action_id="act-1",
        event_date=date(2026, 7, 11),
        priority=PriorityLevel.HIGH,
        reason="Kolízia s existujúcou udalosťou",
    )

    class FakeGuardian:
        def __init__(self) -> None:
            self.last_req = None
            self.last_eta = None

        def check_availability(self, req, eta_minutes=None):
            self.last_req = req
            self.last_eta = eta_minutes
            return free_busy, approval

    class FakeRouting:
        def estimate_leg(self, origin, destination, round_trip, nights):
            return SimpleNamespace(eta_minutes=75)

    class FakeAdvisory:
        def get_safety_status(self, destination):
            return {"destination": destination, "level": "normal"}

    guardian = FakeGuardian()
    agent = TravelPlannerAgent(
        routing_connector=FakeRouting(),
        advisory_connector=FakeAdvisory(),
        calendar_guardian=guardian,
        feeder_selector=lambda feeders, party: feeders[0],
    )

    state = {
        "filters": {
            "origin": "Košice",
            "destination": "Lisabon",
            "start_date": "2026-07-10",
            "end_date": "2026-07-12",
        },
        "candidates": {
            "feeders": [{"mode": "train", "amount_eur": "30.00", "is_round_trip": True}],
            "main_transport": {"mode": "flight", "amount_eur": "150.00", "is_round_trip": True},
            "lodging_total": "200.00",
        },
    }

    out = await agent.plan_turn("Potvrď termín", state)

    assert guardian.last_req is not None
    assert guardian.last_req.end_at > guardian.last_req.start_at
    assert guardian.last_eta == 75
    assert out.proposed_calendar_write is not None
    assert out.calendar_free_busy is not None
    assert out.calendar_free_busy.is_busy is True
    assert "kolízia" in out.reply.lower()
    assert out.degraded_data is False


@pytest.mark.asyncio
async def test_review_analyst_hard_fail_reflected_in_reply() -> None:
    report = ReviewAnalysisReport(
        target_name="Hotel Alfa",
        pros=["Blízko centra"],
        cons=["Hlučná ulica"],
        dealbreakers=[
            DealbreakerFlag(
                category=DealbreakerCategory.BEDBUGS,
                evidence_excerpt="V recenzii sa spomínajú ploštice.",
                review_date=date(2026, 6, 1),
            )
        ],
        has_hard_fail=True,
    )

    class FakeReviewAnalyst:
        def analyze(self, subject_type, reviews):
            assert subject_type == "lodging"
            assert len(reviews) == 1
            return report

    agent = TravelPlannerAgent(review_analyst=FakeReviewAnalyst())
    state = {
        "lodging_name": "Hotel Alfa",
        "reviews": [
            ReviewItem(source="fixture", text="Ploštice na matrace", review_date=date(2026, 6, 1))
        ],
        "candidates": {
            "feeders": [{"mode": "train", "amount_eur": "25.00", "is_round_trip": True}],
            "main_transport": {"mode": "flight", "amount_eur": "120.00", "is_round_trip": True},
            "lodging_total": "190.00",
        },
    }

    out = await agent.plan_turn("Skontroluj recenzie", state)

    assert out.review_report is not None
    assert out.review_report.has_hard_fail is True
    assert "hard-fail" in out.reply.lower()


@pytest.mark.asyncio
async def test_degraded_data_flag_when_connectors_missing() -> None:
    agent = TravelPlannerAgent()
    out = await agent.plan_turn("Chcem ísť z Košíc do Porta", {})

    assert out.degraded_data is True
    assert out.estimated_feeder_eta_minutes == 90
    assert len(out.warnings) >= 2

