from datetime import date, datetime, timezone
from decimal import Decimal
import pytest
from pydantic import ValidationError

from agent_suite.contracts import (
    ApprovalRequest,
    BudgetEvaluation,
    CalendarWriteRequest,
    DealbreakerCategory,
    DealbreakerFlag,
    LegCost,
    PartyConfig,
    PartyMode,
    PriorityLevel,
    PrivacyFreeBusyResponse,
    ReviewAnalysisReport,
    ReviewItem,
    TransportMode,
)


def test_priority_level_enum() -> None:
    assert PriorityLevel.CRITICAL == "CRITICAL"
    assert PriorityLevel.HIGH == "HIGH"
    assert PriorityLevel.MEDIUM == "MEDIUM"
    assert PriorityLevel.LOW == "LOW"


def test_party_config_validation() -> None:
    assert PartyConfig(mode=PartyMode.SOLO, headcount=1).headcount == 1
    assert PartyConfig(mode=PartyMode.COUPLE, headcount=2).headcount == 2
    assert PartyConfig(mode=PartyMode.GROUP, headcount=4).headcount == 4

    with pytest.raises(ValidationError):
        PartyConfig(mode=PartyMode.SOLO, headcount=2)
    with pytest.raises(ValidationError):
        PartyConfig(mode=PartyMode.COUPLE, headcount=1)
    with pytest.raises(ValidationError):
        PartyConfig(mode=PartyMode.GROUP, headcount=2)


def test_budget_evaluation_round_trip_and_degraded_flag() -> None:
    party = PartyConfig(mode=PartyMode.COUPLE, headcount=2)
    feeder = LegCost(
        mode=TransportMode.TRAIN,
        amount_eur=Decimal("10.00"),
        is_total_for_party=False,
        is_round_trip=False,  # jednosmerný lístok -> počíta sa 2x (tam a späť) * 2 osoby = 40.00
        is_estimated=True,
    )
    flight = LegCost(
        mode=TransportMode.FLIGHT,
        amount_eur=Decimal("120.00"),
        is_total_for_party=True,
        is_round_trip=True,
    )
    budget = BudgetEvaluation(
        party=party,
        feeder_to_airport=feeder,
        main_transport=flight,
        lodging_total=Decimal("200.00"),
    )

    assert budget.computed_total_eur == Decimal("360.00")
    assert budget.per_person_eur == Decimal("180.00")
    assert budget.degraded_data is True


def test_review_analysis_hard_fail() -> None:
    item = ReviewItem(
        source="fixture",
        text="V izbe bola pleseň v kúpeľni.",
        review_date=date(2026, 11, 10),
        season="autumn",
    )
    report = ReviewAnalysisReport(
        target_name="Hotel Test",
        pros=["Dobrá poloha"],
        cons=["Pleseň v kúpeľni"],
        dealbreakers=[
            DealbreakerFlag(
                category=DealbreakerCategory.MOLD,
                evidence_excerpt=item.text,
                review_date=item.review_date,
            )
        ],
    )
    assert report.has_hard_fail is True


def test_calendar_write_and_approval_request() -> None:
    start = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)

    req = CalendarWriteRequest(
        title="Skúška zo štatistiky",
        start_at=start,
        end_at=end,
        priority=PriorityLevel.HIGH,
    )
    assert req.priority == PriorityLevel.HIGH

    with pytest.raises(ValidationError):
        CalendarWriteRequest(title="Chybný čas", start_at=end, end_at=start)

    approval = ApprovalRequest(
        action_id="act-001",
        event_date=date(2026, 12, 24),
        priority=PriorityLevel.HIGH,
        reason="Prekryv s návrhom cesty.",
    )
    assert approval.event_date == date(2026, 12, 24)


def test_privacy_free_busy_forbids_pii() -> None:
    start = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)

    ok = PrivacyFreeBusyResponse(
        window_start=start,
        window_end=end,
        is_busy=True,
        highest_conflict_priority=PriorityLevel.HIGH,
        conflict_count=1,
    )
    assert ok.is_busy is True

    # Pokus prepašovať PII pole musí zlyhať (Data Diode)
    with pytest.raises(ValidationError):
        PrivacyFreeBusyResponse(
            window_start=start,
            window_end=end,
            is_busy=True,
            title="Tajná akcia",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        PrivacyFreeBusyResponse(
            window_start=start,
            window_end=end,
            is_busy=True,
            location="Poprad",  # type: ignore[call-arg]
        )